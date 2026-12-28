# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow"]
# ///
"""Write ``data.js`` and ``shots/`` for the page from ``docs/diagrams/example.json``.

    uv run docs/page/build.py

Each sample becomes the original lines plus what the engine did with them, so the
page can fold and unfold the real thing. Nothing is typed in by hand.
"""
from __future__ import annotations

import gzip
import json
import re
from pathlib import Path
from typing import Any

from PIL import Image

HERE = Path(__file__).parent
DIAGRAMS = HERE.parent / "diagrams"
DATA = json.loads((DIAGRAMS / "example.json").read_text(encoding="utf-8"))


def capture(name: str) -> list[str]:
    path = HERE.parents[1] / f"benchmark/filters/captures/{name}.txt.gz"
    return gzip.decompress(path.read_bytes()).decode("utf-8").rstrip("\n").split("\n")


SOURCES = {"report": (DIAGRAMS / "pytest.txt").read_text(encoding="utf-8").rstrip("\n").split("\n"), "build": capture("docker_build_fail")}
MARKER = re.compile(r"… \[lines (\d+)-(\d+) omitted(?:: (.*))?\]")


def items(case: dict[str, Any], lines: list[str]) -> list[list[Any]]:
    """What the model reads, in order: kept line numbers, and gaps as [from, to, words]."""
    kept = {n for why in ("rule", "answer", "beside") for n in case.get(why, ())}
    out: list[Any] = []
    cursor = 1
    for text in case["out"].split("\n"):
        if text.startswith("Full output:"):
            break
        if found := MARKER.match(text):
            first, last = int(found[1]), int(found[2])
            assert first == cursor, (first, cursor)
            out.append([first, last, found[3] or ""])
            cursor = last + 1
        elif cursor <= len(lines) and lines[cursor - 1] == text:  # chosen, or a gap so short that the line itself is shorter
            out.append(cursor)
            cursor += 1
        else:  # a run of dropped blank lines is shown as one
            assert not text, (cursor, text)
            while cursor <= len(lines) and not lines[cursor - 1].strip() and cursor not in kept:
                cursor += 1
            out.append(0)
    assert {n for n in kept if n <= len(lines)} <= {i for i in out if isinstance(i, int)}
    return out


def sample(name: str) -> dict[str, Any]:
    case = DATA[name]
    lines = SOURCES.get(name, DATA["log"])
    return {key: case[key] for key in ("question", "command", "chars", "out_chars", "rule", "scores") if key in case} | {"items": items(case, lines)}


def pair(name: str, original: list[str], came_from: str, rows: list[str], hot: list[int] | None = None) -> dict[str, Any]:
    """The start of the original beside a part of what the model reads; ``hot`` rows answer the question."""
    case = DATA[name]
    return {key: case[key] for key in ("question", "chars", "out_chars")} | {"title": came_from, "was": original, "rows": rows, "hot": hot or []}


def issues() -> dict[str, Any]:
    out = DATA["issues"]["out"].split("\n")
    pulls = next(i for i, name in enumerate(out[0].split("|")) if name.startswith("pull_request"))
    table = [line.split("|") for line in out if re.match(r"\d+\|", line)]
    asked = [i for i, cells in enumerate(table) if cells[pulls]]
    assert len(table) == 30 and asked
    shows = sorted({0, 1, 2, 3, 28, 29, *asked})
    rows, hot = ["(30 rows) line|…|number|title|…|pull_request.html_url"], []
    for k, i in enumerate(shows):
        if k and shows[k - 1] != i - 1:
            rows.append("⋮")
        if i in asked:
            hot.append(len(rows))
        cells = table[i]
        rows.append(f"{cells[0]}|…|{cells[2]}|{cells[3]}|…|{cells[pulls]}")
    rows += [line for line in out if line.startswith(("Same in every", "Fields left"))]
    return pair("issues", capture("mcp_github_0")[:19], "What GitHub sends", rows, hot)


def web_page() -> dict[str, Any]:
    out = DATA["page"]["out"].split("\n")
    start = next(i for i, line in enumerate(out) if line.startswith("link "))
    end = next(i for i, line in enumerate(out) if line.startswith("pip install")) + 1
    tab = next(i for i, line in enumerate(out) if "Release history. Focus" in line and line.strip().startswith("tab "))
    rows = [*out[start:end], "⋮", *out[tab - 1 : tab + 1]]
    return pair("page", capture("page_pypi")[6:25], "What the browser sends", rows, [len(rows) - 1])


def workbook() -> dict[str, Any]:
    case = DATA["workbook"]
    cells = [line.split("| ", 1)[1].split(" | ") for line in case["out"].split("\n") if re.match(r"\d+\| ", line)][:6]
    return {"path": case["path"], "out_chars": case["out_chars"], "cells": cells, "rows": case["out"].split("\n")}


def shots() -> dict[str, Any]:
    """The same two rows of two screenshots, as taken and at the smaller size."""
    sent = DATA["retina"]["sent"]
    (HERE / "shots").mkdir(exist_ok=True)
    for name, box in (("retina", (1860, 707, 2340, 863)), ("dense", (640, 168, 770, 210))):
        taken = Image.open(DIAGRAMS / f"inputs/{name}.png").convert("RGB")
        small = taken.resize(sent["size"], Image.Resampling.LANCZOS).resize(taken.size, Image.Resampling.BICUBIC)
        for kind, picture in (("taken", taken), ("small", small)):
            picture.crop(box).resize((1104, 358), Image.Resampling.BICUBIC).save(HERE / f"shots/{name}-{kind}.webp", quality=84)
    return sent


def main() -> None:
    page = {
        "text": {"log": DATA["log"], **SOURCES},
        "samples": {name: sample(name) for name in ("report", "backup", "checkout", "https", "build")},
        "pairs": {"issues": issues(), "page": web_page()},
        "workbook": workbook(),
        "shots": shots(),
    }
    answer = next(n for n, line in enumerate(DATA["log"], 1) if "certificate renewed" in line)
    assert answer not in page["samples"]["https"]["items"], "no longer a miss: change what the page says about it"
    page["samples"]["https"]["missed"] = answer
    page["samples"]["report"].pop("scores")  # rules decide a test report; the page does not show scores for it
    (HERE / "data.js").write_text("window.OVA = " + json.dumps(page, ensure_ascii=False, separators=(",", ":")) + ";\n", encoding="utf-8")
    for name, case in page["samples"].items():
        read = sum(isinstance(i, int) and i > 0 for i in case["items"])
        print(f"{name:9} {read} lines read, {sum(isinstance(i, list) for i in case['items'])} gaps")


if __name__ == "__main__":
    main()
