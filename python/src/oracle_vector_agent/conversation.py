"""Read conversation messages from the shapes agents and frameworks use.

Accepted inputs: ``{role, content}`` dicts (OpenAI and Anthropic content
blocks), harness entries ``{type: "message", message: {...}}``, and LangChain
message objects. Everything downstream works on :class:`Turn`.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .shaping.types import CallContext

_ROLES = {
    "human": "user",
    "user": "user",
    "ai": "assistant",
    "assistant": "assistant",
    "tool": "tool",
    "toolResult": "tool",
    "function": "tool",
    "system": "system",
    "developer": "system",
}
_TEXT_BLOCKS = {"text", "input_text", "output_text"}
_CALL_BLOCKS = {"toolCall", "tool-call", "tool_use"}
_CALL_ARGUMENT_KEYS = ("command", "cmd", "path", "file_path", "pattern", "query", "url")


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: Any


@dataclass
class Turn:
    """One message, with the original object kept for lossless replay."""

    role: str
    text: str
    original: Any
    calls: list[ToolCall] = field(default_factory=list)
    result_ids: list[str] = field(default_factory=list)
    is_error: bool = False


def _get(value: Any, *names: str) -> Any:
    for name in names:
        found = value.get(name) if isinstance(value, Mapping) else getattr(value, name, None)
        if found is not None:
            return found
    return None


def _arguments(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value if value is not None else {}


def _read_turn(entry: Any) -> Turn | None:
    message = entry
    if isinstance(entry, Mapping) and "message" in entry and entry.get("type") == "message":
        message = entry["message"]
    role = _ROLES.get(str(_get(message, "role") or _get(message, "type") or ""))
    if role is None:
        return None
    parts: list[str] = []
    calls: dict[str, ToolCall] = {}
    result_ids: list[str] = []
    is_error = bool(_get(message, "isError", "is_error")) or _get(message, "status") == "error"
    content = _get(message, "content")
    blocks = [content] if isinstance(content, str) else content if isinstance(content, list) else []
    for block in blocks:
        if isinstance(block, str):
            parts.append(block)
            continue
        if not isinstance(block, Mapping):
            continue
        kind = block.get("type")
        if kind in _TEXT_BLOCKS and isinstance(block.get("text"), str):
            parts.append(block["text"])
        elif kind in _CALL_BLOCKS:
            call = ToolCall(
                id=str(block.get("id") or f"call-{len(calls)}"),
                name=str(block.get("name") or "tool"),
                arguments=_arguments(block.get("arguments", block.get("input"))),
            )
            calls[call.id] = call
        elif kind == "tool_result":
            # Anthropic sends tool results inside a user message.
            role = "tool"
            result_ids.append(str(block.get("tool_use_id") or ""))
            is_error = is_error or bool(block.get("is_error"))
            inner = _read_turn({"role": "user", "content": block.get("content")})
            if inner is not None and inner.text:
                parts.append(inner.text)
    for raw in _get(message, "tool_calls") or []:
        function = _get(raw, "function") or raw
        call = ToolCall(
            id=str(_get(raw, "id") or f"call-{len(calls)}"),
            name=str(_get(function, "name") or "tool"),
            arguments=_arguments(_get(function, "args", "arguments")),
        )
        calls[call.id] = call
    if role == "tool" and not result_ids:
        result_ids.append(str(_get(message, "toolCallId", "tool_call_id") or ""))
    return Turn(
        role=role,
        text="\n".join(parts),
        original=message,
        calls=list(calls.values()),
        result_ids=result_ids,
        is_error=is_error,
    )


def read_conversation(messages: Sequence[Any]) -> list[Turn]:
    """Normalize messages, skipping entries that are not conversation turns."""
    return [turn for turn in map(_read_turn, messages) if turn is not None]


def describe_arguments(arguments: Any) -> str:
    """Name what a tool call acted on, in one short line."""
    if isinstance(arguments, str):
        return arguments[:200]
    if not isinstance(arguments, Mapping):
        return ""
    for key in _CALL_ARGUMENT_KEYS:
        value = arguments.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:200]
    return ""


def call_context(
    messages: Sequence[Any], source: str, intent: str | None = None, purpose: str | None = None
) -> CallContext:
    """Summarize the task and the latest state around one tool call."""
    task = latest_user = said = ""
    for turn in read_conversation(messages):
        text = turn.text.strip()
        if not text:
            continue
        if turn.role == "user":
            task = task or text
            latest_user = text
            # What the agent said before belongs to an earlier request.
            said = ""
        elif turn.role == "assistant":
            said = text
    return CallContext(
        task=task[:1200],
        said=said[-1600:],
        intent=(intent or latest_user or task).strip()[:1200],
        source=source,
        purpose=(purpose or "").strip(),
    )
