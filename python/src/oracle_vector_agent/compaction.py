"""Context compaction with an evidence ledger.

A conversation is split into steps: a user message, an assistant message, or an
assistant message together with the results of its tool calls. Whole steps are
kept verbatim, folded into one ledger line, or dropped, so roles are preserved
and a tool call never loses its result.

* system messages and the latest user message are always kept;
* the newest steps are kept while they fit in a share of the budget;
* the rest compete on relevance per token, with extra weight for failures,
  edits, and user messages.
"""
from __future__ import annotations

import logging
import math
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .conversation import Turn, call_context, describe_arguments, read_conversation
from .shaping.types import Scorer
from .tokens import count_tokens

logger = logging.getLogger(__name__)

DEFAULT_TARGET_TOKENS = 64_000
LEDGER_CHARS = 220
RECENT_STEPS = 8
RECENT_SHARE = 0.6
MIN_RECENT_STEPS = 1
LEDGER_THRESHOLD = 0.16
SEMANTIC_WEIGHT = 0.58
RECENCY_WEIGHT = 0.27
IMPORTANCE_WEIGHT = 0.15
LEDGER_HEADER = "[Earlier conversation, compacted]"

_FAILURE_RE = re.compile(r"\b(?:FAILED|ERROR|FATAL|Traceback|\w+(?:Error|Exception))\b|panicked at")
_EDIT_TOOLS = {"edit", "write", "multiedit", "apply_patch", "patch", "create", "replace", "write_file", "write_to_file"}


@dataclass
class Step:
    role: str
    turns: list[Turn]
    tokens: int
    is_error: bool = False
    is_edit: bool = False

    @property
    def text(self) -> str:
        return "\n".join(turn.text for turn in self.turns if turn.text)


@dataclass
class CompactionPlan:
    steps: list[Step]
    keep: list[int]
    compact: list[int]
    drop: list[int]
    tokens_before: int
    tokens_after: int
    target_tokens: int
    used_ranker: bool = False
    ranker_ms: int = 0
    fallback_cause: str | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "kept": len(self.keep),
            "compacted": len(self.compact),
            "dropped": len(self.drop),
            "tokens_before": self.tokens_before,
            "tokens_after": self.tokens_after,
            "target_tokens": self.target_tokens,
            "used_ranker": self.used_ranker,
            "ranker_ms": self.ranker_ms,
            "fallback_cause": self.fallback_cause,
        }


def _turn_tokens(turn: Turn, model: str | None) -> int:
    return count_tokens(turn.text, model) + sum(count_tokens(f"{c.name}{c.arguments}", model) for c in turn.calls)


def split_steps(messages: Sequence[Any], model: str | None = None) -> list[Step]:
    """Group messages so that each tool call travels with its results."""
    steps: list[Step] = []
    owner: dict[str, Step] = {}
    for turn in read_conversation(messages):
        step = next((owner[i] for i in turn.result_ids if i in owner), None) if turn.role == "tool" else None
        if step is None:
            step = Step(role=turn.role, turns=[], tokens=0)
            steps.append(step)
        step.turns.append(turn)
        step.tokens += _turn_tokens(turn, model)
        for call in turn.calls:
            owner[call.id] = step
            step.is_edit = step.is_edit or call.name.lower() in _EDIT_TOOLS
        if turn.role == "tool":
            step.is_error = step.is_error or turn.is_error or bool(_FAILURE_RE.search(turn.text))
    return steps


