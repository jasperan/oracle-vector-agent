"""Plan long file reads: the relevant passages, on a map of declarations or headings."""
from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterable
from itertools import takewhile

from .selection import MAX_LINE_CHARS
from .signals import STOP_WORDS

_DECLARATION_RE = re.compile(
    r"^\s*(?:export\s+|default\s+|public\s+|private\s+|protected\s+|static\s+|async\s+|abstract\s+|pub(?:\([^)]*\))?\s+)*"
    r"(?:def|class|function|fn|struct|impl|interface|enum|type|func|module|trait|object|record|"
    r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW|PROCEDURE|FUNCTION|PACKAGE))\b"
    r"|^(?:export\s+)?(?:const|let|var)\b"
)
_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+\S")
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
_NUMBERED_RE = re.compile(r"^\s*(\d+)(?:\t|→|: ?|\| ?)(.*)$")

_TARGET_BODY_LINES = 60
# Code the question names may take this much of the space, and together with the
# passages the ranker rates best this much. The map of the file gets the rest.
_NAMED_SHARE = 0.5
_PASSAGE_SHARE = 0.9
_PASSAGE_RADIUS = 2


def strip_line_numbers(lines: list[str]) -> tuple[list[str], int | None] | None:
    """Undo ``cat -n`` style prefixes; return bare lines and the first number.

    Harness read tools often number their output. Those prefixes hide
    declarations from the planner and would be printed twice. The number is
    ``None`` when the numbering starts over, as it does for several files.
    """
    bare = list(lines)
    offsets: set[int] = set()
    numbered = 0
    for index, line in enumerate(lines):
        match = _NUMBERED_RE.match(line)
        if not match:
            continue
        offsets.add(int(match.group(1)) - index)
        bare[index] = match.group(2)
        numbered += 1
    if not numbered or numbered < 0.8 * len(lines):
        return None
    return bare, offsets.pop() if len(offsets) == 1 else None


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def declarations(lines: list[str]) -> list[int]:
    return [i for i, line in enumerate(lines) if _DECLARATION_RE.search(line)]


_HOLDS_MEMBERS_RE = re.compile(r"\b(?:class|interface|trait|impl)\b")


def named_code(lines: list[str], marks: list[int], query: str) -> list[int]:
    """The declarations the question names, then their bodies, first lines first."""
    spelled = set(_IDENTIFIER_RE.findall(query))
    asked = {
        word.lower() for word in _IDENTIFIER_RE.findall(query)
        if len(word) >= 3 and word.lower() not in STOP_WORDS
    }
    known = set(marks)
    found: dict[int, float] = {}
    for index in marks:
        names = {word.lower() for word in _IDENTIFIER_RE.findall(lines[index].split("(", 1)[0])}
        # A distinctive name match (snake_case, digits, long) beats prose words.
        if not any(name in asked and (len(name) >= 5 or "_" in name) for name in names):
            continue
        found[index] = 0
        # Spelled as code, it is this function that the question is about: all of it comes first.
        exact = any("_" in word and word in lines[index] for word in spelled) and not _HOLDS_MEMBERS_RE.search(lines[index])
        if exact:
            found[index] = -1
        for step, cursor in enumerate(range(index + 1, min(len(lines), index + _TARGET_BODY_LINES)), 1):
            if cursor in known and _indent(lines[cursor]) <= _indent(lines[index]):
                break
            rank = step / len(lines) - 1 if exact else step
            found[cursor] = min(found.get(cursor, rank), rank)
        if _HOLDS_MEMBERS_RE.search(lines[index]):
            # What a class can do says more than the start of its docstring.
            inside = list(takewhile(lambda i: _indent(lines[i]) > _indent(lines[index]), marks[bisect_right(marks, index) :]))
            outer = min((_indent(lines[i]) for i in inside), default=0)
            found.update((i, 0) for i in inside if _indent(lines[i]) == outer)
    return sorted(found, key=lambda i: (found[i], i))


def headings(lines: list[str]) -> list[int]:
    found: list[int] = []
    fenced = False
    for index, line in enumerate(lines):
        if _FENCE_RE.match(line):
            fenced = not fenced
        elif not fenced and _HEADING_RE.match(line):
            found.append(index)
    return found


def outline(
    lines: list[str], marks: list[int], budget: int, relevance: list[float] | None, named: Iterable[int] = ()
) -> list[int]:
    """Choose lines of a file: named code, the best passages, then its map.

    ``marks`` are the declarations or headings. A passage brings the one above
    it, which says where it belongs. Without ``relevance`` there are no
    passages, and the map follows the named code.
    """
    chosen: set[int] = set()
    used = 0

    def add(indexes: Iterable[int], room: float) -> None:
        nonlocal used
        for index in indexes:
            cost = min(len(lines[index]), MAX_LINE_CHARS) + 1
            if index not in chosen and used + cost <= room:
                chosen.add(index)
                used += cost

    best = [] if relevance is None else sorted(
        (i for i, line in enumerate(lines) if line.strip()), key=lambda i: (-relevance[i], i)
    )

    def add_passages(share: float) -> None:
        for index in best:
            if used >= share * budget:
                break
            add(range(max(0, index - _PASSAGE_RADIUS), min(len(lines), index + _PASSAGE_RADIUS + 1)), budget)
            if above := bisect_right(marks, index):
                add([marks[above - 1]], budget)

    add(named, budget * _NAMED_SHARE if best else budget)
    add_passages(_PASSAGE_SHARE)
    add(marks if relevance is None else sorted(marks, key=lambda i: (-relevance[i], i)), budget)
    add_passages(1.0)
    # An empty line between two gaps separates nothing.
    return [i for i in sorted(chosen) if lines[i].strip() or {i - 1, i + 1} & chosen]
