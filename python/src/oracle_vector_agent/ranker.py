"""Learn from cuts that went wrong, and compare rankers before switching.

An example is a question, a tool output, and the ranges of lines that answer it
(``gold``). They come from ``training/train_ranker.py`` or from your own
sessions: a range the agent opened later is a range that should not have been cut.
"""
from __future__ import annotations

import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from .misses import MAX_READ_BACK_LINES
from .scorer import BlendedScorer
from .shaping.shape import shape_tool_result
from .shaping.types import CallContext, ShapeInput
from .text import parse_artifact_ref

# A candidate may show this much more than the current model and still win.
SIZE_TOLERANCE = 1.05


def gold_lines(example: dict[str, Any]) -> set[int]:
    return {line for first, last in example["gold"] for line in range(first, last + 1)}


def read_back_examples(cuts: Iterable[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """Turn read-backs into examples; every fifth is held out from training."""
    for cut in cuts:
        gold = set()
        for ref in cut["refs"]:
            _, first, last = parse_artifact_ref(ref)
            if first and last and last - first < MAX_READ_BACK_LINES:
                gold.add((first, last))
        if gold:
            yield {
                "query": cut["query"],
                "tool": cut["tool"],
                "source": cut["source"] or "",
                "text": cut["text"],
                "gold": sorted(gold),
                "kept": cut["kept"],
                "held_out": cut["artifact_id"] % 5 == 0,
            }


@dataclass
class Result:
    """How the whole engine does with one ranker."""

    examples: int
    # Share of the gold lines that stay, and of examples that keep any of them.
    recall: float
    hits: float
    # Size after shaping, as a share of the original.
    size: float
    milliseconds: float


class _NoSink:
    def save(self, text: str, label: str) -> str:
        return "local://000000.log"


def evaluate(reranker: Any, examples: Iterable[dict[str, Any]], *, max_items: int = 0) -> Result | None:
    """Shape every example and count what survives; ``None`` when nothing was cut."""
    scorer = BlendedScorer(reranker, max_items=max_items)
    recalls, sizes, times = [], [], []
    for example in examples:
        gold = gold_lines(example)
        if not gold:
            continue
        reads = example["tool"] == "read"
        input_ = ShapeInput(
            tool=example["tool"],
            text=example["text"],
            command=None if reads else example["source"],
            path=example["source"] if reads else None,
        )
        started = time.perf_counter()
        outcome = shape_tool_result(input_, CallContext(intent=example["query"]), scorer, _NoSink())
        if not outcome.kept:
            continue
        if scorer.usage.failures:
            raise RuntimeError(f"the ranker failed: {', '.join(scorer.usage.failures)}")
        times.append(time.perf_counter() - started)
        kept = {line for first, last in outcome.kept for line in range(first, last + 1)}
        recalls.append(len(gold & kept) / len(gold))
        sizes.append(outcome.out_tokens / outcome.in_tokens)
    if not recalls:
        return None
    count = len(recalls)
    return Result(
        examples=count,
        recall=sum(recalls) / count,
        hits=sum(value > 0 for value in recalls) / count,
        size=sum(sizes) / count,
        milliseconds=1000 * sorted(times)[count // 2],
    )


def improves(own: tuple[Result, Result], public: tuple[Result, Result]) -> bool:
    """Judge a model trained on misses, each pair as (candidate, current).

    The current model missed those lines by definition, so nearly any other one
    looks better on them. The public examples show whether it got better or
    only different.
    """
    return (
        own[0].recall > own[1].recall
        and public[0].recall >= public[1].recall
        and public[0].size <= public[1].size * SIZE_TOLERANCE
    )


def is_better(candidate: Result, current: Result) -> bool:
    return candidate.recall > current.recall and candidate.size <= current.size * SIZE_TOLERANCE


def table(results: dict[str, Result]) -> str:
    rows = [f"  {'Model':<30}{'Examples':>9}{'Lines kept':>12}{'Found any':>11}{'Size':>7}{'Median':>10}"]
    rows += [
        f"  {name:<30}{result.examples:>9}{result.recall:>12.1%}{result.hits:>11.1%}"
        f"{result.size:>7.1%}{result.milliseconds:>7.0f} ms"
        for name, result in results.items()
    ]
    return "\n".join(rows)
