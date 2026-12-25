"""Notice when an agent opens lines that were just cut.

Agents rarely follow the ``local://`` reference of a cut. They open the file
again, so that is what shows which lines should have stayed. Cuts are kept in
memory, per session, by the process that made them.
"""
from __future__ import annotations

import re
from collections import OrderedDict, defaultdict, deque
from dataclasses import dataclass

from .shaping.classification import read_extension
from .shaping.reads import strip_line_numbers
from .shaping.shape import display_lines
from .shaping.types import ShapeInput
from .text import artifact_ref

# A wider read is browsing; it does not say which lines were missed.
MAX_READ_BACK_LINES = 60
_MAX_CUT_CHARS = 400_000
_CUTS_PER_SESSION = 12
_SESSIONS = 32
# Fewer characters than this can match by accident, such as a closing brace.
_MIN_MATCH_CHARS = 40
_NAME_RE = re.compile(r"[\w-][\w.-]*\.[A-Za-z]\w*")
_NUMBER_RE = re.compile(r"^\s*\d+(?:\t|→|: ?|\| ?)")

Run = tuple[int, int]


@dataclass
class _Cut:
    artifact_id: int
    names: set[str]
    lines: list[str]
    places: dict[str, list[int]]
    kept: set[int]


def _names(input_: ShapeInput) -> set[str]:
    return set(_NAME_RE.findall(input_.path or input_.command or ""))


class RecentCuts:
    def __init__(self) -> None:
        self._sessions: OrderedDict[str, deque[_Cut]] = OrderedDict()

    def add(self, session_id: str, input_: ShapeInput, artifact_id: int, text: str, kept: list[Run]) -> None:
        names = _names(input_)
        if not names or len(text) > _MAX_CUT_CHARS:
            return
        lines = display_lines(text)
        stripped = strip_line_numbers(lines)
        lines = [line.strip() for line in (stripped[0] if stripped else lines)]
        places = defaultdict(list)
        for index, line in enumerate(lines):
            if line:
                places[line].append(index)
        cuts = self._sessions.setdefault(session_id, deque(maxlen=_CUTS_PER_SESSION))
        self._sessions.move_to_end(session_id)
        shown = {index for first, last in kept for index in range(first - 1, last)}
        cuts.append(_Cut(artifact_id, names, lines, places, shown))
        if len(self._sessions) > _SESSIONS:
            self._sessions.popitem(last=False)

    def reopened(self, session_id: str, input_: ShapeInput) -> list[str]:
        """Return references to the omitted lines that this read shows."""
        cuts = self._sessions.get(session_id)
        if not cuts or (input_.tool != "read" and read_extension(input_) is None):
            return []
        names = _names(input_)
        lines = display_lines(input_.text)
        refs: list[str] = []
        seen: set[str] = set()
        for cut in reversed(cuts):  # The latest cut of a file is the one the model saw.
            shared = names & cut.names - seen
            if not shared:
                continue
            seen |= shared
            for first, last in _missed(lines, cut):
                refs.append(f"{artifact_ref(cut.artifact_id)}:{first + 1}-{last + 1}")
                cut.kept.update(range(first, last + 1))  # Seen now: count it once.
        return refs


def _missed(lines: list[str], cut: _Cut) -> list[Run]:
    runs = _matches(lines, cut)
    # Lines between two runs that the cut does not have: the file was edited
    # there, and the agent looks at its own change.
    for (end, _, last), (start, first, _) in zip(runs, runs[1:]):
        changed = any(line.strip() for line in lines[end + 1 : start])
        if changed and 0 < first - last <= MAX_READ_BACK_LINES:
            return []
    found = []
    for _, first, last in runs:
        content = [index for index in range(first, last + 1) if cut.lines[index]]
        omitted = [index for index in content if index not in cut.kept]
        distinct = any(len(cut.places[cut.lines[index]]) == 1 for index in omitted)
        if (
            last - first < MAX_READ_BACK_LINES
            and 2 * len(omitted) >= len(content)
            and distinct
            and sum(len(cut.lines[index]) for index in content) >= _MIN_MATCH_CHARS
        ):
            found.append((first, last))
    return found


def _matches(lines: list[str], cut: _Cut) -> list[tuple[int, int, int]]:
    """Longest runs of ``lines`` that are in the cut text, as (last line, first place, last place)."""
    runs = []
    at = 0
    while at < len(lines):
        best = 0
        first = 0
        for place in cut.places.get(_same(lines[at], cut), ())[:50]:
            length = 1
            while (
                at + length < len(lines)
                and place + length < len(cut.lines)
                and _same(lines[at + length], cut) == cut.lines[place + length]
            ):
                length += 1
            if length > best:
                best, first = length, place
        while best > 1 and not cut.lines[first + best - 1]:
            best -= 1
        if best:
            runs.append((at + best - 1, first, first + best - 1))
        at += best or 1
    return runs


def _same(line: str, cut: _Cut) -> str:
    """The line as the cut has it: read tools may put a line number in front."""
    bare = line.strip()
    return bare if bare in cut.places else _NUMBER_RE.sub("", line).strip()
