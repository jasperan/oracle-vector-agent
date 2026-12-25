"""Measure how many characters of tool output make one token, for docs/TOKENS.md.

    uv run training/measure_tokens.py [--days 7] [--sessions ~/.omp/agent/sessions]

Reads local omp session logs and prints totals only, never text, names, or paths.
"""
from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any, NamedTuple

from oracle_vector_agent.tokens import tokens_for

MIN_CHARS, MAX_CHARS = 2_000, 200_000
MIN_SAMPLES = 30
# Anything else that adds input between two replies spoils the comparison.
SPOILS = {"compaction", "custom_message", "ttsr_injection", "model_change", "branch_summary"}


class Sample(NamedTuple):
    session: int
    model: str
    at: str
    chars: int
    results: int
    tokens: int


def samples(path: Path, session: int) -> list[Sample]:
    found: list[Sample] = []
    before: tuple[int, str] | None = None
    chars = results = 0
    clean = True
    for line in path.read_text(encoding="utf-8", errors="replace").split("\n"):
        try:
            record: dict[str, Any] = json.loads(line)
        except ValueError:
            continue
        kind, message = record.get("type"), record.get("message")
        clean = clean and kind not in SPOILS
        if kind != "message" or not message:
            continue
        if message["role"] == "toolResult":
            content = message.get("content") or []
            parts = [{"type": "text", "text": content}] if isinstance(content, str) else content
            clean = clean and all(part["type"] == "text" for part in parts)
            chars += sum(len(part.get("text") or "") for part in parts)
            results += 1
        elif message["role"] == "assistant":
            usage = message.get("usage")
            if not usage:
                continue
            model = message.get("model") or ""
            size = sum(usage.get(key) or 0 for key in ("input", "cacheRead", "cacheWrite"))
            # The reply itself joins the next input, so its own output was added to `before`.
            if before and clean and results and before[1] == model and MIN_CHARS < chars < MAX_CHARS:
                if size > before[0]:
                    found.append(Sample(session, model, record["timestamp"], chars, results, size - before[0]))
            before = (size + (usage.get("output") or 0), model) if size else None
            chars = results = 0
            clean = True
        else:
            clean = False
    return found


def trim(rows: list[Sample]) -> list[Sample]:
    """Leave out the 5% at either end, where something unrecorded was added or removed."""
    ratios = sorted(row.tokens / row.chars for row in rows)
    low, high = ratios[int(len(ratios) * 0.05)], ratios[int(len(ratios) * 0.95)]
    return [row for row in rows if low <= row.tokens / row.chars <= high]


def fit(rows: list[Sample]) -> tuple[float, float]:
    """Fit tokens = overhead * results + chars / size, weighted by 1 / chars."""
    rr = sum(row.results**2 / row.chars for row in rows)
    rc = sum(row.results for row in rows)
    cc = sum(row.chars for row in rows)
    rt = sum(row.results * row.tokens / row.chars for row in rows)
    ct = sum(row.tokens for row in rows)
    by = rr * cc - rc * rc
    return (rt * cc - ct * rc) / by, by / (rr * ct - rc * rt)


def error(rows: list[Sample], guess) -> str:
    return f"{median(abs(guess(row) / row.tokens - 1) for row in rows):.0%}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--days", type=float, default=7, help="sessions changed in the last N days")
    parser.add_argument("--sessions", type=Path, default=Path.home() / ".omp" / "agent" / "sessions")
    args = parser.parse_args()
    since = time.time() - args.days * 86_400
    logs = sorted(path for path in args.sessions.rglob("*.jsonl") if path.stat().st_mtime > since)
    by_model: dict[str, list[Sample]] = defaultdict(list)
    for session, path in enumerate(logs):
        for row in samples(path, session):
            by_model[row.model].append(row)
    everything = [row for rows in by_model.values() for row in rows]
    if not everything:
        raise SystemExit(f"No usable replies in {len(logs)} logs.")
    days = [datetime.fromisoformat(row.at).date() for row in everything]
    print(f"{len(logs)} logs, {min(days)} to {max(days)}, {len(everything):,} samples\n")
    print("| Model | Samples | Sessions | Chars per token | Overhead per result | Error at 4 | Error in the engine | Error held out |")
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for model, rows in sorted(by_model.items(), key=lambda item: -len(item[1])):
        if len(rows) < MIN_SAMPLES:
            continue
        kept = trim(rows)
        overhead, size = fit(kept)
        # Fitted on every other session, tried on the rest.
        odd, even = ([row for row in kept if row.session % 2 == side] for side in (1, 0))
        held_out = "-"
        if min(len(odd), len(even)) >= MIN_SAMPLES:
            a, b = fit(odd)
            held_out = error(even, lambda row: a * row.results + row.chars / b)
        print(
            f"| {model} | {len(kept):,} | {len({row.session for row in kept})} | {size:.2f} | {overhead:.0f} "
            f"| {error(kept, lambda row: row.chars / 4)} | {error(kept, lambda row: tokens_for(row.chars, model))} | {held_out} |"
        )


if __name__ == "__main__":
    main()
