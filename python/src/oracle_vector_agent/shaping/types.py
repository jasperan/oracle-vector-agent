"""Data contracts shared by the shaping engine."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ShapeInput:
    """One tool result offered to the shaping engine.

    ``first_line`` is the source line number of the first text line, and
    ``ranged`` marks a read the model already narrowed itself. ``shown_chars``
    is what the harness would have shown the model when it cuts output itself;
    savings are counted from there instead of from ``text``. ``purpose`` is what
    the agent said this one call is for, and ``cwd`` is where it works.
    """

    tool: str
    text: str
    command: str | None = None
    path: str | None = None
    tool_call_id: str | None = None
    first_line: int = 1
    ranged: bool = False
    shown_chars: int | None = None
    purpose: str | None = None
    cwd: str | None = None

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
            purpose=value.get("purpose"),
            cwd=value.get("cwd"),
        )


@dataclass
class CallContext:
    """What the agent is working on.

    ``said`` is the agent's latest message since the last request, and
    ``purpose`` its description of the call.
    """

    task: str = ""
    said: str = ""
    intent: str = ""
    source: str = ""
    purpose: str = ""

    @property
    def goal(self) -> str:
        """What the agent is after right now, which its last sentences tell."""
        return " ".join(part for part in (self.purpose[:120], _closing(self.said, 160)) if part)

    @property
    def question(self) -> str:
        """The ranking query. The model reads about 64 tokens of it, so the
        current goal comes before the request behind it."""
        return " ".join(part for part in (self.goal, self.intent or self.task) if part) or self.source

    @property
    def query(self) -> str:
        return " ".join(part for part in (self.goal, self.intent, self.task, self.source) if part).strip()


def _closing(text: str, limit: int) -> str:
    """The last whole sentences of ``text`` that fit, or the end of the last one."""
    kept = ""
    for sentence in reversed(re.split(r"(?<=[.!?:])\s+|\n+", text.strip())):
        joined = f"{sentence} {kept}".strip()
        if len(joined) > limit:
            break
        kept = joined
    return kept or text.strip()[-limit:]


@dataclass
class ShapeOutcome:
    text: str
    steps: list[str] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)
    in_tokens: int = 0
    out_tokens: int = 0
    artifact_ref: str | None = None
    # What was stored, where it is not the text that came in: minified JSON is
    # stored indented. Line numbers in ``text`` are about this.
    original: str | None = None
    # First and last line of every shown run, numbered as in the artifact.
    kept: list[tuple[int, int]] = field(default_factory=list)

    @property
    def shaped(self) -> bool:
        return bool(self.steps)


class Scorer(Protocol):
    def score(
        self, items: list[str], ctx: CallContext, views: list[str] | None = None
    ) -> list[float] | None:
        """Score items; the model reads ``views`` of them when given."""
        ...


class Sink(Protocol):
    """Stores the original text; returns its reference. Raises on failure."""

    def save(self, text: str, label: str) -> str: ...
