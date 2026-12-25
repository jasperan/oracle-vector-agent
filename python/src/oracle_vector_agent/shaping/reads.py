"""Plan long file reads: declaration maps for source, ranked sections for docs."""
from __future__ import annotations

import re

from .selection import SelectionPolicy, select_evidence
from .signals import STOP_WORDS, query_terms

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
_PASSAGE_SHARE = 0.6
_PASSAGE_RADIUS = 3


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


def outline_source(
    lines: list[str], query: str, budget: int, relevance: list[float] | None = None
) -> list[int]:
    """Keep every declaration that fits, plus the body of the ones asked about.

    With ``relevance`` from the ranker, the passages it rates best come before
    the declarations, in up to ``_PASSAGE_SHARE`` of the budget.
    """
    declarations = [i for i, line in enumerate(lines) if _DECLARATION_RE.search(line)]
    if not declarations:
        return []
    asked = {
        word.lower() for word in _IDENTIFIER_RE.findall(query)
        if len(word) >= 3 and word.lower() not in STOP_WORDS
    }
    priorities = [0.0] * len(lines)
    mandatory: set[int] = set()
    for index in declarations:
        priorities[index] = 0.6
    for index in declarations:
        names = {word.lower() for word in _IDENTIFIER_RE.findall(lines[index].split("(", 1)[0])}
        # A distinctive name match (snake_case, digits, long) beats prose words.
        if not any(name in asked and (len(name) >= 5 or "_" in name) for name in names):
            continue
        priorities[index] = 1.0
        mandatory.add(index)
        for step, cursor in enumerate(range(index + 1, min(len(lines), index + _TARGET_BODY_LINES))):
            if priorities[cursor] == 0.6 and _indent(lines[cursor]) <= _indent(lines[index]):
                break
            priorities[cursor] = max(priorities[cursor], 0.95 - step * 0.004)
    room = int(budget * _PASSAGE_SHARE)
    for index in sorted(range(len(lines)), key=lambda i: -relevance[i]) if relevance else ():
        if room <= 0:
            break
        for cursor in range(max(0, index - _PASSAGE_RADIUS), min(len(lines), index + _PASSAGE_RADIUS + 1)):
            if priorities[cursor] < 0.7:
                priorities[cursor] = 0.7
                room -= len(lines[cursor]) + 1
    return select_evidence(
        lines,
        priorities,
        SelectionPolicy(budget_chars=budget, neighbor_radius=0, mandatory=mandatory, min_priority=0.5),
    )


def _headings(lines: list[str]) -> list[int]:
    found: list[int] = []
    fenced = False
    for index, line in enumerate(lines):
        if _FENCE_RE.match(line):
            fenced = not fenced
        elif not fenced and _HEADING_RE.match(line):
            found.append(index)
    return found


def outline_docs(lines: list[str], query: str, priorities: list[float], budget: int) -> list[int]:
    """Keep the heading map and the best lines of the most relevant sections."""
    headings = _headings(lines)
    if not headings:
        return []
    terms = query_terms(query)
    bounds = list(zip(headings, headings[1:] + [len(lines)]))
    if headings[0] > 0:
        bounds.insert(0, (0, headings[0]))

    def section_score(bound: tuple[int, int]) -> float:
        start, end = bound
        body = max((priorities[i] for i in range(start + 1, end) if lines[i].strip()), default=0.0)
        named = 0.25 if any(term in lines[start].lower() for term in terms) else 0.0
        return 0.7 * body + 0.3 * priorities[start] + named

    ranks = [0.0] * len(lines)
    mandatory = {headings[0]}
    for index in headings:
        ranks[index] = 0.6
    for order, bound in enumerate(sorted(bounds, key=lambda b: (-section_score(b), b[0]))[:3]):
        start, end = bound
        ranks[start] = 1.0 - 0.1 * order
        mandatory.add(start)
        body = sorted((i for i in range(start + 1, end) if lines[i].strip()), key=lambda i: (-priorities[i], i))
        for position, index in enumerate(body[:12 - 4 * order]):
            ranks[index] = 0.9 - 0.1 * order - 0.01 * position
    return select_evidence(
        lines,
        ranks,
        SelectionPolicy(budget_chars=budget, neighbor_radius=0, mandatory=mandatory, min_priority=0.5),
    )
