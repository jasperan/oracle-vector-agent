"""Artifact, event, and compaction persistence in Oracle."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from ..text import artifact_ref
from ..tokens import count_tokens
from .config import acquire, fit_bytes, read_text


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

    def stats(self, session_id: str | None = None) -> dict[str, Any]:
        """Summarize one session, or every session when none is given."""
        where = "WHERE session_id = :session_id" if session_id else ""
        params = {"session_id": fit_bytes(session_id, 200)} if session_id else {}
        with acquire(self.conn) as c:
            cur = c.cursor()
            cur.execute(
                f"""
                SELECT COUNT(*), NVL(SUM(in_tokens), 0), NVL(SUM(out_tokens), 0), NVL(SUM(shaped), 0)
                FROM vector_agent_events {where}
                """,
                params,
            )
            events, tokens_in, tokens_out, shaped = map(int, cur.fetchone())
            counts = {}
            for name in ("artifacts", "compactions"):
                cur.execute(f"SELECT COUNT(*) FROM vector_agent_{name} {where}", params)
                counts[name] = int(cur.fetchone()[0])
        return {
            "events": events,
            "shaped": shaped,
            "in_tokens": tokens_in,
            "out_tokens": tokens_out,
            "saved_tokens": tokens_in - tokens_out,
            "reduction": 1 - tokens_out / tokens_in if tokens_in else 0.0,
            **counts,
        }

    def prune(self, days: float) -> dict[str, int]:
        """Delete stored output and telemetry older than ``days``."""
        deleted = {}
        with acquire(self.conn) as c:
            cur = c.cursor()
            for name in ("artifacts", "events", "compactions"):
                cur.execute(
                    f"DELETE FROM vector_agent_{name} "
                    "WHERE created_at < SYSTIMESTAMP - NUMTODSINTERVAL(:days, 'DAY')",
                    days=days,
                )
                deleted[name] = cur.rowcount
            c.commit()
        return deleted


class OracleSink:
    """Adapts the store to the shaping engine's sink."""

    def __init__(self, store: OracleArtifactStore, session_id: str, call_id: str | None):
        self.store = store
        self.session_id = session_id
        self.call_id = call_id

    def save(self, text: str, label: str) -> str:
        return artifact_ref(self.store.save_artifact(self.session_id, self.call_id, label, text))
