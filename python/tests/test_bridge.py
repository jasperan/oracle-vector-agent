"""Hook and MCP bridge tests against a stub daemon."""
from __future__ import annotations

import json
import os
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

BRIDGE = Path(__file__).resolve().parents[2] / "plugin" / "bridge"
sys.path.insert(0, str(BRIDGE))

import client  # noqa: E402
import hooks  # noqa: E402

LONG = "\n".join(f"line {i} of a long result" for i in range(100))


@pytest.fixture
def env(tmp_path, monkeypatch) -> dict[str, str]:
    for name in list(os.environ):
        if name.startswith("ORACLE_VECTOR_AGENT_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("ORACLE_VECTOR_AGENT_HOME", str(tmp_path))
    return dict(os.environ)


@pytest.fixture
def daemon(env):
    """Answer like the real daemon: shape everything, know one artifact."""
    requests: list[dict] = []

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            for line in self.rfile:
                request = json.loads(line)
                requests.append(request)
                if request["op"] == "shape":
                    result = {"text": "SHORT", "steps": ["window"], "artifact_ref": "local://000007.log:1-100"}
                else:
                    result = {"text": "line 9", "start": 9, "end": 9, "total_lines": 100, "truncated": False}
                self.wfile.write(json.dumps({"id": None, "ok": True, "result": result}).encode() + b"\n")

    path = str(client.socket_path())
    with socketserver.ThreadingUnixStreamServer(path, Handler) as server:
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield requests
        server.shutdown()


def run(env, *arguments, stdin) -> subprocess.CompletedProcess:
    text = stdin if isinstance(stdin, str) else json.dumps(stdin)
    return subprocess.run(
        [sys.executable, str(BRIDGE), *arguments], input=text, env=env, capture_output=True, text=True, timeout=60
    )


SHAPED = 'SHORT\nTo see omitted lines, call the read_artifact tool with ref "local://000007.log:START-END".'


@pytest.mark.parametrize(
    ("harness", "event", "find"),
    [
        (
            "codex",
            {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_response": LONG, "model": "gpt-test"},
            lambda answer: answer["reason"] if answer["decision"] == "block" else None,
        ),
        (
            "qwen",
            {"hook_event_name": "PostToolUse", "tool_name": "run_shell_command", "tool_response": {"llmContent": LONG}},
            lambda answer: answer["hookSpecificOutput"]["updatedToolOutput"]["llmContent"],
        ),
    ],
)
def test_hook_answers(env, daemon, harness, event, find):
    prompt = {"hook_event_name": "UserPromptSubmit", "session_id": "s", "prompt": "find the slow query"}
    assert run(env, "hook", harness, stdin=prompt).stdout == ""
    result = run(env, "hook", harness, stdin={**event, "session_id": "s", "tool_input": {"command": "make"}})
    assert find(json.loads(result.stdout)) == SHAPED
    request = daemon[-1]
    assert request["intent"] == "find the slow query"
    assert request["input"]["command"] == "make" and request["input"]["text"] == LONG
    assert request["model"] == event.get("model")


PRINT_LONG = "for i in $(seq 100); do echo line $i of a long result; done"


def test_run_shapes_and_keeps_the_exit_code_and_directory(env, daemon, tmp_path):
    run(env, "intent-json", stdin={"session_id": "s", "prompt": "find the slow query"})
    ended = tmp_path / "pwd"
    command = f"cd /usr; {PRINT_LONG}; exit 3"
    result = run(env, "run", "--session", "s", "--pwd", str(ended), "--", command, stdin="")
    assert result.returncode == 3
    assert result.stdout.startswith("SHORT\nTo see omitted lines, run: ") and "read local://000007.log:START-END" in result.stdout
    assert ended.read_text() == "/usr\n"
    shape = next(request for request in daemon if request["op"] == "shape")
    assert shape["intent"] == "find the slow query" and shape["input"]["command"] == command
    assert run(env, "read", "local://000007.log:9-9", stdin="").stdout.startswith("line 9")


def test_run_without_a_database_prints_everything(env):
    env = {**env, "ORACLE_VECTOR_AGENT_PYTHON": "/bin/false"}
    result = run(env, "run", "--", PRINT_LONG, stdin="")
    assert result.stdout.splitlines() == [f"line {i} of a long result" for i in range(1, 101)] and result.returncode == 0


def test_run_passes_on_the_output_of_a_stopped_command(env, daemon):
    command = [sys.executable, str(BRIDGE), "run", "--", f"{PRINT_LONG}; exec sleep 30"]
    process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, text=True)
    time.sleep(1.5)
    process.terminate()
    output, _ = process.communicate(timeout=10)
    assert output.splitlines()[-1] == "line 100 of a long result" and process.returncode == 143
    assert not daemon


def test_run_does_not_wait_for_a_server_left_behind(env, daemon):
    started = time.monotonic()
    result = run(env, "run", "--", "sleep 20 & echo started", stdin="")
    assert result.stdout == "started\n" and time.monotonic() - started < 10


def test_gemini_answer_says_nothing_was_blocked(env, daemon):
    event = {
        "hook_event_name": "AfterTool",
        "session_id": "s",
        "tool_name": "read_file",
        "tool_input": {"file_path": "a.py", "start_line": 40},
        "tool_response": {"llmContent": [{"text": LONG}]},
    }
    answer = json.loads(run(env, "hook", "gemini", stdin=event).stdout)
    assert answer["decision"] == "deny"
    assert answer["reason"].startswith("nothing was blocked") and answer["reason"].endswith(SHAPED)
    assert daemon[-1]["input"]["first_line"] == 40 and daemon[-1]["input"]["ranged"] is True


def test_short_checks_and_the_latest_message_reach_the_engine(env, daemon, tmp_path):
    transcript = tmp_path / "rollout.jsonl"
    message = lambda role, text: {"type": "response_item", "payload": {"type": "message", "role": role, "content": [{"text": text}]}}  # noqa: E731
    rows = [message("user", "fix it"), message("assistant", "Now the token test."), {"type": "event_msg", "payload": {"type": "token_count"}}]
    transcript.write_text("".join(json.dumps(row) + "\n" for row in rows))
    event = {
        "hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_response": "3 passed in 0.1s", "cwd": "/work",
        "tool_input": {"command": "uv run pytest -q"}, "transcript_path": str(transcript),
    }
    assert run(env, "hook", "codex", stdin=event).stdout
    assert daemon[-1]["input"]["cwd"] == "/work"
    assert daemon[-1]["messages"] == [{"role": "assistant", "content": "Now the token test."}]
    transcript.write_text(transcript.read_text() + json.dumps(message("user", "something else")) + "\n")
    run(env, "hook", "codex", stdin=event)
    assert daemon[-1]["messages"] == []


def test_a_short_read_reaches_the_engine_and_stays_as_it_is(env, daemon):
    for command, op in (("sed -n 9,12p a.py", "reopened"), ("echo done", None)):
        daemon.clear()
        event = {
            "hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_response": "x = 1", "session_id": "s",
            "tool_input": {"command": command},
        }
        assert run(env, "hook", "codex", stdin=event).stdout == ""
        time.sleep(0.2)
        assert [request["op"] for request in daemon] == ([op] if op else [])


@pytest.mark.parametrize(
    "row",
    [
        {"type": "assistant", "message": {"role": "model", "parts": [{"text": "hm", "thought": True}, {"text": "Next"}]}},
        {"type": "gemini", "content": "Next"},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Next"}]}},
    ],
)
def test_transcript_rows(row):
    assert hooks._message(row) == ("assistant", "Next")


@pytest.mark.parametrize(
    "event",
    [
        {"tool_name": "Bash", "tool_response": "small"},
        {"tool_name": "mcp__oracle-vector-agent__read_artifact", "tool_response": LONG},
        {"tool_name": "write_file", "tool_response": LONG},
        {"tool_name": "Bash", "tool_response": {"content": [{"type": "image", "data": "x"}]}},
        {"tool_name": "Bash", "tool_response": None},
    ],
)
def test_hooks_leave_other_results_alone(env, daemon, event):
    result = run(env, "hook", "codex", stdin={"hook_event_name": "PostToolUse", **event})
    assert (result.returncode, result.stdout) == (0, "")
    assert not daemon


@pytest.mark.parametrize("stdin", ["", "not json", "[]"])
def test_hooks_survive_bad_input(env, stdin):
    result = run(env, "hook", "codex", stdin=stdin)
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def test_hook_keeps_output_when_the_database_is_down(env):
    env["ORACLE_VECTOR_AGENT_DSN"] = "app/x@127.0.0.1:1/NOPE"
    event = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_response": LONG}
    for _ in range(2):
        result = run(env, "hook", "codex", stdin=event)
        assert (result.returncode, result.stdout) == (0, "")
    # The second call must not have started another daemon.
    assert len(list(Path(env["ORACLE_VECTOR_AGENT_HOME"], "run").glob("*.failed"))) == 1


def test_run_dir_must_be_private(env, tmp_path):
    client.run_dir()
    (tmp_path / "run").chmod(0o755)
    with pytest.raises(client.Unavailable):
        client.run_dir()


def test_deep_home_directory_still_fits_a_socket(env, tmp_path, monkeypatch):
    monkeypatch.setenv("ORACLE_VECTOR_AGENT_HOME", str(tmp_path / ("d" * 120)))
    assert len(str(client.socket_path())) < 104


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [({"offset": 0, "limit": 10}, (1, True)), ({"offset": 40}, (41, True)), ({"end_line": 9}, (1, True)), ({}, (1, False))],
)
def test_read_ranges(arguments, expected):
    assert hooks._read_range("read", arguments) == expected


