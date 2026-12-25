"""Line ranker: in-database ONNX probability blended with structural signals.

The blend is computed in log-odds space, which keeps a confident signal from
either source from being diluted by averaging near 0 or 1. When the ranker is
unavailable, scoring falls back to the structural signals alone.
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field
from typing import Any

from .shaping.signals import structural_prior
from .shaping.types import CallContext

logger = logging.getLogger(__name__)

DEFAULT_ALPHA = 1.0
DEFAULT_TEMPERATURE = 3.3
_EPS = 1e-4


@dataclass
class RankerUsage:
    calls: int = 0
    ms: int = 0
    failures: dict[str, int] = field(default_factory=dict)


def _logit(probability: float) -> float:
    p = max(_EPS, min(1.0 - _EPS, probability))
    return math.log(p / (1.0 - p))


def _sigmoid(value: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, value))))


class BlendedScorer:
    """Score lines against the task; ``max_items`` caps in-database work."""

    def __init__(
        self,
        reranker: Any,
        *,
        alpha: float = DEFAULT_ALPHA,
        temperature: float = DEFAULT_TEMPERATURE,
        max_items: int = 0,
    ):
        self.reranker = reranker
        self.alpha = max(0.0, min(1.0, alpha))
        self.max_items = max_items
        self.usage = RankerUsage()
        self.reranker.temperature = temperature

    def score(self, items: list[str], ctx: CallContext, views: list[str] | None = None) -> list[float]:
        """Score items; the model reads ``views`` of them when given."""
        if not items:
            return []
        shown = views or items
        query = ctx.question.strip()
        prior = structural_prior(items, query)
        ranked = [i for i in range(len(items)) if items[i].strip()]
        if not query or not ranked:
            return prior
        if self.max_items and len(ranked) > self.max_items:
            ranked = sorted(ranked, key=lambda i: (-prior[i], i))[: self.max_items]
        started = time.perf_counter()
        self.usage.calls += 1
        try:
            probabilities = self.reranker.probabilities(query, [shown[i] for i in ranked])
        except Exception as exc:
            cause = type(exc).__name__
            self.usage.failures[cause] = self.usage.failures.get(cause, 0) + 1
            logger.warning("ranker unavailable, using structural signals: %s", exc)
            return prior
        finally:
            self.usage.ms += round((time.perf_counter() - started) * 1000)
        # Lines outside the shortlist rank below every line the model scored.
        floor = min(probabilities)
        out = [min(value, floor) for value in prior]
        for index, probability in zip(ranked, probabilities):
            out[index] = _sigmoid(self.alpha * _logit(probability) + (1.0 - self.alpha) * _logit(prior[index]))
        return out
