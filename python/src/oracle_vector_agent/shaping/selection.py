"""Evidence selection for shaped tool output.

The selector is independent of any output format: callers supply per-line
priorities, optional mandatory lines, and lines that must not be selected (for
example, passing-test noise). A greedy pass adds the highest-value line first,
then a bounded neighborhood around it, while a char budget keeps the result
compact.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import islice

MAX_LINE_CHARS = 420
_LINE_TAIL_CHARS = 100


@dataclass
class SelectionPolicy:
    budget_chars: int
    neighbor_radius: int = 1
    head_lines: int = 0
    tail_lines: int = 0
    mandatory: set[int] = field(default_factory=set)
    blocked: set[int] = field(default_factory=set)
    min_priority: float = 0.24


def select_evidence(lines: list[str], priorities: list[float], policy: SelectionPolicy) -> list[int]:
    """Return the sorted indexes of the lines worth showing."""
    count = len(lines)
    selected: set[int] = set()
    used = 0

    def add(index: int) -> bool:
        nonlocal used
        if not 0 <= index < count or index in selected or index in policy.blocked:
            return False
        cost = min(len(lines[index]), MAX_LINE_CHARS) + 1
        if used + cost > policy.budget_chars:
            return False
        selected.add(index)
        used += cost
        return True

    for index in sorted(policy.mandatory, key=lambda i: (-priorities[i], i)):
        add(index)
    for index in range(min(policy.head_lines, count)):
        add(index)
    # The end of a text is its last lines that say something.
    tail = (i for i in reversed(range(count)) if lines[i].strip() and i not in policy.blocked)
    for index in islice(tail, policy.tail_lines):
        add(index)
    anchors = sorted(selected)
    order = sorted(range(count), key=lambda i: (-priorities[i], i))
    seeds = [i for i in order if priorities[i] >= policy.min_priority]
    # Mandatory lines get their surrounding context before weaker seeds do.
    for index in sorted(policy.mandatory & selected, key=lambda i: (-priorities[i], i)) + seeds:
        if index not in selected and not add(index):
            continue
        for distance in range(1, policy.neighbor_radius + 1):
            add(index - distance)
            add(index + distance)
    if not anchors and not selected and count:
        add(order[0])
    return sorted(selected)


def clip_line(line: str) -> str:
    if len(line) <= MAX_LINE_CHARS:
        return line
    head = MAX_LINE_CHARS - _LINE_TAIL_CHARS
    return f"{line[:head]} … [+{len(line) - MAX_LINE_CHARS} chars] … {line[-_LINE_TAIL_CHARS:]}"


def render_selected(
    lines: list[str],
    selected: list[int],
    *,
    first_line: int = 1,
    line_numbers: bool = False,
    describe: Callable[[range], str] | None = None,
    places: list[str] | None = None,
) -> str:
    """Render selected lines in order, collapsing omitted runs into markers.

    ``places`` says where each line belongs; the name is shown where it changes.

    ``describe`` adds what a run of omitted lines contained to its marker.
    """
    rendered: list[str] = []
    cursor = 0

    def close_gap(end: int) -> None:
        if end <= cursor:
            return
        gap = lines[cursor:end]
        marker = f"… [lines {cursor + first_line}-{end - 1 + first_line} omitted]"
        if not any(line.strip() for line in gap):
            rendered.append("")
        elif len(gap) == 1 and len(gap[0]) <= 2 * len(marker):
            # A marker is no cheaper than the one short line it stands for.
            rendered.append(show(cursor))
        else:
            about = describe(range(cursor, end)) if describe else ""
            rendered.append(f"{marker[:-1]}: {about}]" if about else marker)

    def show(index: int) -> str:
        line = clip_line(lines[index])
        return f"{index + first_line:>4}| {line}" if line_numbers else line

    place = ""
    for index in selected:
        close_gap(index)
        if places and places[index] != place:
            place = places[index]
            rendered.append(f"== {place}")
        rendered.append(show(index))
        cursor = index + 1
    close_gap(len(lines))
    return "\n".join(rendered)
