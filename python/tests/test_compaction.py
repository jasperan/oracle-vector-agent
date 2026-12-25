"""Compaction and conversation tests that need no database."""
from __future__ import annotations

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from oracle_vector_agent.compaction import apply_plan, plan_compaction
from oracle_vector_agent.conversation import call_context, read_conversation


def long_session(steps: int = 60) -> list[dict]:
    messages: list[dict] = [{"role": "user", "content": "make the tests pass"}]
    for i in range(steps):
        failed = i == 20
        messages += [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": f"c{i}", "function": {"name": "bash", "arguments": f'{{"command": "make t{i}"}}'}}],
            },
            {
                "role": "tool",
                "tool_call_id": f"c{i}",
                "content": "ERROR assertion failed in billing" if failed else "data " * 400,
            },
        ]
    return messages


def test_single_turn_session_compacts_to_target():
    messages = long_session()
    plan = plan_compaction(messages, target_tokens=5000)
    assert plan.tokens_before > 20_000
    assert plan.tokens_after <= 5000
    compacted = apply_plan(plan)
    assert messages[0] in compacted
    assert messages[-1] in compacted
    assert any("assertion failed in billing" in str(message["content"]) for message in compacted)


def test_target_is_in_tokens_of_the_model_that_reads_it():
    chars = lambda model: sum(len(str(m)) for m in apply_plan(plan_compaction(long_session(), target_tokens=5000, model=model)))  # noqa: E731
    assert chars("claude-opus-5") < 0.7 * chars(None)


def test_kept_tool_calls_keep_their_results():
    compacted = apply_plan(plan_compaction(long_session(), target_tokens=5000))
    called = {call["id"] for message in compacted for call in message.get("tool_calls", [])}
    answered = {message["tool_call_id"] for message in compacted if message["role"] == "tool"}
    assert called == answered


def test_under_target_is_unchanged():
    messages = long_session(2)
    assert apply_plan(plan_compaction(messages, target_tokens=100_000)) == messages


def test_langchain_messages_keep_their_type():
    messages = [SystemMessage("be brief"), HumanMessage("do it")]
    for i in range(30):
        messages += [
            AIMessage("", tool_calls=[{"id": f"c{i}", "name": "bash", "args": {"command": "ls"}}]),
            ToolMessage("data " * 300, tool_call_id=f"c{i}"),
        ]
    assert [turn.role for turn in read_conversation(messages)[:4]] == ["system", "user", "assistant", "tool"]
    compacted = apply_plan(plan_compaction(messages, target_tokens=2000))
    assert compacted[0] is messages[0]
    assert compacted[-1] is messages[-1]


def test_failing_scorer_falls_back_to_recency():
    class Broken:
        def score(self, items, ctx):
            raise TimeoutError

    plan = plan_compaction(long_session(), scorer=Broken(), target_tokens=5000)
    assert plan.fallback_cause == "TimeoutError"
    assert plan.tokens_after <= 5000


def test_call_context_reads_the_latest_request():
    context = call_context(
        [
            {"role": "user", "content": "build the importer"},
            {"type": "message", "message": {"role": "assistant", "content": [{"type": "text", "text": "running it"}]}},
            {"role": "user", "content": [{"type": "text", "text": "why does it time out?"}]},
        ],
        "python import.py",
    )
    assert context.task == "build the importer"
    assert context.intent == "why does it time out?"
    # That was about the request before this one.
    assert context.said == ""
