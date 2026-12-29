"""Client for the shared daemon that keeps Oracle warm between hook processes.

Standard library only, Python 3.8+: harnesses start this for every tool call.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
ENV_PREFIX = "ORACLE_VECTOR_AGENT_"
START_TIMEOUT = 12.0
REQUEST_TIMEOUT = 20.0
# After a failed start, give a stopped database a rest before trying again.
RETRY_AFTER = 30.0
MAX_SOCKET_PATH = 100


# A program that prints files, somewhere in a shell command.
READER = re.compile(r"(?:^|[\s;&|(])(?:cat|sed|nl|head|tail|bat|less|more)\s")
# A passing test run is short, yet it is what shows that a failure is gone.
CHECK = re.compile(
    r"(?:^|[\s;&|/(])(?:pytest|py\.test|unittest|tox|nox|vitest|jest|tsc|vue-tsc|mypy|eslint|ruff\s+check|"
    r"node\s.*--test|(?:cargo|go|deno|bun|npm|pnpm|yarn|make|just)\s+(?:run\s+)?"
    r"(?:test|t|check|lint|vet|build|clippy|typecheck|type-check))(?=$|[\s:;&|)-])"
)


# The engine opens these itself, so it does not matter what the harness showed.
DOCUMENT = re.compile(r"\.(?:pdf|docx|pptx|xlsx|ipynb)$", re.IGNORECASE)


class Unavailable(Exception):
    """The daemon cannot serve this request; keep the original tool output."""


def home() -> Path:
    return Path(os.environ.get(ENV_PREFIX + "HOME") or Path.home() / ".oracle-vector-agent")


def debug(message: str) -> None:
    if os.environ.get(ENV_PREFIX + "DEBUG") == "1":
        print("[oracle-vector-agent] " + message, file=sys.stderr)


def run_dir() -> Path:
    path = home() / "run"
    if len(str(path)) + 22 > MAX_SOCKET_PATH:
        path = Path(tempfile.gettempdir()) / "ova-{}".format(os.getuid())
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise Unavailable("{} must be private to this user".format(path))
    return path


def socket_path() -> Path:
    """Name the daemon after what it depends on.

    A new checkout, changed settings, or an edited config therefore reach a
    fresh daemon, and the previous one exits when idle.
    """
    settings = sorted((k, v) for k, v in os.environ.items() if k.startswith(ENV_PREFIX) and k != ENV_PREFIX + "DEBUG")
    config = Path(os.environ.get(ENV_PREFIX + "CONFIG") or home() / "config.json")
    stamp = config.stat().st_mtime_ns if config.exists() else 0
    package = ROOT / "python" / "src" / "oracle_vector_agent"
    code = max((p.stat().st_mtime_ns for p in package.rglob("*.py")), default=0)
    key = json.dumps([str(ROOT), settings, str(config), stamp, code])
    return run_dir() / (hashlib.sha256(key.encode()).hexdigest()[:12] + ".sock")


def _command() -> List[str]:
    python = os.environ.get(ENV_PREFIX + "PYTHON")
    venv = ROOT / "python" / ".venv" / "bin" / "python"
    if not python and venv.exists():
        python = str(venv)
    if python:
        return [python, "-m", "oracle_vector_agent"]
    return ["sh", str(ROOT / "plugin" / "bin" / "oracle-vector-agent")]


def _options() -> List[str]:
    env = os.environ
    options: List[str] = []
    for name, flag in (
        ("RERANKER_MODEL", "--reranker-model"),
        ("ALPHA", "--alpha"),
        ("TEMPERATURE", "--temperature"),
        ("MAX_RERANK_ITEMS", "--max-rerank-items"),
    ):
        if env.get(ENV_PREFIX + name):
            options += [flag, env[ENV_PREFIX + name]]
    if env.get(ENV_PREFIX + "FULL_STACK") == "1":
        options += ["--vector", "--memory"]
    return options


def _connect(path: Path) -> Optional[socket.socket]:
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.connect(str(path))
        return connection
    except OSError:
        connection.close()
        return None


def start(path: Path) -> subprocess.Popen:
    """Start the daemon detached, so it outlives this hook."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "python" / "src")
    log = open(str(path.with_suffix(".log")), "wb")
    with log:
        return subprocess.Popen(
            _command() + ["daemon", "--socket", str(path)] + _options(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            env=env,
            cwd=str(ROOT),
            start_new_session=True,
        )


def warm() -> None:
    """Start the daemon without waiting for it."""
    path = socket_path()
    connection = _connect(path)
    if connection is None:
        start(path)
    else:
        connection.close()


def _open(path: Path) -> socket.socket:
    connection = _connect(path)
    if connection is not None:
        return connection
    failed = path.with_suffix(".failed")
    if failed.exists() and time.time() - failed.stat().st_mtime < RETRY_AFTER:
        raise Unavailable("the last start failed; see {}".format(path.with_suffix(".log")))
    process = start(path)
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        connection = _connect(path)
        if connection is not None:
            failed.unlink() if failed.exists() else None
            return connection
        if process.poll() not in (None, 0):
            failed.touch()
            raise Unavailable("the daemon failed to start; see {}".format(path.with_suffix(".log")))
        time.sleep(0.05)
    raise Unavailable("the daemon is still starting")


def request(op: str, **payload: Any) -> Any:
    """Send one request; raises ``Unavailable`` when it cannot be answered."""
    try:
        connection = _open(socket_path())
        with connection:
            connection.settimeout(REQUEST_TIMEOUT)
            message: Dict[str, Any] = {"op": op, "deadline": time.time() + REQUEST_TIMEOUT}
            message.update(payload)
            connection.sendall(json.dumps(message).encode("ascii") + b"\n")
            with connection.makefile("rb") as reader:
                response = json.loads(reader.readline() or b"{}")
    except (OSError, ValueError) as exc:
        raise Unavailable("{}: {}".format(type(exc).__name__, exc)) from exc
    if not response.get("ok"):
        raise Unavailable(str(response.get("error") or "no answer from the daemon"))
    return response["result"]


def reopened(tool_input: Dict[str, Any], session_id: str) -> None:
    """Tell a running daemon about a short read, which may show lines it just cut."""
    if tool_input.get("tool") != "read" and not READER.search(tool_input.get("command") or ""):
        return
    connection = _connect(socket_path())
    if connection is None:
        return
    message = {"op": "reopened", "input": tool_input, "session_id": session_id}
    try:
        with connection:
            connection.settimeout(1)
            connection.sendall(json.dumps(message).encode("ascii") + b"\n")
    except OSError:
        pass  # Only one example fewer to learn from.


def is_check(command: Any) -> bool:
    """The command may run tests, a type check, or a linter."""
    return isinstance(command, str) and bool(CHECK.search(command))


def shape(
    tool_input: Dict[str, Any],
    session_id: str,
    intent: str = "",
    wrapper: Tuple[str, str] = ("", ""),
    said: str = "",
    model: Optional[str] = None,
    recall: str = 'call the read_artifact tool with ref "{}:START-END".',
) -> Optional[str]:
    """Return the shaped text, or ``None`` to keep the original.

    ``wrapper`` is text the harness put around the output; it is kept as it is.
    ``said`` is what the agent wrote since the last prompt, and ``model`` the
    name of the model, for its token size. ``recall`` says how to read what was
    left out.
    """
    text = tool_input["text"]
    # The engine passes smaller results through; skip the round trip.
    if (
        len(text) < 800
        and not is_check(tool_input.get("command"))
        and not (tool_input.get("tool") == "read" and DOCUMENT.search(tool_input.get("path") or ""))
    ):
        reopened(tool_input, session_id)
        return None
    messages = [{"role": "assistant", "content": said}] if said else []
    outcome = request("shape", input=tool_input, session_id=session_id, intent=intent, messages=messages, model=model)
    if not outcome["steps"]:
        return None
    hint = ""
    if outcome.get("artifact_ref"):
        hint = "\nTo see omitted lines, " + recall.format(outcome["artifact_ref"].rsplit(":", 1)[0])
    return wrapper[0] + outcome["text"] + wrapper[1] + hint
