"""Benchmark for the ranker and the shaping policy.

Fixtures are small and self-contained. Every metric is computed from the shaped
text and live in-database scores, so the benchmark can be rerun on any schema
that has the models. ``--tune`` also searches the ranker's calibration.
"""
from __future__ import annotations

import json
import math
from typing import Any

from .compaction import apply_plan, plan_compaction
from .conversation import read_conversation
from .oracle import OracleOnnxReranker
from .oracle.reranker import DEFAULT_RERANKER_MODEL, sigmoid
from .scorer import DEFAULT_ALPHA, DEFAULT_TEMPERATURE, BlendedScorer
from .shaping.shape import shape_tool_result
from .shaping.types import CallContext, ShapeInput
from .text import artifact_ref


class MemorySink:
    """Stands in for Oracle artifacts, so a benchmark run stores nothing."""

    def save(self, text: str, label: str) -> str:
        return artifact_ref(1)


class CachingReranker:
    """Reuse raw in-database scores while tuning calibration values."""

    def __init__(self, base: OracleOnnxReranker):
        self.base = base
        self.temperature = base.temperature
        self.cache: dict[tuple[str, tuple[str, ...]], list[float]] = {}

    def probabilities(self, query: str, documents: list[str]) -> list[float]:
        key = (query, tuple(documents))
        if key not in self.cache:
            self.cache[key] = self.base.raw_scores(query, documents)
        return [sigmoid(value / self.temperature) for value in self.cache[key]]


def _fixture_cases() -> list[dict[str, Any]]:
    pytest_lines = ["============================= test session starts =============================="]
    pytest_lines += [f"tests/test_billing.py::test_pass_{i} PASSED" for i in range(95)]
    pytest_lines += [
        "=================================== FAILURES ===================================",
        "________________________ test_expired_card_charge ________________________",
        "    def test_expired_card_charge(client):",
        '>       assert client.charge_card(card="expired").status_code == 402',
        "E       AssertionError: expected 402 got 200",
        "tests/test_billing.py:88: AssertionError",
        "=========================== short test summary info ============================",
        "FAILED tests/test_billing.py::test_expired_card_charge - AssertionError: expected 402 got 200",
        "========================= 95 passed, 1 failed in 0.4s ==========================",
    ]
    log_lines = [f"2026-12-22 INFO worker {i} processed batch {i % 5}" for i in range(140)]
    log_lines[97] = "2026-12-22 ERROR charge service rejected expired card: 402 payment required"
    log_lines[98] = "2026-12-22 INFO retry scheduled after backoff"
    log_lines[103] = "2026-12-22 WARN card validator cache is stale"
    api_rows = [
        {"id": i, "service": "payment-api", "state": "failed" if i in (14, 77) else "ok", "latency_ms": 20 + i}
        for i in range(120)
    ]
    api_text = json.dumps({"services": api_rows}, indent=2)
    doc_lines = ["# Billing guide", ""]
    for title, body in [
        ("Installation", "Install the billing client and accept defaults."),
        ("Token rotation", "Rotate API tokens before they expire; keep the old key until the new key is active."),
        ("Webhooks", "Webhook retries use exponential backoff and a signed payload."),
    ]:
        doc_lines += [f"## {title}", ""] + [f"{body} ({i})" for i in range(36)] + [""]
    source_lines: list[str] = []
    for f in range(24):
        name = "charge_card" if f == 17 else f"helper_{f}"
        source_lines += [f"function {name}(card) {{", "  const validate_cvv = card.cvv.length === 3;"]
        for i in range(5):
            source_lines.append(f"  const step_{i} = charge({f}, {i});")
        source_lines += [f"  return {name};", "}"]
    return [
        {
            "name": "test-output",
            "input": ShapeInput(tool="bash", command="pytest tests/", text="\n".join(pytest_lines), tool_call_id="bench-test"),
            "context": CallContext(task="fix the expired card charge failure", intent="why does test_expired_card_charge fail", source="pytest tests/"),
            "needles": ["test_expired_card_charge", "expected 402 got 200", "95 passed, 1 failed"],
            "forbidden": ["test_pass_40 PASSED"],
        },
        {
            "name": "service-log",
            "input": ShapeInput(tool="bash", command="cat service.log", text="\n".join(log_lines), tool_call_id="bench-log"),
            "context": CallContext(task="why did the charge service fail", intent="find the expired card 402 failure", source="cat service.log"),
            "needles": ["charge service rejected expired card: 402"],
            "forbidden": [],
        },
        {
            "name": "api-json",
            "input": ShapeInput(tool="bash", command="cat services.json", text=api_text, tool_call_id="bench-json"),
            "context": CallContext(task="find failed payment services", intent="which payment-api rows failed?", source="cat services.json"),
            "needles": ["(120 rows) id|service|state|latency_ms", "payment-api|failed"],
            "forbidden": [],
        },
        {
            "name": "billing-docs",
            "input": ShapeInput(
                tool="read",
                path="billing.md",
                text="\n".join(doc_lines),
                tool_call_id="bench-docs",
            ),
            "context": CallContext(task="how do we rotate API tokens", intent="how should API tokens be rotated before expiry", source="read billing.md"),
            "needles": ["Rotate API tokens before they expire"],
            "forbidden": [],
        },
        {
            "name": "source-outline",
            "input": ShapeInput(
                tool="read",
                path="billing.ts",
                text="\n".join(source_lines),
                tool_call_id="bench-outline",
            ),
            "context": CallContext(task="inspect charge_card", intent="how does charge_card validate_cvv", source="read billing.ts"),
            "needles": ["function charge_card", "validate_cvv"],
            "forbidden": [],
        },
    ]


