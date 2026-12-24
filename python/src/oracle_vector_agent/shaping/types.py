"""Data contracts shared by the shaping engine."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ShapeInput:
    """One tool result offered to the shaping engine.

    ``first_line`` is the source line number of the first text line, and
    ``ranged`` marks a read the model already narrowed itself. ``shown_chars``
    is what the harness would have shown the model when it cuts output itself;
    savings are counted from there instead of from ``text``.
    """

    tool: str
    text: str
    command: str | None = None
    path: str | None = None
    tool_call_id: str | None = None
    first_line: int = 1
    ranged: bool = False
    shown_chars: int | None = None

    @classmethod
    def parse(cls, value: ShapeInput | Mapping[str, Any]) -> ShapeInput:
        if isinstance(value, ShapeInput):
            return value
        return cls(
            tool=str(value.get("tool") or ""),
            text=str(value.get("text") or ""),
            command=value.get("command"),
            path=value.get("path"),
            tool_call_id=value.get("tool_call_id"),
            first_line=int(value.get("first_line") or 1),
            ranged=bool(value.get("ranged")),
            shown_chars=value.get("shown_chars"),
        )


@dataclass
class CallContext:
    """What the agent is working on, used as the ranking query."""

    task: str = ""
    said: str = ""
    intent: str = ""
    source: str = ""

    @property
    def query(self) -> str:
        return " ".join(part for part in (self.intent, self.task, self.source) if part).strip()


@dataclass
class ShapeOutcome:
    text: str
    steps: list[str] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)
    in_tokens: int = 0
    out_tokens: int = 0
    artifact_ref: str | None = None

    @property
    def shaped(self) -> bool:
        return bool(self.steps)


class Scorer(Protocol):
    def score(self, items: list[str], ctx: CallContext) -> list[float] | None: ...


class Sink(Protocol):
    """Stores the original text; returns its reference. Raises on failure."""

    def save(self, text: str, label: str) -> str: ...
