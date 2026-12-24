"""Artifact, event, and compaction persistence in Oracle."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from ..text import artifact_ref
from ..tokens import count_tokens
from .config import acquire, fit_bytes, input_price, read_text

# Commands typed by hand print to a terminal, so they save no model any tokens.
CLI_SESSION = "cli"
RECALL_TOOL = "read_artifact"
_SAVED = "(in_tokens - out_tokens)"
# Adapters record the price of the model in use when the harness tells them.
_PRICE = "JSON_VALUE(stats, '$.input_price' RETURNING NUMBER)"


@dataclass
class Artifact:
    id: int
    session_id: str
    call_id: str | None
    label: str
    text: str
    tokens: int


class OracleArtifactStore:
    """Stores original tool output and shaping telemetry."""

    def __init__(self, conn: Any):
        self.conn = conn

    def save_artifact(self, session_id: str, call_id: str | None, label: str, text: str) -> int:
        with acquire(self.conn) as c:
            cur = c.cursor()
            out_id = cur.var(int)
            cur.execute(
                """
                INSERT INTO vector_agent_artifacts (session_id, call_id, label, text, tokens)
                VALUES (:session_id, :call_id, :label, :text, :tokens)
                RETURNING id INTO :out_id
                """,
                session_id=fit_bytes(session_id, 200),
                call_id=fit_bytes(call_id or "", 200),
                label=fit_bytes(label, 200) or "tool",
                text=text,
                tokens=count_tokens(text),
                out_id=out_id,
            )
            c.commit()
            return int(out_id.getvalue()[0])

    def get_artifact(self, artifact_id: int) -> Artifact | None:
        with acquire(self.conn) as c:
            cur = c.cursor()
            cur.execute(
                """
                SELECT id, session_id, call_id, label, text, tokens
                FROM vector_agent_artifacts WHERE id = :id
                """,
                id=artifact_id,
            )
            row = cur.fetchone()
            if row is None:
                return None
            return Artifact(int(row[0]), row[1], row[2], row[3], read_text(row[4]), int(row[5]))

    def record_event(
        self,
        session_id: str,
        call_id: str | None,
        tool: str,
        source: str | None,
        in_tokens: int,
        out_tokens: int,
        steps: list[str],
        stats: dict[str, Any],
    ) -> None:
        with acquire(self.conn) as c:
            c.cursor().execute(
                """
                INSERT INTO vector_agent_events
                    (session_id, call_id, tool, source, in_tokens, out_tokens, shaped, steps, stats)
                VALUES
                    (:session_id, :call_id, :tool, :source, :in_tokens, :out_tokens, :shaped, :steps, :stats)
                """,
                session_id=fit_bytes(session_id, 200),
                call_id=fit_bytes(call_id or "", 200),
                tool=fit_bytes(tool, 100),
                source=fit_bytes(source or "", 4000),
                in_tokens=in_tokens,
                out_tokens=out_tokens,
                shaped=int(bool(steps)),
                steps=json.dumps(steps),
                stats=json.dumps(stats, sort_keys=True),
            )
            c.commit()

    def save_compaction(
        self, session_id: str, target_tokens: int, in_tokens: int, out_tokens: int, plan: dict[str, Any]
    ) -> None:
        with acquire(self.conn) as c:
            c.cursor().execute(
                """
                INSERT INTO vector_agent_compactions
                    (session_id, target_tokens, in_tokens, out_tokens, plan)
                VALUES (:session_id, :target, :in_tokens, :out_tokens, :plan)
                """,
                session_id=fit_bytes(session_id, 200),
                target=target_tokens,
                in_tokens=in_tokens,
                out_tokens=out_tokens,
                plan=json.dumps(plan, default=str),
            )
            c.commit()

    def stats(self, session_id: str | None = None, *, price: float | None = None) -> dict[str, Any]:
        """Summarize one session, or every agent session when none is given.

        ``out_tokens`` is what the model received: shaped results and what it
        read back later. ``price`` is USD per million input tokens for results
        without a recorded model price.
        """
        price = input_price() if price is None else price
        where = f"WHERE session_id {'=' if session_id else '<>'} :session_id"
        params = {"session_id": fit_bytes(session_id or CLI_SESSION, 200)}
        with acquire(self.conn) as c:
            cur = c.cursor()
            cur.execute(
                f"""
                SELECT tool, COUNT(*), SUM(shaped), SUM(in_tokens), SUM(out_tokens),
                       SUM({_SAVED} * NVL({_PRICE}, :price)) / 1e6,
                       SUM(CASE WHEN {_PRICE} IS NULL THEN {_SAVED} ELSE 0 END)
                FROM vector_agent_events {where}
                GROUP BY tool ORDER BY SUM({_SAVED}) DESC
                """,
                {**params, "price": price},
            )
            tools = []
            recalls = recalled = unpriced = 0
            usd = 0.0
            for tool, events, shaped, tokens_in, tokens_out, saved_usd, without_price in cur:
                usd += float(saved_usd)
                unpriced += int(without_price)
                if tool == RECALL_TOOL:
                    recalls, recalled = int(events), int(tokens_out)
                    continue
                tools.append(
                    {
                        "tool": tool or "other",
                        "events": int(events),
                        "shaped": int(shaped),
                        "in_tokens": int(tokens_in),
                        "out_tokens": int(tokens_out),
                    }
                )
            cur.execute(
                f"SELECT COUNT(DISTINCT session_id), MIN(created_at) FROM vector_agent_events {where}", params
            )
            sessions, since = cur.fetchone()
            counts = {}
            for name in ("artifacts", "compactions"):
                cur.execute(f"SELECT COUNT(*) FROM vector_agent_{name} {where}", params)
                counts[name] = int(cur.fetchone()[0])
        total = {key: sum(row[key] for row in tools) for key in ("events", "shaped", "in_tokens", "out_tokens")}
        total["out_tokens"] += recalled
        saved = total["in_tokens"] - total["out_tokens"]
        return {
            "sessions": int(sessions),
            "since": since.date().isoformat() if since else None,
            **total,
            "recalls": recalls,
            "recalled_tokens": recalled,
            "saved_tokens": saved,
            "reduction": saved / total["in_tokens"] if total["in_tokens"] else 0.0,
            "saved_usd": usd,
            "input_price": price,
            "unpriced_tokens": unpriced,
            "tools": tools,
            **counts,
        }

    def prune(self, days: float) -> dict[str, int]:
        """Delete output and commands older than ``days``.

        Token counts stay, so the savings in ``stats`` keep adding up.
        """
        old = "WHERE created_at < SYSTIMESTAMP - NUMTODSINTERVAL(:days, 'DAY')"
        with acquire(self.conn) as c:
            cur = c.cursor()
            cur.execute(f"DELETE FROM vector_agent_artifacts {old}", days=days)
            artifacts = cur.rowcount
            cur.execute(
                f"UPDATE vector_agent_events SET source = NULL {old} AND source IS NOT NULL", days=days
            )
            commands = cur.rowcount
            c.commit()
        return {"artifacts": artifacts, "commands": commands}


class OracleSink:
    """Adapts the store to the shaping engine's sink."""

    def __init__(self, store: OracleArtifactStore, session_id: str, call_id: str | None):
        self.store = store
        self.session_id = session_id
        self.call_id = call_id

    def save(self, text: str, label: str) -> str:
        return artifact_ref(self.store.save_artifact(self.session_id, self.call_id, label, text))
