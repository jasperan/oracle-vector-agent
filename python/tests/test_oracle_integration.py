"""Tests against a live Oracle schema with the ONNX models loaded."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from oracle_vector_agent.oracle import OracleArtifactStore, OracleOnnxReranker
from oracle_vector_agent.oracle.embedder import OracleOnnxEmbedder
from oracle_vector_agent.oracle.langgraph import VectorAgentGraph, make_pre_model_hook
from oracle_vector_agent.oracle.reranker import model_exists, model_size_bytes
from oracle_vector_agent.oracle.schema import ensure_schema
from oracle_vector_agent.oracle.vector import OracleVectorIndex
from oracle_vector_agent.plugin import ShapedTool, VectorAgent
from oracle_vector_agent.shaping.types import ShapeInput

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
QUERY = "fix the failing token refresh test"


@pytest.fixture
def agent(oracle_conn, session_id):
    agent = VectorAgent(conn=oracle_conn, session_id=session_id, enable_vector=False, enable_memory=False)
    yield agent
    agent.close()


def test_output() -> str:
    lines = [f"tests/a.py::test_pass_{i} PASSED" for i in range(60)]
    return "\n".join(
        [
            "============================= test session starts ==============================",
            *lines,
            "=================================== FAILURES ===================================",
            "E       assert 200 == 401",
            "FAILED tests/test_auth.py::test_expired_token - assert 200 == 401",
            "========================= 60 passed, 1 failed in 0.42s ==========================",
        ]
    )


test_output.__test__ = False


def log_output() -> str:
    lines = [f"2026-12-21 INFO request {i} served in {i % 7} ms" for i in range(120)]
    lines[73] = "2026-12-21 ERROR token refresh failed: 401 unauthorized for user ada"
    return "\n".join(lines)


def test_artifacts_and_stats(oracle_conn, session_id):
    store = OracleArtifactStore(oracle_conn)
    artifact_id = store.save_artifact(session_id, "call-1", "bash", "hello\nline 2")
    assert store.get_artifact(artifact_id).text == "hello\nline 2"
    store.record_event(session_id, "call-1", "bash", "pytest", 100, 40, ["tests"], {"x": 1})
    stats = store.stats(session_id)
    assert (stats["events"], stats["saved_tokens"], stats["artifacts"]) == (1, 60, 1)


def test_savings_are_net_of_recalls_and_priced_per_model(oracle_conn, session_id):
    store = OracleArtifactStore(oracle_conn)
    store.record_event(session_id, "1", "bash", "pytest", 3_000_000, 1_000_000, ["tests"], {"input_price": 5})
    store.record_event(session_id, "2", "grep", "TODO", 1_000_000, 500_000, ["window"], {})
    store.record_event(session_id, None, "read_artifact", "local://1.log", 0, 250_000, [], {"input_price": 5})
    stats = store.stats(session_id, price=2.0)
    assert [row["tool"] for row in stats["tools"]] == ["bash", "grep"]
    assert (stats["events"], stats["in_tokens"], stats["out_tokens"]) == (2, 4_000_000, 1_750_000)
    assert (stats["recalls"], stats["recalled_tokens"], stats["saved_tokens"]) == (1, 250_000, 2_250_000)
    assert stats["saved_usd"] == pytest.approx(2 * 5 + 0.5 * 2 - 0.25 * 5)
    assert stats["unpriced_tokens"] == 500_000


def test_totals_leave_out_commands_run_by_hand(oracle_conn, session_id, monkeypatch):
    # A session name of its own stands in for the shared one.
    monkeypatch.setattr("oracle_vector_agent.oracle.store.CLI_SESSION", session_id)
    store = OracleArtifactStore(oracle_conn)
    before = store.stats()["in_tokens"]
    store.record_event(session_id, "1", "bash", "cat a.log", 9_000_000_000, 1, ["window"], {})
    assert store.stats()["in_tokens"] - before < 9_000_000_000
    assert store.stats(session_id)["in_tokens"] == 9_000_000_000


def test_savings_count_from_what_the_harness_would_have_shown(agent):
    agent.shape({"tool": "bash", "command": "cat app.log", "text": log_output(), "shown_chars": 1200})
    stats = agent.stats()
    assert stats["in_tokens"] == 300 and 0 < stats["saved_tokens"] < 300
    agent.shape({"tool": "bash", "command": "cat app.log", "text": log_output(), "shown_chars": 40})
    assert agent.stats()["saved_tokens"] == stats["saved_tokens"]


def test_oversized_and_multibyte_labels_fit_their_columns(oracle_conn, session_id):
    store = OracleArtifactStore(oracle_conn)
    artifact_id = store.save_artifact(session_id, "c" * 300, "é" * 200, "日本語" * 50_000)
    assert store.get_artifact(artifact_id).text == "日本語" * 50_000


def test_prune_deletes_only_old_rows(oracle_conn, session_id):
    store = OracleArtifactStore(oracle_conn)
    old = store.save_artifact(session_id, "old", "bash", "old")
    new = store.save_artifact(session_id, "new", "bash", "new")
    oracle_conn.cursor().execute(
        "UPDATE vector_agent_artifacts SET created_at = SYSTIMESTAMP - INTERVAL '90' DAY WHERE id = :id", id=old
    )
    store.record_event(session_id, "old", "bash", "deploy --token hunter2", 100, 40, ["window"], {})
    oracle_conn.cursor().execute(
        "UPDATE vector_agent_events SET created_at = SYSTIMESTAMP - INTERVAL '90' DAY WHERE session_id = :s", s=session_id
    )
    oracle_conn.commit()
    assert store.prune(60)["artifacts"] >= 1
    assert store.get_artifact(old) is None and store.get_artifact(new) is not None
    cursor = oracle_conn.cursor()
    cursor.execute("SELECT source FROM vector_agent_events WHERE session_id = :s", s=session_id)
    assert cursor.fetchall() == [(None,)]
    assert store.stats(session_id)["saved_tokens"] == 60


def test_an_older_schema_gains_the_new_columns(oracle_conn, session_id):
    cursor = oracle_conn.cursor()
    cursor.execute("ALTER TABLE vector_agent_events DROP (artifact_id, project, query, kept, ranker)")
    cursor.execute("DROP TABLE vector_agent_fixes")
    ensure_schema(oracle_conn)
    ensure_schema(oracle_conn)
    OracleArtifactStore(oracle_conn).record_event(session_id, "1", "bash", "x", 10, 5, ["window"], {}, query="why")
    cursor.execute("SELECT query FROM vector_agent_events WHERE session_id = :s", s=session_id)
    assert cursor.fetchall() == [("why",)]


def test_a_check_is_compared_and_its_fix_remembered(agent, tmp_path, monkeypatch):
    monkeypatch.setenv("ORACLE_VECTOR_AGENT_HOME", str(tmp_path / "home"))
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    source = repo / "auth.py"

    def run(body: str, text: str):
        source.write_text(body)
        return agent.shape({"tool": "bash", "command": "pytest", "text": text, "cwd": str(repo)})

    failing = test_output().replace("assert 200 == 401", "AssertionError: expired token was accepted by login")
    assert "Compared" not in run("LIMIT = 0\n", failing).text
    fixed = run("LIMIT = 60\n", "61 passed in 0.40s")
    assert fixed.steps == ["progress"] and fixed.text.endswith("\n61 passed in 0.40s")
    assert "1 → 0 failures" in fixed.text and "tests/test_auth.py::test_expired_token" in fixed.text
    again = run("LIMIT = 0\n", failing)
    assert again.steps == ["tests", "progress"]
    assert "Seen before" in again.text and "+LIMIT = 60" in again.text
    assert "went away after the change below" in again.text


def test_runs_and_fixes_move_to_a_new_name(oracle_conn, session_id):
    store = OracleArtifactStore(oracle_conn)
    failure = {"name": "t", "error": "KeyError: 'eu'"}
    for place in (session_id, f"{session_id}-other"):
        store.save_run(session_id, place, "pytest", {"in": place})
        store.save_fix(place, [failure], ["a.py"], place)
    store.rename_project(session_id, session_id, f"{session_id}-new", f"{session_id}-new")
    assert store.last_run(session_id, "pytest") is None
    assert store.find_fix(session_id, "t", failure["error"], any_name=False) is None
    for place, was in ((f"{session_id}-new", session_id), (f"{session_id}-other", f"{session_id}-other")):
        assert store.last_run(place, "pytest")[0] == {"in": was}
        assert store.find_fix(place, "t", failure["error"], any_name=False)["diff"] == was


def test_read_backs_carry_what_the_cut_was_based_on(agent, session_id):
    shaped = agent.shape(
        {"tool": "bash", "command": "cat app.log", "text": log_output(), "purpose": "Finding the refresh error"},
        messages=[{"role": "user", "content": QUERY}],
    )
    base = shaped.artifact_ref.rsplit(":", 1)[0]
    agent.read_artifact(f"{base}:9-12", for_model=True)
    artifact_id = int(base.split("//")[1].split(".")[0])
    [found] = [row for row in agent.store.read_backs() if row["artifact_id"] == artifact_id]
    assert found["query"] == f"Finding the refresh error {QUERY}"
    assert found["refs"] == [f"{base}:9-12"] and found["text"] == log_output()
    assert any(first <= 74 <= last for first, last in found["kept"])


def test_artifact_ranges(agent, session_id):
    text = "\n".join(f"line {i}" for i in range(1, 11))
    ref = f"local://{agent.store.save_artifact(session_id, None, 'bash', text):06d}.log"
    found = agent.read_artifact(f"{ref}:3-5")
    assert (found["text"], found["start"], found["end"], found["truncated"]) == ("line 3\nline 4\nline 5", 3, 5, False)
    assert agent.read_artifact(ref, offset=8, limit=2)["text"] == "line 8\nline 9"
    assert agent.read_artifact(f"{ref}:4-9", offset=2, limit=1)["text"] == "line 5"
    with pytest.raises(ValueError, match="outside"):
        agent.read_artifact(f"{ref}:40-50")
    with pytest.raises(ValueError, match="not found"):
        agent.read_artifact("local://999999999.log")


def test_reranker_prefers_relevant_text(oracle_conn):
    assert model_exists(oracle_conn, "TOOL_OUTPUT_RANKER_V2")
    assert model_size_bytes(oracle_conn, "TOOL_OUTPUT_RANKER_V2") > 0
    reranker = OracleOnnxReranker(oracle_conn)
    scores = reranker.probabilities(QUERY, ["navbar css", "test_token_refresh FAILED expected 200 got 401"])
    assert scores[1] > scores[0]


def test_blank_and_multibyte_lines_do_not_disable_the_ranker(oracle_conn):
    scores = OracleOnnxReranker(oracle_conn).raw_scores("why did login fail", ["login failed", "", "日本語" * 1300])
    assert len(scores) == 3 and scores[0] > scores[1]


def test_vector_recall_and_scratch_cleanup(oracle_conn, session_id):
    index = OracleVectorIndex(oracle_conn, OracleOnnxEmbedder(oracle_conn))
    items = [f"unrelated styling note {i}" for i in range(30)]
    items[4] = ""
    items[17] = "token refresh fails with 401 when the access token expires"
    ranked = index.two_stage_rank("why does token refresh fail", items, OracleOnnxReranker(oracle_conn), k=5)
    assert ranked[0][0] == 17
    cursor = oracle_conn.cursor()
    cursor.execute(f"SELECT COUNT(*) FROM {index.table_name} WHERE JSON_VALUE(metadata, '$.session_id') = 'scratch'")
    assert cursor.fetchone()[0] == 0


def test_shape_and_recall_round_trip(agent):
    messages = [{"role": "user", "content": QUERY}]
    tests = agent.shape({"tool": "bash", "command": "pytest tests/", "text": test_output()}, messages=messages)
    assert "test_expired_token" in tests.text and "test_pass_0 PASSED" not in tests.text
    log = agent.shape({"tool": "bash", "command": "cat app.log", "text": log_output()}, messages=messages)
    assert "401 unauthorized" in log.text
    assert agent.read_artifact(log.artifact_ref)["text"] == log_output()
    assert agent.scorer.usage.calls >= 1 and not agent.scorer.usage.failures
    stats = agent.stats()
    assert stats["shaped"] == 2 and stats["saved_tokens"] > 0


def test_shaped_tool_decorator(agent):
    @ShapedTool(agent, tool="bash")
    def run(command: str) -> str:
        return log_output()

    assert "401 unauthorized" in run(command="cat app.log")
    assert len(run(command="cat app.log")) < len(log_output()) / 3


def test_rank_items_with_vector_recall(oracle_conn, session_id):
    agent = VectorAgent(conn=oracle_conn, session_id=session_id, enable_memory=False, vector_threshold=10)
    items = [f"unrelated filler line {i}" for i in range(30)]
    items[17] = "tests/test_auth.py::test_token_refresh FAILED expected 200 got 401"
    scores = agent.rank_items(items, query=QUERY)
    assert max(range(30), key=lambda i: scores[i]) == 17


def conversation(turns: int = 8) -> list[dict]:
    return [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"turn {i} token refresh " + "x y " * 100}
        for i in range(turns)
    ]


def test_compaction_uses_the_ranker(agent):
    messages = conversation(30)
    compacted, plan = agent.compact(messages, query="token refresh", target_tokens=1000)
    assert plan.used_ranker and plan.tokens_after <= 1000 < plan.tokens_before
    assert compacted[-1] is messages[-1]
    assert agent.stats()["compactions"] == 1


def test_pre_model_hook(agent):
    hook = make_pre_model_hook(agent, target_tokens=300)
    short = conversation(1)
    assert hook({"messages": short}) == {"llm_input_messages": short}
    assert 0 < len(hook({"messages": conversation()})["llm_input_messages"]) < 8


def test_langgraph_checkpoints_and_plans(agent, oracle_config, session_id):
    with VectorAgentGraph(agent, oracle_config) as graph:
        result = graph.invoke(
            {
                "messages": [{"role": "user", "content": QUERY}],
                "shape_input": {"tool": "bash", "command": "pytest tests/", "text": test_output(), "tool_call_id": "c1"},
            }
        )
        assert result["shape_result"]["out_tokens"] < result["shape_result"]["in_tokens"]
        assert result["messages"][-1]["tool_call_id"] == "c1"
        assert graph.checkpoint() is not None
        result = graph.invoke({"messages": conversation(), "compact_request": {"target_tokens": 300}})
        assert result["compaction"]["tokens_after"] < result["compaction"]["tokens_before"]
        assert graph.compaction_plans()


def test_agent_memory_recall(oracle_conn, session_id):
    agent = VectorAgent(conn=oracle_conn, session_id=session_id, enable_vector=False)
    assert agent.memory is not None
    agent.shape(
        ShapeInput(tool="bash", command="cat app.log", text=log_output()),
        messages=[{"role": "user", "content": "find out why token refresh returns 401"}],
    )
    results = agent.recall("token refresh", max_results=3)
    assert any("token refresh" in result["content"] for result in results)
    # A session that has stored nothing yet finds it too.
    assert any("token refresh" in result["content"] for result in agent.recall("token refresh", session_id=f"{session_id}-new"))


@pytest.fixture
def worker_env(oracle_dsn, tmp_path) -> dict[str, str]:
    return {
        **os.environ,
        "PYTHONPATH": str(ROOT / "python" / "src"),
        "ORACLE_VECTOR_AGENT_DSN": oracle_dsn,
        "ORACLE_VECTOR_AGENT_HOME": str(tmp_path),
        "ORACLE_VECTOR_AGENT_PYTHON": sys.executable,
    }


def test_worker_protocol(worker_env, session_id):
    text = log_output() + "\n" + "2026-12-21 ERROR separator \u2028 kept"
    requests = [
        {"id": 1, "op": "shape", "session_id": session_id, "input": {"tool": "bash", "command": "cat a.log", "text": text}},
        {"id": 2, "op": "nope"},
        {"id": 3, "op": "stats", "session_id": session_id},
        {"id": 4, "op": "ping", "deadline": 1.0},
        {"id": 5, "op": "record_recall", "session_id": session_id, "ref": "local://1.log", "chars": 40},
        {"id": 6, "op": "savings", "session_id": session_id},
    ]
    result = subprocess.run(
        [sys.executable, "-m", "oracle_vector_agent", "worker"],
        input="".join(json.dumps(request) + "\n" for request in requests),
        env=worker_env, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0 and result.stdout.isascii()
    ready, shaped, unknown, stats, expired, _recall, later = map(json.loads, result.stdout.splitlines())
    assert ready["event"] == "ready"
    assert "\u2028" in shaped["result"]["text"] and shaped["result"]["steps"] == ["window"]
    assert unknown["ok"] is False and "nope" in unknown["error"]
    session = stats["result"]
    assert session["events"] == 1
    assert later["result"]["session"]["saved_tokens"] == session["saved_tokens"] - 10
    assert later["result"]["total"]["events"] >= 1
    assert "deadline" in expired["error"]


def test_worker_describes_operations_only_for_after_hours(worker_env, session_id):
    call = {"id": 7, "op": "shape", "session_id": session_id, "input": {"tool": "bash", "command": "cat a.log", "text": log_output()}}
    frames = {}
    for state in ("0", "1"):
        out = subprocess.run(
            [sys.executable, "-m", "oracle_vector_agent", "worker"], input=json.dumps(call) + "\n",
            env={**worker_env, "ORACLE_VECTOR_AGENT_AFTER_HOURS": state}, capture_output=True, text=True, timeout=60,
        ).stdout
        frames[state] = [json.loads(line) for line in out.splitlines()]
    assert [frame.get("event") for frame in frames["0"]] == ["ready", None]
    ready, *operations, answer = frames["1"]
    assert ready["after_hours"] is True and answer["ok"] is True
    assert {"rerank", "store"} <= {operation["action"] for operation in operations}
    started = {operation["id"] for operation in operations if operation["phase"] == "running"}
    assert started == {operation["id"] for operation in operations if operation["phase"] == "success"}
    for operation in operations:
        assert operation.keys() == {"event", "request", "id", "action", "phase"} and operation["request"] == 7


def test_excluded_directories_are_neither_shaped_nor_stored(worker_env, session_id, tmp_path):
    private = tmp_path / "data"
    for name in ("data/run", "database"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "link").symlink_to(private)

    def shape(number, cwd):
        call = {"tool": "bash", "command": "cat a.log", "text": log_output(), "cwd": str(cwd)}
        return {"id": number, "op": "shape", "session_id": session_id, "input": call}

    places = [private, private / "run", tmp_path / "link", tmp_path / "database"]
    check = {"tool": "bash", "command": "pytest", "text": "1 failed", "cwd": str(private)}
    requests = [
        *(shape(number, place) for number, place in enumerate(places)),
        {"id": 8, "op": "observe", "session_id": session_id, "input": check},
        {"id": 9, "op": "stats", "session_id": session_id},
    ]
    out = subprocess.run(
        [sys.executable, "-m", "oracle_vector_agent", "worker"],
        input="".join(json.dumps(request) + "\n" for request in requests),
        env={**worker_env, "ORACLE_VECTOR_AGENT_EXCLUDE": str(private)}, capture_output=True, text=True, timeout=60,
    ).stdout
    _ready, *shaped, observed, stats = (json.loads(line) for line in out.splitlines())
    assert [answer["result"]["steps"] for answer in shaped] == [[], [], [], ["window"]]
    assert shaped[0]["result"]["text"] == log_output() and observed["result"] == {"note": ""}
    assert stats["result"]["events"] == stats["result"]["artifacts"] == 1


def test_tokens_follow_the_model_and_a_recall_counts_like_its_cut(agent, session_id):
    call = {"tool": "bash", "command": "cat app.log", "text": log_output()}
    plain = agent.shape(call)
    claude = agent.shape(call, model="anthropic/claude-opus-5")
    assert plain.in_tokens == -(-len(call["text"]) // 4)
    assert claude.in_tokens == pytest.approx(len(call["text"]) / 2.2, abs=1)
    assert claude.text.split("\nFull output")[0] == plain.text.split("\nFull output")[0]
    for cut, size in ((plain, 4), (claude, 2.2)):
        before = agent.stats()["recalled_tokens"]
        chars = len(agent.read_artifact(cut.artifact_ref, limit=9, for_model=True)["text"])
        assert agent.stats()["recalled_tokens"] - before == pytest.approx(chars / size, abs=1)


def test_worker_reconnects_after_a_lost_connection(oracle_config, oracle_conn, session_id):
    import argparse

    from oracle_vector_agent.worker import Service

    args = argparse.Namespace(
        dsn=oracle_config.conn_string(), session=session_id, reranker_model=None, alpha=1.0,
        temperature=3.3, max_rerank_items=60, vector=False, memory=False,
    )
    service = Service(args)
    try:
        service._agent.conn.close()
        answer = json.loads(service.respond(json.dumps({"id": 1, "op": "stats"})))
        assert answer["ok"] is True
    finally:
        service.close()


def test_hooks_share_one_daemon_that_exits_when_idle(worker_env, tmp_path, session_id):
    path = Path("/tmp") / f"ova-test-{uuid.uuid4().hex[:8]}.sock"
    command = [sys.executable, "-m", "oracle_vector_agent", "daemon", "--socket", str(path), "--idle", "3"]
    daemons = [subprocess.Popen(command, env=worker_env) for _ in range(3)]
    try:
        deadline = time.monotonic() + 30
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert path.stat().st_mode & 0o077 == 0
        with socket.socket(socket.AF_UNIX) as connection:
            connection.connect(str(path))
            connection.sendall(b'{"id": 1, "op": "ping"}\n')
            assert json.loads(connection.makefile("rb").readline())["result"] == {"pong": True}
        assert [daemon.wait(timeout=30) for daemon in daemons] == [0, 0, 0]
        assert not path.exists()
    finally:
        for daemon in daemons:
            daemon.kill()
        path.with_suffix(".lock").unlink(missing_ok=True)


def test_hook_end_to_end(worker_env, session_id):
    event = {
        "hook_event_name": "PostToolUse",
        "session_id": session_id,
        "tool_name": "Bash",
        "tool_input": {"command": "cat app.log"},
        "tool_response": log_output(),
    }
    bridge = [sys.executable, str(ROOT / "plugin" / "bridge")]
    hook = subprocess.run([*bridge, "hook", "codex"], input=json.dumps(event), env=worker_env, capture_output=True, text=True)
    reason = json.loads(hook.stdout)["reason"]
    assert "401 unauthorized" in reason and "read_artifact" in reason
    ref = reason.rsplit('"', 2)[1].replace("START-END", "74-74")
    found = subprocess.run([*bridge, "expand-json"], input=json.dumps({"ref": ref}), env=worker_env, capture_output=True, text=True)
    assert "401 unauthorized for user ada" in json.loads(found.stdout)["content"][0]["text"]
    report = subprocess.run(
        [sys.executable, "-m", "oracle_vector_agent", "stats", "--json", "--session", session_id],
        env=worker_env, capture_output=True, text=True,
    )
    stats = json.loads(report.stdout)
    assert (stats["events"], stats["recalls"]) == (1, 1) and stats["recalled_tokens"] > 0
    subprocess.run(["pkill", "-f", worker_env["ORACLE_VECTOR_AGENT_HOME"]], check=False)


def test_lines_opened_again_become_training_examples(oracle_conn, monkeypatch):
    text = "\n".join(f"def step_{i}(value):  # part {i} of the plan\n    return value + {i}" for i in range(400))
    lines = text.split("\n")
    shown = {"tool": "read", "path": "plan.py", "text": "\n".join(lines[700:712])}
    for learn, expected in (("1", 1), ("0", 0)):
        monkeypatch.setenv("ORACLE_VECTOR_AGENT_LEARN", learn)
        session = f"test-{uuid.uuid4().hex[:10]}"
        agent = VectorAgent(conn=oracle_conn, session_id=session, enable_vector=False, enable_memory=False)
        cut = agent.shape({"tool": "read", "path": "plan.py", "text": text}, intent="where is step_1 defined?")
        assert not any(first <= 701 <= last for first, last in cut.kept)
        before = agent.stats()
        agent.record_reopened(shown)
        assert agent.stats() == before, "it is not a call of its own"
        ref = cut.artifact_ref.split(":1-")[0]
        found = [miss for miss in agent.store.read_backs() if f"{ref}:701-712" in miss["refs"]]
        assert len(found) == expected
        assert not found or found[0]["query"].startswith("where is step_1 defined?")
