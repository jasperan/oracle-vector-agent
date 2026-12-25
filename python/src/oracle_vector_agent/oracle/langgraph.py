"""LangGraph integration with checkpoints and plans stored in Oracle."""
from __future__ import annotations

import contextlib
import uuid
from collections.abc import Callable
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph_oracledb.checkpoint.oracle import OracleSaver
from langgraph_oracledb.store.oracle import OracleStore

from ..compaction import DEFAULT_TARGET_TOKENS
from ..plugin import VectorAgent
from .config import OracleConfig


class VectorAgentState(TypedDict, total=False):
    messages: list[Any]
    shape_input: dict[str, Any] | None
    shape_result: dict[str, Any] | None
    compact_request: dict[str, Any] | None
    compaction: dict[str, Any] | None


def make_pre_model_hook(
    agent: VectorAgent,
    *,
    session_id: str | None = None,
    target_tokens: int = DEFAULT_TARGET_TOKENS,
    model: str | None = None,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Return a LangGraph ``pre_model_hook`` that compacts long context.

    The graph state keeps the full history; only the model input shrinks.
    ``model`` is the model's name, for its token size.
    """

    def hook(state: dict[str, Any]) -> dict[str, Any]:
        compacted, plan = agent.compact(
            state.get("messages", []), target_tokens=target_tokens, session_id=session_id, model=model
        )
        if not (plan.compact or plan.drop):
            return {"llm_input_messages": state.get("messages", [])}
        return {"llm_input_messages": compacted}

    return hook


class VectorAgentGraph:
    """Shape tool results and compact context in a checkpointed graph."""

    def __init__(self, agent: VectorAgent, config: OracleConfig, *, session_id: str | None = None):
        self.agent = agent
        self.config = config
        self.session_id = session_id or agent.session_id
        self._stack = contextlib.ExitStack()
        self.saver: OracleSaver | None = None
        self.store: OracleStore | None = None
        self.graph: Any = None

    def __enter__(self) -> VectorAgentGraph:
        with contextlib.ExitStack() as stack:
            self.saver = stack.enter_context(OracleSaver.from_conn_string(self.config.conn_string()))
            self.saver.setup()
            self.store = stack.enter_context(OracleStore.from_conn_string(self.config.conn_string()))
            self.store.setup()
            self._stack = stack.pop_all()
        graph = StateGraph(VectorAgentState)
        graph.add_node("shape_tool", self._shape_tool)
        graph.add_node("compact_context", self._compact_context)
        graph.add_edge(START, "shape_tool")
        graph.add_edge("shape_tool", "compact_context")
        graph.add_edge("compact_context", END)
        self.graph = graph.compile(checkpointer=self.saver)
        return self

    def __exit__(self, *exc: object) -> None:
        self._stack.close()

    def _shape_tool(self, state: VectorAgentState) -> dict[str, Any]:
        request = state.get("shape_input")
        if not request:
            return {}
        messages = list(state.get("messages") or [])
        outcome = self.agent.shape(request, messages=messages, session_id=self.session_id)
        messages.append(
            {"role": "tool", "content": outcome.text, "tool_call_id": request.get("tool_call_id") or ""}
        )
        return {
            "messages": messages,
            "shape_input": None,
            "shape_result": {
                "text": outcome.text,
                "steps": outcome.steps,
                "in_tokens": outcome.in_tokens,
                "out_tokens": outcome.out_tokens,
            },
        }

    def _compact_context(self, state: VectorAgentState) -> dict[str, Any]:
        request = state.get("compact_request")
        if not request:
            return {}
        compacted, plan = self.agent.compact(
            list(state.get("messages") or []),
            query=request.get("query"),
            target_tokens=int(request.get("target_tokens", DEFAULT_TARGET_TOKENS)),
            session_id=self.session_id,
        )
        summary = plan.summary()
        self.store.put(("vector-agent", self.session_id), f"compaction-{uuid.uuid4().hex[:12]}", summary)
        return {"messages": compacted, "compaction": summary, "compact_request": None}

    def _thread(self) -> dict[str, Any]:
        return {"configurable": {"thread_id": self.session_id}}

    def invoke(self, state: VectorAgentState) -> dict[str, Any]:
        return self.graph.invoke(state, config=self._thread())

    def checkpoint(self) -> Any:
        return self.saver.get_tuple(self._thread())

    def compaction_plans(self) -> list[Any]:
        return self.store.search(("vector-agent", self.session_id))
