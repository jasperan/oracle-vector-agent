"""Show a Jupyter notebook as its cells, not as the JSON it is stored in.

Source comes first and stays as it was written. Outputs are shortened, pictures
become one line, and every cell names its lines in the stored original.
"""
from __future__ import annotations

import json
import re
from bisect import bisect_left
from typing import Any

from .signals import failure_strength
from .structured import Rank, _clip, children

BUDGET = (6000, 14_000, 0.3)
_OUTPUT_LINES = 14
_OUTPUT_CHARS = 1000
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def is_notebook(value: Any) -> bool:
    return isinstance(value, dict) and isinstance(value.get("cells"), list) and "nbformat" in value


def _joined(value: Any) -> str:
    """Notebooks store text as one string or as a list of lines."""
    return "".join(map(str, value)) if isinstance(value, list) else str(value or "")


def _size(value: Any) -> str:
    if isinstance(value, str) and (known := re.search(r"([\d,]+ KB)\W?\d*\W?\]$", value)):
        return known[1]  # The data itself is out already.
    size = len(value) * 3 // 4 if isinstance(value, str) else len(json.dumps(value))
    return f"{max(1, size // 1024):,} KB"


def _trim(text: str) -> str:
    lines = _ANSI_RE.sub("", text).rstrip().split("\n")
    lines = [_clip(line.rsplit("\r", 1)[-1], 300) for line in lines]
    if len(lines) <= _OUTPUT_LINES and sum(map(len, lines)) <= _OUTPUT_CHARS:
        return "\n".join(lines)
    count = len(lines)
    worst = sorted((i for i in range(count) if failure_strength(lines[i]) >= 0.75), key=lambda i: (-failure_strength(lines[i]), i))
    order = [count - 1, 0, *worst[:4], count - 2, 1, count - 3, 2, count - 4, 3, count - 5, 4]
    kept: set[int] = set()
    used = 0
    for index in order:
        if 0 <= index < count and index not in kept and used + len(lines[index]) <= _OUTPUT_CHARS:
            kept.add(index)
            used += len(lines[index]) + 1
    out: list[str] = []
    cursor = 0
    for index in [*sorted(kept), count]:
        if index > cursor:
            out.append(f"… [{index - cursor} lines omitted]")
        if index < count:
            out.append(lines[index])
        cursor = index + 1
    return "\n".join(out)


def _output(output: dict[str, Any]) -> str:
    if output.get("output_type") == "error":
        trace = "\n".join(map(str, output.get("traceback") or []))
        return _trim(trace) or f"{output.get('ename')}: {output.get('evalue')}"
    if "text" in output:
        return _trim(_joined(output["text"]))
    data = output.get("data") or {}
    parts = [f"[{kind}, {_size(data[kind])}]" for kind in data if kind.startswith(("image/", "video/", "application/"))]
    # Rich results carry the same content as text; the HTML is for a browser.
    text = next((_joined(data[kind]) for kind in ("text/plain", "text/markdown", "text/latex", "text/html") if data.get(kind)), "")
    # `<Figure size 640x480 with 1 Axes>` says less than the picture's own line.
    if text and not (parts and re.fullmatch(r"<.*>", text.strip())):
        parts.insert(0, _trim(text))
    return "\n".join(parts)


def _brief(source: str) -> str:
    """What a cell is about: its heading, what it defines, or its first line of content."""
    lines = [line.strip() for line in source.split("\n") if re.search(r"\w", line)]
    for pattern in (r"#{1,6} |(?:async )?def |class ", r"(?!import |from |#|@|%|!pip)"):
        if found := next((line for line in lines if re.match(pattern, line)), None):
            return _clip(found, 90)
    return _clip(lines[0], 90) if lines else "(empty)"


def compact_notebook(text: str, budget: int | None, rank: Rank) -> str:
    """Return the cells of the notebook in ``text``; those that matter most when not all fit."""
    start = len(text) - len(text.lstrip())
    notebook = json.loads(text)
    top = children(text, start)
    cells = notebook["cells"]
    spans = list(children(text, top["cells"][0]).values())
    newlines = [i for i, char in enumerate(text) if char == "\n"]

    def line(offset: int) -> int:
        return bisect_left(newlines, offset) + 1

    titles, bodies, briefs = [], [], []
    # Numbered from 0, as in `.cells[14]` and in the cell ids of Claude Code.
    for number, (cell, (first, last)) in enumerate(zip(cells, spans)):
        kind = cell.get("cell_type") or "code"
        source = _joined(cell.get("source")).strip("\n").rstrip()
        outputs = [shown for output in cell.get("outputs") or [] if (shown := _output(output))]
        titles.append(f"[cell-{number}] {kind}, lines {line(first)}-{line(last - 1)}")
        bodies.append("\n".join([source, *(f"--- output\n{shown}" for shown in outputs)]))
        briefs.append(_brief(source))
    about = notebook.get("metadata") or {}
    language = ((about.get("kernelspec") or {}).get("language") or (about.get("language_info") or {}).get("name") or "notebook")
    head = f"({len(cells)} cells, {language})"

    full = [f"{title}\n{body}" for title, body in zip(titles, bodies)]
    size = sum(len(part) + 2 for part in full)
    if budget is None:
        floor, ceiling, share = BUDGET
        budget = max(floor, min(ceiling, int(size * share)))
    if size <= budget:
        return "\n\n".join([head, *full])

    # One line for each cell is the map; the best cells are opened on it.
    room = budget - sum(len(title) + len(brief) + 3 for title, brief in zip(titles, briefs))
    scores = rank([body[:2000] for body in bodies])
    opened: set[int] = set()
    for index in sorted(range(len(cells)), key=lambda i: (-scores[i], i)):
        if len(bodies[index]) <= room:
            opened.add(index)
            room -= len(bodies[index])
    out = [head]
    for index, title in enumerate(titles):
        out.append(f"\n{full[index]}\n" if index in opened else f"{title}: {briefs[index]}")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))
