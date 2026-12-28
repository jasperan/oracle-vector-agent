"""Artifact, event, and compaction persistence in Oracle."""
from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ..text import artifact_ref
from ..tokens import count_tokens
from .config import acquire, fit_bytes, input_price, read_text

# Commands typed by hand print to a terminal, so they save no model any tokens.
CLI_SESSION = "cli"
RECALL_TOOL = "read_artifact"
# Omitted lines the agent got by opening the file again. That call has its own
# event with its tokens, so this one is left out of the savings.
REOPEN_TOOL = "reopened"
# The step of a picture that was made smaller; every other step is about text.
IMAGE_STEP = "image"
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

    def save_artifact(
        self, session_id: str, call_id: str | None, label: str, text: str, model: str | None = None
    ) -> int:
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
                tokens=count_tokens(text, model),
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

    def cut_model(self, artifact_id: int) -> str | None:
        """Return the model that was given the shaped version of an artifact, if it was recorded."""
        with acquire(self.conn) as c:
            cur = c.cursor()
            cur.execute(
                """
                SELECT JSON_VALUE(stats, '$.model') FROM vector_agent_events
                WHERE artifact_id = :id AND shaped = 1 FETCH FIRST 1 ROW ONLY
                """,
                id=artifact_id,
            )
            row = cur.fetchone()
            return row[0] if row else None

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
        *,
        artifact_id: int | None = None,
        project: str | None = None,
        query: str | None = None,
        kept: list[tuple[int, int]] | None = None,
        ranker: str | None = None,
    ) -> None:
        """Record one result. The keyword arguments say what a cut was based
        on, so that a read-back can later teach the ranker."""
        with acquire(self.conn) as c:
            c.cursor().execute(
                """
                INSERT INTO vector_agent_events
                    (session_id, call_id, tool, source, in_tokens, out_tokens, shaped, steps, stats,
                     artifact_id, project, query, kept, ranker)
                VALUES
                    (:session_id, :call_id, :tool, :source, :in_tokens, :out_tokens, :shaped, :steps, :stats,
                     :artifact_id, :project, :query, :kept, :ranker)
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
                artifact_id=artifact_id,
                project=fit_bytes(project or "", 1000),
                query=fit_bytes(query or "", 2000),
                kept=json.dumps(kept) if kept else None,
                ranker=ranker,
            )
            c.commit()

    def last_run(self, worktree: str, family: str) -> tuple[dict[str, Any], datetime, str] | None:
        """Return the state after the latest run of a check, its time, and its session."""
        with acquire(self.conn) as c:
            cur = c.cursor()
            cur.execute(
                """
                SELECT state, SYS_EXTRACT_UTC(created_at), session_id FROM vector_agent_runs
                WHERE worktree = :worktree AND family = :family
                ORDER BY id DESC FETCH FIRST 1 ROW ONLY
                """,
                worktree=fit_bytes(worktree, 1000),
                family=fit_bytes(family, 1000),
            )
            row = cur.fetchone()
            if row is None:
                return None
            return json.loads(read_text(row[0])), row[1].replace(tzinfo=timezone.utc), row[2]

    def save_run(self, session_id: str, worktree: str, family: str, state: dict[str, Any]) -> None:
        """Replace the state of a check; only the latest is ever compared."""
        place = {"worktree": fit_bytes(worktree, 1000), "family": fit_bytes(family, 1000)}
        with acquire(self.conn) as c:
            cur = c.cursor()
            cur.execute("DELETE FROM vector_agent_runs WHERE worktree = :worktree AND family = :family", place)
            cur.execute(
                """
                INSERT INTO vector_agent_runs (session_id, worktree, family, state)
                VALUES (:session_id, :worktree, :family, :state)
                """,
                {**place, "session_id": fit_bytes(session_id, 200), "state": json.dumps(state)},
            )
            c.commit()

    def rename_project(self, old_worktree: str, old_project: str, worktree: str, project: str) -> None:
        with acquire(self.conn) as c:
            cur = c.cursor()
            for table, column, old, new in (
                ("vector_agent_runs", "worktree", old_worktree, worktree),
                ("vector_agent_fixes", "project", old_project, project),
            ):
                cur.execute(
                    f"UPDATE {table} SET {column} = :new WHERE {column} = :old",
                    new=fit_bytes(new, 1000),
                    old=fit_bytes(old, 1000),
                )
            c.commit()

    def save_fix(self, project: str, failures: list[dict[str, str]], files: list[str], diff: str) -> None:
        with acquire(self.conn) as c:
            c.cursor().execute(
                """
                INSERT INTO vector_agent_fixes (project, failures, files, diff)
                VALUES (:project, :failures, :files, :diff)
                """,
                project=fit_bytes(project, 1000),
                failures=json.dumps(failures),
                files=json.dumps(files),
                diff=diff,
            )
            c.commit()

    def find_fix(self, project: str, name: str, error: str, *, any_name: bool) -> dict[str, Any] | None:
        """Find the latest change that made this error go away, in the same
        test if possible and in another one only with ``any_name``."""
        with acquire(self.conn) as c:
            cur = c.cursor()
            cur.execute(
                """
                SELECT f.id, x.name, f.files, f.diff, f.created_at
                FROM vector_agent_fixes f,
                     JSON_TABLE(f.failures, '$[*]' COLUMNS (
                         name VARCHAR2(4000) PATH '$.name', error VARCHAR2(4000) PATH '$.error')) x
                WHERE f.project = :project AND x.error = :error AND (x.name = :name OR :any_name = 1)
                ORDER BY CASE WHEN x.name = :name THEN 0 ELSE 1 END, f.id DESC
                FETCH FIRST 1 ROW ONLY
                """,
                project=fit_bytes(project, 1000),
                error=fit_bytes(error, 4000),
                name=fit_bytes(name, 4000),
                any_name=int(any_name),
            )
            row = cur.fetchone()
            if row is None:
                return None
            return {
                "id": int(row[0]),
                "name": row[1],
                "files": json.loads(read_text(row[2])),
                "diff": read_text(row[3]),
                "created_at": row[4],
            }

    def read_backs(self) -> Iterator[dict[str, Any]]:
        """Yield every cut with a question, its text, and the ranges read back later."""
        with acquire(self.conn) as c:
            cur = c.cursor()
            cur.execute(
                """
                SELECT e.artifact_id, e.tool, e.source, e.query, e.kept, a.text,
                       (SELECT JSON_ARRAYAGG(r.source RETURNING CLOB) FROM vector_agent_events r
                        WHERE r.tool IN (:recall, :reopen) AND r.artifact_id = e.artifact_id)
                FROM vector_agent_events e JOIN vector_agent_artifacts a ON a.id = e.artifact_id
                WHERE e.query IS NOT NULL AND e.kept IS NOT NULL AND e.session_id <> :cli
                  AND EXISTS (SELECT 1 FROM vector_agent_events r
                              WHERE r.tool IN (:recall, :reopen) AND r.artifact_id = e.artifact_id)
                ORDER BY e.id
                """,
                recall=RECALL_TOOL,
                reopen=REOPEN_TOOL,
                cli=CLI_SESSION,
            )
            for artifact_id, tool, source, query, kept, text, refs in cur:
                yield {
                    "artifact_id": int(artifact_id),
                    "tool": tool,
                    "source": source,
                    "query": query,
                    "kept": json.loads(read_text(kept)),
                    "text": read_text(text),
                    "refs": json.loads(read_text(refs)),
                }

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
        events = f"{where} AND tool <> '{REOPEN_TOOL}'"
        with acquire(self.conn) as c:
            cur = c.cursor()
            cur.execute(
                f"""
                SELECT tool, COUNT(*), SUM(shaped), SUM(in_tokens), SUM(out_tokens),
                       SUM({_SAVED} * NVL({_PRICE}, :price)) / 1e6,
                       SUM(CASE WHEN {_PRICE} IS NULL THEN {_SAVED} ELSE 0 END)
                FROM vector_agent_events {events}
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
                f"""
                SELECT JSON_VALUE(steps, '$[0]'), COUNT(*), SUM(in_tokens), SUM(out_tokens)
                FROM vector_agent_events {where} AND shaped = 1
                GROUP BY JSON_VALUE(steps, '$[0]') ORDER BY SUM({_SAVED}) DESC
                """,
                params,
            )
            filters = [
                {"filter": name, "events": int(count), "in_tokens": int(tokens_in), "out_tokens": int(tokens_out)}
                for name, count, tokens_in, tokens_out in cur
            ]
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
            "filters": filters,
            **counts,
        }

    def prune(self, days: float) -> dict[str, int]:
        """Delete output and commands older than ``days``.

        Token counts stay, so the savings in ``stats`` keep adding up. Runs and
        fixes hold error messages and code, so they go as well.
        """
        old = "WHERE created_at < SYSTIMESTAMP - NUMTODSINTERVAL(:days, 'DAY')"
        with acquire(self.conn) as c:
            cur = c.cursor()
            cur.execute(f"DELETE FROM vector_agent_artifacts {old}", days=days)
            artifacts = cur.rowcount
            cur.execute(
                f"""UPDATE vector_agent_events SET source = NULL, query = NULL {old}
                    AND (source IS NOT NULL OR query IS NOT NULL)""",
                days=days,
            )
            commands = cur.rowcount
            removed = {}
            for name in ("runs", "fixes"):
                cur.execute(f"DELETE FROM vector_agent_{name} {old}", days=days)
                removed[name] = cur.rowcount
            c.commit()
        return {"artifacts": artifacts, "commands": commands, **removed}


class OracleSink:
    """Adapts the store to the shaping engine's sink."""

    def __init__(
        self, store: OracleArtifactStore, session_id: str, call_id: str | None, model: str | None = None
    ):
        self.store = store
        self.session_id = session_id
        self.call_id = call_id
        self.model = model
        self.saved = ""

    def save(self, text: str, label: str) -> str:
        self.saved = text
        return artifact_ref(self.store.save_artifact(self.session_id, self.call_id, label, text, self.model))