def ledger_line(step: Step, position: int, limit: int = LEDGER_CHARS) -> str:
    """Fold a step into one line that keeps what ran and how it ended."""
    actions = [
        f"{call.name} {describe_arguments(call.arguments)}".strip()[:90]
        for turn in step.turns
        for call in turn.calls
    ]
    label = "; ".join(actions[:3]) or step.role
    if len(actions) > 3:
        label += f"; +{len(actions) - 3} calls"
    tag = f"[{position + 1} {label}{' ERROR' if step.is_error else ''}]"
    results = [turn.text for turn in step.turns if turn.role == "tool"] or [step.text]
    lines = [" ".join(line.split()) for text in results for line in text.split("\n") if line.strip()]
    failure = next((line for line in lines if _FAILURE_RE.search(line)), None)
    picked = list(dict.fromkeys(line for line in (lines[:1] + [failure] + lines[-1:]) if line))
    room = max(24, limit - len(tag) - 1)
    share = max(24, (room - 3 * len(picked)) // max(1, len(picked)))
    body = " | ".join(line if len(line) <= share else line[: share - 1] + "…" for line in picked)
    return f"{tag} {body}".strip()


def _importance(step: Step) -> float:
    if step.is_error:
        return 1.0
    if step.is_edit:
        return 0.72
    return 0.6 if step.role == "user" else 0.35


def plan_compaction(
    messages: Sequence[Any],
    *,
    scorer: Scorer | None = None,
    query: str | None = None,
    target_tokens: int = DEFAULT_TARGET_TOKENS,
    protected_steps: int = RECENT_STEPS,
    model: str | None = None,
) -> CompactionPlan:
    """Decide which steps to keep, fold, or drop to fit ``target_tokens``."""
    steps = split_steps(messages, model)
    before = sum(step.tokens for step in steps)
    plan = CompactionPlan(steps, list(range(len(steps))), [], [], before, before, target_tokens)
    if before <= target_tokens:
        return plan

    latest_user = max((i for i, step in enumerate(steps) if step.role == "user"), default=-1)
    kept = {i for i, step in enumerate(steps) if step.role == "system" or i == latest_user}
    used = sum(steps[i].tokens for i in kept)
    recent = 0
    for index in range(len(steps) - 1, -1, -1):
        if recent >= max(MIN_RECENT_STEPS, protected_steps):
            break
        if index in kept:
            continue
        if recent >= MIN_RECENT_STEPS and used + steps[index].tokens > target_tokens * RECENT_SHARE:
            break
        kept.add(index)
        used += steps[index].tokens
        recent += 1

    open_ = [i for i in range(len(steps)) if i not in kept]
    lines = {i: ledger_line(steps[i], i) for i in open_}
    semantic: dict[int, float] = {}
    if scorer is not None and open_:
        started = time.perf_counter()
        try:
            scores = scorer.score([lines[i] for i in open_], call_context(messages, "compaction", query))
        except Exception as exc:
            scores = None
            plan.fallback_cause = type(exc).__name__
            logger.warning("compaction ranker failed, using recency: %s", exc)
        plan.ranker_ms = round((time.perf_counter() - started) * 1000)
        if scores is not None:
            semantic = dict(zip(open_, scores))
            plan.used_ranker = True

    def value(index: int) -> float:
        recency = index / max(1, len(steps) - 1)
        importance = _importance(steps[index])
        if not semantic:
            return 0.5 * recency + 0.5 * importance
        return SEMANTIC_WEIGHT * semantic[index] + RECENCY_WEIGHT * recency + IMPORTANCE_WEIGHT * importance

    remaining = target_tokens - used - count_tokens(LEDGER_HEADER, model)
    compact: list[int] = []
    order = sorted(open_, key=lambda i: (-value(i) / math.log2(steps[i].tokens + 4), i))
    for index in order:
        cost = count_tokens(lines[index], model) + 1
        if steps[index].tokens <= remaining and steps[index].tokens <= 2 * cost:
            kept.add(index)
            remaining -= steps[index].tokens
        elif value(index) >= LEDGER_THRESHOLD and cost <= remaining:
            compact.append(index)
            remaining -= cost
    # Spend what is left on restoring the most valuable folded steps in full.
    for index in sorted(compact, key=lambda i: (-value(i), i)):
        extra = steps[index].tokens - count_tokens(lines[index], model) - 1
        if extra <= remaining:
            compact.remove(index)
            kept.add(index)
            remaining -= extra
    plan.keep = sorted(kept)
    plan.compact = sorted(compact)
    plan.drop = [i for i in open_ if i not in kept and i not in compact]
    plan.tokens_after = sum(steps[i].tokens for i in kept)
    if compact or plan.drop:
        plan.tokens_after += count_tokens(_ledger(plan), model)
    return plan


def _ledger(plan: CompactionPlan) -> str:
    lines = [LEDGER_HEADER, *(ledger_line(plan.steps[i], i) for i in plan.compact)]
    if plan.drop:
        lines.append(f"({len(plan.drop)} less relevant steps omitted)")
    return "\n".join(lines)


def apply_plan(plan: CompactionPlan) -> list[Any]:
    """Return the compacted conversation: original messages plus one ledger."""
    if not plan.compact and not plan.drop:
        return [turn.original for step in plan.steps for turn in step.turns]
    system = [i for i in plan.keep if plan.steps[i].role == "system"]
    rest = [i for i in plan.keep if plan.steps[i].role != "system"]
    out: list[Any] = [turn.original for i in system for turn in plan.steps[i].turns]
    out.append({"role": "user", "content": _ledger(plan)})
    out.extend(turn.original for i in rest for turn in plan.steps[i].turns)
    return out