@pytest.mark.parametrize(
    ("head", "tail"),
    [
        ("<untrusted_context>\nOutput: ", "\nExit Code: 1\nProcess Group PGID: 42\n</untrusted_context>"),
        ("Directory: (root)\nOutput (stdout and stderr combined): ", "\nError: (none)\nExit Code: 0"),
        ("<untrusted_context>\n", "\n</untrusted_context>"),
        ("", ""),
    ],
)
def test_harness_framing_is_kept_apart(head, tail):
    body = '{"a": 1}\nOutput: not framing\nlast'
    assert hooks.unwrap(head + body + tail) == (head, body, tail)


def frames(*messages: dict) -> str:
    return "".join(json.dumps({"jsonrpc": "2.0", **message}) + "\n" for message in messages)


def answers(result: subprocess.CompletedProcess) -> dict:
    return {message["id"]: message for message in map(json.loads, result.stdout.splitlines())}


def test_mcp_recall_server(env, daemon):
    result = run(
        env,
        "mcp",
        stdin=frames(
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {"name": "read_artifact", "arguments": {"ref": "local://7.log:9-9"}}},
            {"id": 4, "method": "tools/call", "params": {"name": "read_artifact", "arguments": {}}},
            {"id": 5, "method": "nope"},
        ),
    )
    replies = answers(result)
    assert replies[1]["result"]["protocolVersion"] == "2025-06-18"
    assert [tool["name"] for tool in replies[2]["result"]["tools"]] == ["read_artifact"]
    assert replies[3]["result"]["content"][0]["text"] == "line 9"
    assert replies[4]["result"]["isError"] is True
    assert replies[5]["error"]["code"] == -32601
    assert len(replies) == 5


UPSTREAM = """
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if m["method"] == "tools/list":
        r = {"tools": [{"name": "big", "inputSchema": {"type": "object"}}]}
    elif m["method"] == "tools/call":
        text = m["params"]["arguments"]["text"]
        r = {"content": [{"type": "text", "text": text}], "structuredContent": {"text": text}}
    else:
        r = {"echo": m["method"]}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
sys.exit(3)
"""


def test_mcp_proxy_shapes_results_and_adds_recall(env, daemon):
    call = lambda i, text: {"id": i, "method": "tools/call", "params": {"name": "big", "arguments": {"text": text}}}  # noqa: E731
    result = run(
        env, "mcp", "--", sys.executable, "-c", UPSTREAM,
        stdin=frames({"id": "a", "method": "initialize"}, {"id": 2, "method": "tools/list"}, call(3, LONG), call(4, "small")),
    )
    replies = answers(result)
    assert replies["a"]["result"] == {"echo": "initialize"}
    assert [tool["name"] for tool in replies[2]["result"]["tools"]] == ["big", "read_artifact"]
    assert replies[3]["result"] == {"content": [{"type": "text", "text": SHAPED}]}
    assert replies[4]["result"]["structuredContent"] == {"text": "small"}
    assert result.returncode == 3
