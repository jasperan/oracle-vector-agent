"""JSON-lines service for harness adapters.

Two transports share one protocol of single-line JSON requests and responses:

* ``run_worker`` serves stdin/stdout for adapters that own a child process
  (pi, OpenCode, Cline);
* ``run_daemon`` serves a private Unix socket for harnesses whose hooks are
  short-lived processes (Claude Code, Codex, Gemini CLI, Qwen Code) and for the
  MCP server. It exits when idle.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import logging
import math
import os
import secrets
import socketserver
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .oracle.config import after_hours, excluded_directories
from .plugin import VectorAgent
from .shaping.types import ShapeOutcome

logger = logging.getLogger(__name__)

DB_CALL_TIMEOUT_MS = 15_000


def _action(statement: Any) -> str:
    """What a statement does, in the words After Hours shows."""
    sql = statement.lstrip().upper() if isinstance(statement, str) else ""
    if sql.startswith(("INSERT ", "UPDATE ", "MERGE ", "DELETE ")):
        return "store"
    if not sql.startswith(("SELECT", "WITH")):
        return "execute"
    if "PREDICTION(" in sql:
        return "rerank"
    if "VECTOR_EMBEDDING(" in sql:
        return "embed"
    if "VECTOR_DISTANCE(" in sql or "FROM VECTOR_AGENT_ARTIFACTS WHERE ID" in sql:
        return "recall"
    return "query"


def _report_operations(request: Callable[[], Any], emit: Callable[[bytes], None]) -> None:
    """Announce each database operation as it starts and ends. Never its SQL, its values, or an error text."""
    import oracledb

    def observe(name: str, arguments: Mapping[str, Any]) -> Callable[[Any], None] | None:
        request_id = request()
        if name not in ("execute", "executemany") or request_id is None:
            return None
        operation = {
            "event": "operation", "request": request_id,
            "id": secrets.token_hex(8), "action": _action(arguments.get("statement")),
        }
        emit(frame({**operation, "phase": "running"}))
        return lambda result: emit(
            frame({**operation, "phase": "failed" if isinstance(result, BaseException) else "success"})
        )

    oracledb.register_params_hook(lambda params: params.set(operation_callback=observe))


class Service:
    """Serves requests over one database connection, reopened when it breaks."""

    def __init__(self, args: argparse.Namespace):
        self._args = args
        self._lock = threading.Lock()
        self._excluded = excluded_directories()
        self.request_id: Any = None  # What a stdio worker is answering.
        self._agent = self._open()

    def _open(self) -> VectorAgent:
        from .cli import open_agent

        agent = open_agent(self._args)
        agent.conn.call_timeout = DB_CALL_TIMEOUT_MS
        return agent

    def _live_agent(self) -> VectorAgent:
        if not self._agent.conn.is_healthy():
            logger.warning("database connection lost; reconnecting")
            self._agent.close()
            self._agent = self._open()
        return self._agent

    def _is_excluded(self, request: dict[str, Any]) -> bool:
        cwd = (request.get("input") or {}).get("cwd")
        if not cwd or not self._excluded:
            return False
        place = Path(cwd).resolve()
        return any(place.is_relative_to(directory) for directory in self._excluded)

    def ready_frame(self) -> dict[str, Any]:
        return {"event": "ready", "session_id": self._agent.session_id, "reranker": self._agent.reranker_model}

    def close(self) -> None:
        self._agent.close()

    def respond(self, line: str | bytes) -> bytes:
        """Answer one request line; a failure becomes an error response."""
        request_id: Any = None
        try:
            request = json.loads(line)
            request_id = request.get("id")
            with self._lock:
                # The client stopped waiting while others were served. Skip the
                # work, or a slow spell would grow into a permanent backlog.
                if time.time() > request.get("deadline", math.inf):
                    raise TimeoutError("the client's deadline has passed")
                self.request_id = request_id
                if self._is_excluded(request):
                    result = _untouched(request)
                else:
                    result = handle(self._live_agent(), request)
            return frame({"id": request_id, "ok": True, "result": result})
        except Exception as exc:
            logger.warning("request failed", exc_info=True)
            return frame({"id": request_id, "ok": False, "error": f"{type(exc).__name__}: {exc}"})


def frame(payload: dict[str, Any]) -> bytes:
    # ASCII output keeps U+2028 out of the stream: Node's readline splits on it.
    return (json.dumps(payload, default=str) + "\n").encode("ascii")


def _untouched(request: dict[str, Any]) -> Any:
    """Answer a request about an excluded directory without touching the database."""
    if request.get("op") == "shape":
        return dataclasses.asdict(ShapeOutcome(text=request["input"].get("text") or ""))
    return {"note": ""} if request.get("op") == "observe" else None


def handle(agent: VectorAgent, request: dict[str, Any]) -> Any:
    op = request.get("op")
    session_id = request.get("session_id")
    if op == "ping":
        return {"pong": True}
    if op == "shape":
        outcome = agent.shape(
            request["input"],
            messages=request.get("messages"),
            intent=request.get("intent"),
            session_id=session_id,
            input_price=request.get("input_price"),
            model=request.get("model"),
        )
        return dataclasses.asdict(outcome)
    if op == "observe":
        return {"note": agent.observe(request["input"], session_id=session_id)}
    if op == "fit_image":
        fitted = agent.fit_image(
            request["data"],
            path=request.get("path"),
            tool_call_id=request.get("tool_call_id"),
            session_id=session_id,
            input_price=request.get("input_price"),
            model=request.get("model"),
        )
        return dataclasses.asdict(fitted) if fitted else None
    if op == "reopened":
        agent.record_reopened(request["input"], session_id=session_id)
        return None
    if op == "rank":
        return {"scores": agent.rank_items(request["items"], query=request.get("query") or "", session_id=session_id)}
    if op == "compact":
        messages, plan = agent.compact(
            request["messages"],
            query=request.get("query"),
            target_tokens=int(request["target_tokens"]),
            session_id=session_id,
            model=request.get("model"),
        )
        return {"messages": messages, "plan": plan.summary()}
    if op == "read_artifact":
        return agent.read_artifact(
            request["ref"],
            offset=request.get("offset"),
            limit=request.get("limit"),
            for_model=True,
            input_price=request.get("input_price"),
            model=request.get("model"),
        )
    if op == "record_recall":
        agent.record_recall(
            request["ref"],
            request["chars"],
            session_id=session_id,
            input_price=request.get("input_price"),
            model=request.get("model"),
        )
        return None
    if op == "recall":
        return {"results": agent.recall(request["query"], session_id=session_id)}
    if op == "stats":
        return agent.stats(session_id)
    if op == "savings":
        return {"session": agent.stats(session_id), "total": agent.store.stats()}
    raise ValueError(f"unknown operation: {op!r}")


def run_worker(args: argparse.Namespace) -> int:
    """Serve one harness process over stdin and stdout."""
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    out = sys.stdout.buffer

    def emit(payload: bytes) -> None:
        out.write(payload)
        out.flush()

    # stdout carries protocol frames only; anything a library prints goes to stderr.
    with contextlib.redirect_stdout(sys.stderr):
        service: Service | None = None
        try:
            if records := after_hours():
                # The driver asks for the callback when it connects.
                _report_operations(lambda: service and service.request_id, emit)
            service = Service(args)
        except Exception as exc:
            emit(frame({"event": "error", "error": f"{type(exc).__name__}: {exc}"}))
            return 1
        emit(frame({**service.ready_frame(), "after_hours": records}))
        try:
            for line in sys.stdin.buffer:
                if line.strip():
                    emit(service.respond(line))
        finally:
            service.close()
    return 0


class _Activity:
    """When the daemon last did something for a client."""

    def __init__(self) -> None:
        self.last = time.monotonic()

    def touch(self) -> None:
        self.last = time.monotonic()


def run_daemon(args: argparse.Namespace) -> int:
    """Serve hook processes on a private Unix socket until idle."""
    import fcntl  # Unix only, like the socket; the stdio worker runs anywhere.

    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(asctime)s %(levelname)s %(message)s")
    path = Path(args.socket)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(path.with_suffix(".lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # Another hook started the daemon first.
        # Bind only once the database answers, so a client that can connect can
        # also be served.
        service = Service(args)
        path.unlink(missing_ok=True)
        activity = _Activity()

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                for line in self.rfile:
                    activity.touch()
                    answer = service.respond(line)
                    with contextlib.suppress(ConnectionError):  # Not every client waits.
                        self.wfile.write(answer)
                    activity.touch()

        previous = os.umask(0o177)
        try:
            server = socketserver.ThreadingUnixStreamServer(str(path), Handler)
            server.daemon_threads = True
        finally:
            os.umask(previous)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            while time.monotonic() - activity.last < args.idle:
                time.sleep(min(5.0, args.idle))
        finally:
            path.unlink(missing_ok=True)
            server.shutdown()
            server.server_close()
            service.close()
    return 0