def _ranking_case() -> dict[str, Any]:
    items = [
        "FAILED tests/test_billing.py::test_expired_card_charge - AssertionError: expected 402 got 200",
        "expired cards must return 402 before the charge request is sent",
        "def test_expired_card_charge(): assert client.charge_card(card='expired').status_code == 402",
        "The expired card test is documented in the style guide and should be renamed",
        "billing test fixtures live in tests/conftest.py",
        "charges for active cards return 200",
        "the billing docs mention card validation",
        "export function unrelated() { return 1; }",
        "unrelated CSS styling button",
    ] + [f"unrelated filler line {i}" for i in range(10)]
    return {
        "items": items,
        "context": CallContext(
            task="fix the expired card charge failure",
            intent="why does test_expired_card_charge expect 402 but receive 200",
            source="pytest tests/",
        ),
        "relevant": {0, 1},
    }


def _compaction_case() -> dict[str, Any]:
    messages = []
    for i in range(1, 10):
        messages.append({"type": "message", "message": {"role": "user", "content": f"Turn {i}: inspect charge module {i}"}})
        messages.append(
            {
                "type": "message",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": f"Working on turn {i}. " + "detail " * 42},
                        {"type": "toolCall", "id": f"call-{i}", "name": "bash", "arguments": {"command": f"pytest tests/test_{i}.py"}},
                    ],
                },
            }
        )
        messages.append(
            {
                "type": "message",
                "message": {
                    "role": "toolResult",
                    "toolCallId": f"call-{i}",
                    "content": f"result {i}: {'ERROR charge failed with 402 expired card' if i == 4 else 'all ok'}",
                },
            }
        )
    return {
        "messages": messages,
        "query": "finish turn 9 and explain the charge failure",
        "target_tokens": 220,
        "needles": ["ERROR charge failed with 402 expired card", "Turn 9: inspect charge module 9", "Working on turn 9"],
    }


def _ndcg_at_k(ranked: list[int], relevant: set[int], k: int = 5) -> float:
    dcg = sum(1.0 / math.log2(pos + 2) for pos, index in enumerate(ranked[:k]) if index in relevant)
    ideal = sum(1.0 / math.log2(pos + 2) for pos in range(min(k, len(relevant))))
    return dcg / ideal if ideal else 0.0


def _mrr(ranked: list[int], relevant: set[int]) -> float:
    for pos, index in enumerate(ranked):
        if index in relevant:
            return 1.0 / (pos + 1)
    return 0.0


def evaluate(scorer: BlendedScorer) -> dict[str, Any]:
    """Score every fixture: evidence kept first, tokens saved second."""
    cases: list[dict[str, Any]] = []
    for case in _fixture_cases():
        out = shape_tool_result(case["input"], case["context"], scorer, MemorySink())
        recall = sum(needle in out.text for needle in case["needles"]) / len(case["needles"])
        if any(item in out.text for item in case["forbidden"]):
            recall *= 0.5
        reduction = 1.0 - out.out_tokens / out.in_tokens
        cases.append(
            {
                "name": case["name"],
                "score": 0.65 * recall + 0.35 * reduction,
                "recall": recall,
                "reduction": reduction,
                "in_tokens": out.in_tokens,
                "out_tokens": out.out_tokens,
            }
        )
    ranking = _ranking_case()
    scores = scorer.score(ranking["items"], ranking["context"])
    ranked = sorted(range(len(scores)), key=lambda i: (-scores[i], i))
    ndcg, mrr = _ndcg_at_k(ranked, ranking["relevant"]), _mrr(ranked, ranking["relevant"])
    cases.append({"name": "line-ranking", "score": 0.6 * ndcg + 0.4 * mrr, "ndcg_at_5": ndcg, "mrr": mrr})

    compaction = _compaction_case()
    plan = plan_compaction(
        compaction["messages"],
        scorer=scorer,
        query=compaction["query"],
        target_tokens=compaction["target_tokens"],
    )
    model_view = "\n".join(turn.text for turn in read_conversation(apply_plan(plan)))
    retention = sum(needle in model_view for needle in compaction["needles"]) / len(compaction["needles"])
    reduction = 1.0 - plan.tokens_after / plan.tokens_before
    cases.append(
        {
            "name": "compaction",
            "score": 0.6 * retention + 0.4 * reduction,
            "retention": retention,
            "reduction": reduction,
            "in_tokens": plan.tokens_before,
            "out_tokens": plan.tokens_after,
        }
    )
    return {
        "alpha": scorer.alpha,
        "temperature": scorer.reranker.temperature,
        "objective": sum(case["score"] for case in cases) / len(cases),
        "cases": cases,
    }


def run_benchmark(conn: Any, *, reranker_model: str | None = None, tune: bool = False) -> dict[str, Any]:
    """Evaluate the defaults, or the best calibration found when tuning."""
    reranker = CachingReranker(OracleOnnxReranker(conn, model_name=reranker_model or DEFAULT_RERANKER_MODEL))

    def run(alpha: float, temperature: float) -> dict[str, Any]:
        return evaluate(BlendedScorer(reranker, alpha=alpha, temperature=temperature))

    best = run(DEFAULT_ALPHA, DEFAULT_TEMPERATURE)
    if tune:
        for alpha in (0.0, 0.25, 0.5, 0.65, 0.75, 0.9, 1.0):
            for temperature in (1.0, 2.0, 2.6, 3.3, 4.0, 5.5):
                best = max(best, run(alpha, temperature), key=lambda report: report["objective"])
    return best
