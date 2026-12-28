"""Does the short version still hold the answer?

Each capture is a real output of a public command, API, or MCP tool. ``key.json`` has a question
and the facts that an answer needs; an agent wrote it from the raw text, without seeing the filters.
Compared are this engine, two simple ways to reach the same size (the first and last characters,
and the lines that share the most words with the question), and, with ``--baseline``, the engine
of another checkout.

    cd python && uv run python ../benchmark/filters/run.py [--rank] [--baseline /path/to/python/src] [--misses]

Without ``--rank`` no database is needed and lines are ranked by the words they share with the question.
With it, the ranking model in your configured Oracle database takes part, as it does in an agent.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
SRC = HERE.parents[1] / "python" / "src"


def load() -> dict[str, dict]:
    cases = json.loads((HERE / "key.json").read_text())
    for name, case in cases.items():
        case["text"] = gzip.decompress((HERE / "captures" / f"{name}.txt.gz").read_bytes()).decode()
    return cases


def shape_all(rank: bool) -> None:
    """Shape every case with the engine on PYTHONPATH."""
    from oracle_vector_agent.shaping.shape import shape_tool_result
    from oracle_vector_agent.shaping.types import CallContext, ShapeInput

    scorer = None
    if rank:
        from oracle_vector_agent.oracle import OracleConfig, OracleOnnxReranker
        from oracle_vector_agent.scorer import BlendedScorer

        config = OracleConfig.from_env()
        scorer = BlendedScorer(OracleOnnxReranker(config.connect(), model_name=config.reranker_model), max_items=40)

    class Sink:
        def save(self, text: str, label: str) -> str:
            return "ova://0123456789abcdef"

    out = {}
    for name, case in load().items():
        command = case["command"]
        mcp = command.startswith("mcp:")
        call = {"tool": "mcp" if mcp else "bash", "command": command.replace("mcp:", "mcp__server__")}
        started = time.perf_counter()
        result = shape_tool_result(ShapeInput(text=case["text"], **call), CallContext(intent=case["question"]), scorer, Sink())
        out[name] = {"text": result.text, "ms": 1000 * (time.perf_counter() - started)}
    json.dump(out, sys.stdout)


def run(src: Path, rank: bool) -> dict[str, dict]:
    command = [sys.executable, __file__, "--shape", *(["--rank"] if rank else [])]
    env = {**os.environ, "PYTHONPATH": str(src)}
    return json.loads(subprocess.run(command, env=env, check=True, stdout=subprocess.PIPE).stdout)


def head_tail(text: str, size: int) -> str:
    return text if len(text) <= size else f"{text[: size // 2]}\n…\n{text[-(size // 2) :]}"


def matching_lines(text: str, question: str, size: int) -> str:
    """The lines with the most words of the question, in their order, up to ``size``."""
    asked = set(re.findall(r"\w{3,}", question.lower()))
    # A single endless line would be all or nothing.
    pieces = [line[at : at + 200] for line in text.split("\n") for at in range(0, max(len(line), 1), 200)]
    order = sorted(range(len(pieces)), key=lambda i: (-len(asked & set(re.findall(r"\w{3,}", pieces[i].lower()))), i))
    chosen, used = [], 0
    for index in order:
        if used + len(pieces[index]) + 1 <= size:
            chosen.append(index)
            used += len(pieces[index]) + 1
    return "\n".join(pieces[index] for index in sorted(chosen))


def held(facts: list[str], text: str) -> list[bool]:
    """Which facts the text still has. Spaces may differ: a table has its own."""
    flat = re.sub(r"\s+", " ", text)
    return [re.sub(r"\s+", " ", fact) in flat for fact in facts]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rank", action="store_true", help="rank with the model in the configured database")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--misses", action="store_true", help="list the facts that this engine cut")
    parser.add_argument("--shape", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.shape:
        return shape_all(args.rank)

    cases, now = load(), run(SRC, args.rank)
    before = run(args.baseline, args.rank) if args.baseline else {}
    for group in ("tuned", "held-out"):
        names = [name for name, case in cases.items() if case["group"] == group]
        sizes = {name: len(now[name]["text"]) for name in names}
        columns = {
            "filters": now,
            "ends": {n: {"text": head_tail(cases[n]["text"], sizes[n])} for n in names},
            "word match": {n: {"text": matching_lines(cases[n]["text"], cases[n]["question"], sizes[n])} for n in names},
        }
        if before:
            columns["baseline"] = before
        print(f"\n{group}: {len(names)} captures")
        print(f"{'':<22}{'chars':>10}" + "".join(f"{label:>24}" for label in columns))
        totals = {label: [0, 0] for label in columns}
        for name in names:
            facts, row = cases[name]["facts"], f"{name:<22}{len(cases[name]['text']):>10,}"
            for label, outputs in columns.items():
                text = outputs[name]["text"]
                kept = held(facts, text)
                totals[label][0] += len(text)
                totals[label][1] += sum(kept)
                row += f"{len(text):>15,}{f'{sum(kept)}/{len(facts)}':>9}"
                if args.misses and label == "filters" and not all(kept):
                    row += "  missing " + str([fact for fact, ok in zip(facts, kept) if not ok])
            print(row)
        count = sum(len(cases[name]["facts"]) for name in names)
        row = f"{'total':<22}{sum(len(cases[name]['text']) for name in names):>10,}"
        print(row + "".join(f"{size:>15,}{kept / count:>9.0%}" for size, kept in totals.values()))
    print(f"\nslowest: {max(case['ms'] for case in now.values()):.0f} ms")


if __name__ == "__main__":
    main()
