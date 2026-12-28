"""Show JSON and tables in a compact form that says where everything else is.

APIs and MCP servers answer in JSON that is mostly repetition: the same keys in
every row, empty fields, a dozen links per object. The view writes rows as a
table, says once what every row shares, and leaves out what is empty. What does
not fit is folded, and every fold names its lines in the stored original.
"""
from __future__ import annotations

import csv
import json
import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import accumulate
from json.decoder import scanstring
from os.path import commonprefix
from typing import Any

from .signals import extract_words, failure_strength

MIN_ROWS = 3
MAX_NAMED = 20
# Tried in turn until every row fits. A row that lost its long text still tells
# the model that it exists; a row that was left out does not.
_CELL_LIMITS = (600, 240, 110, 60)
_MIN_COLUMNS = 5
_MIN_WORTH = 0.8
# A shorter common start costs more in the header than it saves.
_MIN_START = 12
_FLATTEN_DEPTH = 3
_INLINE_CHARS = 140
# Opened this far, a text says what it is; the rest is one read away.
_TEXT_CHARS = 1000
# An omission has to hide more than its own marker says.
_MARKER_CHARS = 80
# Of a map with more entries than fit, this many are opened.
_OPENED = 5
# The share of the question's words that a nested value has to mention.
_RELEVANT = 0.25
# Too little room to open a nested object usefully.
_MIN_ROOM = 160
# Shorter, there is no room for the start of a text and a second place in it.
_MIN_EXCERPT = 200
_EXCERPT_CHARS = 100_000
# A file tree that is mostly names is shown whole up to this size.
_TREE_CHARS = 8000

_URL_RE = re.compile(r"(?:https?|git|ssh)://\S+|git@\S+|/api/\S+")
# The one link worth keeping is the one a person would open.
_PAGE_LINKS = ("html_url", "web_url", "permalink", "webViewLink", "url", "href", "link", "self")
# How a nested object is best named in one word.
_NAMES = ("title", "name", "login", "username", "displayName", "full_name", "key", "label", "id", "sha")
_TELLING_RE = re.compile(
    r"(?:^|[._ ])(?:id|num|number|version|names?|title|key|path|file\w*|login|status|state|conclusion|errors?|message|subject|reason|"
    r"type|level|severity|summary|result|value|count|total|date|\w+_at|email|text|line|labels?|assignees?|priority)$",
    re.IGNORECASE,
)
_DULL_RE = re.compile(
    r"(?:^|[._])(?:node_id|gravatar_id|sha|hash|etag|cursor|checksum|digest|\w+_sha\w*|\w*_?url|email)$|\.(?:id|number)$",
    re.IGNORECASE,
)
# Of a nested object that has a name, such as a user, this much more is shown
# when there is no room for all of it.
_NESTED_RE = re.compile(
    r"^(?:date|state|status|value|count|total|\w*error\w*|message|reason|type|conclusion|severity|success|passed|ok|result)$",
    re.IGNORECASE,
)
# What a label or a user has besides its name.
_DECORATION = {"color", "default"}
# An object with no more fields than this is shown with all of them.
_SMALL_OBJECT = 4
_NOTHING = {"", "0", "false", "{}", "[]"}
# The next call needs these as they are, so the first of them always stays, and
# neither it nor a path is ever cut short.
_IDENTITIES = ("number", "key", "id", "uuid", "sha", "ref", "ts", "slug")
_WHOLE_RE = re.compile(
    r"(?:^|[._ ])(?:path|file|file_?name|full_name|names?|\w*_?(?:id|url|sha|sha\d+|hash|digest|uuid))$", re.IGNORECASE
)
# A longer name or link is cut all the same.
_WHOLE_CHARS = 200
# Identifiers for machines that repeat another one, and notes to whoever fills in a form.
_OPAQUE = {"node_id", "gravatar_id"}
# A table with more columns is one of maps, whose keys are data.
_MAX_COLUMNS = 100
# Arrays of this length or more that sit side by side are the columns of a table.
_MIN_SERIES = 12
_AXIS_RE = re.compile(r"^(?:x|t|ts|.*(?:time|date|day|hour|month|year|index|label|categor|name|id|key)\w*)$", re.IGNORECASE)
_TREE_KEYS = {"name", "type", "children", "path", "size"}
_WS = re.compile(r"[ \t\n\r]*").match
_DECODER = json.JSONDecoder()

Span = tuple[int, int]
Rank = Callable[[list[str]], list[float]]


def children(text: str, at: int) -> dict[Any, Span]:
    """Where each value directly inside the object or array at ``at`` starts and ends."""
    found: dict[Any, Span] = {}
    closing = "]" if text[at] == "[" else "}"
    index = _WS(text, at + 1).end()  # type: ignore[union-attr]
    while text[index] != closing:
        key: Any = len(found)
        if closing == "}":
            key, index = scanstring(text, index + 1)
            index = _WS(text, _WS(text, index).end() + 1).end()  # type: ignore[union-attr]
        _, end = _DECODER.raw_decode(text, index)
        found[key] = (index, end)
        index = _WS(text, end).end()  # type: ignore[union-attr]
        if text[index] == ",":
            index = _WS(text, index + 1).end()  # type: ignore[union-attr]
    return found


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _is_link(value: Any) -> bool:
    if isinstance(value, str):
        return _URL_RE.fullmatch(value) is not None
    return isinstance(value, dict) and bool(value) and all(map(_is_link, value.values()))


def _scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _plain(text: str) -> str:
    """Text as its readers see it, where comments are not shown. That there was one is."""
    if "<!--" not in text:
        return text
    out = []
    at = 0
    while (start := text.find("<!--", at)) >= 0 and (end := text.find("-->", start)) >= 0:
        out += [text[at:start], "[comment]"]
        at = end + 3
    return "".join([*out, text[at:]])


def _stems(words: set[str]) -> set[str]:
    """Words by how they start, so that `healthy` finds `Health` and `ports` finds `port`."""
    return {word[:5] if len(word) > 5 else word.removesuffix("s") for word in words}


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[: max(1, limit - 1)].rstrip()}…"


def _excerpt(text: str, limit: int, asked: set[str]) -> str:
    """How a long text starts and, when the question is about a later part, that part."""
    if limit < _MIN_EXCERPT or not asked:
        return _clip(text, limit)
    opening = int(0.45 * limit)
    best, most, at = 0, 0, 0
    # Case and place hardly matter to a reader; which line says the most of what was asked does.
    for line in text[:_EXCERPT_CHARS].splitlines(keepends=True):
        if at >= opening and (hits := len(asked & _stems(extract_words(line[:500])))) > most:
            best, most = at, hits
        at += len(line)
    if most <= len(asked & _stems(extract_words(text[:opening]))):
        return _clip(text, limit)
    return f"{text[:opening].rstrip()} … {_clip(text[best:], limit - opening - 3)}"


def _cell(value: str, limit: int, asked: set[str] = frozenset()) -> str:  # type: ignore[assignment]
    text = _plain(value)
    if len(text) > limit:
        text = _excerpt(text, limit, asked)
    return _clip(" ".join(text.split()), limit).replace("|", "\\|")


def _lines(first: int, last: int) -> str:
    return f"line {first}" if first == last else f"lines {first}-{last}"


def _named(names: list[str]) -> str:
    more = len(names) - MAX_NAMED
    return ", ".join(names[:MAX_NAMED]) + (f", and {more} more" if more > 0 else "")


@dataclass
class Table:
    """Rows of text cells, and the lines each row has in the original, if it stands in one place."""

    rows: list[dict[str, str]]
    lines: list[tuple[int, int]]
    noun: str = "rows"
    # What makes a row matter besides its words, from 0 to 1.
    weights: list[float] | None = None
    note: str = ""
    # Whether some cells already hold less than the original says.
    shortened: bool = False


def _same_everywhere(rows: list[dict[str, str]], columns: list[str]) -> dict[str, str]:
    if len(rows) < MIN_ROWS:
        return {}
    first = rows[0]
    same = {c: first[c] for c in columns if first.get(c) and all(row.get(c) == first[c] for row in rows)}
    # A table needs something that tells its rows apart.
    return same if len(same) < len(columns) else {}


def _repeated(rows: list[dict[str, str]], columns: list[str], asked: set[str]) -> dict[str, str]:
    """Columns that say nothing, or what an earlier one says: the committer is mostly the author.

    Each comes with how to name it in the note about hidden columns.
    """
    found: dict[str, str] = {}
    seen: dict[str, list[str]] = {}
    for name in columns:
        cells = [row.get(name, "") for row in rows]
        if set(cells) <= _NOTHING:
            found[name] = name
            continue
        alike = {other: sum(map(str.__eq__, cells, theirs)) for other, theirs in seen.items()}
        twin = max(alike, key=alike.__getitem__, default=None)
        if twin and alike[twin] == len(rows):
            found[name] = f"{name} (= {twin})"
        elif twin and alike[twin] >= 0.8 * len(rows) and not _stems(extract_words(name)) & asked:
            found[name] = name
        elif len(set(cells)) > 2:  # Two flags that agree are still two facts.
            seen[name] = cells
    return found


def _worth(column: str, rows: list[dict[str, str]], asked: set[str]) -> float:
    """How much a column tells, to decide which ones to leave out first."""
    filled = sum(1 for row in rows if row.get(column, "") not in _NOTHING) / len(rows)
    score = 1.5 * filled - 0.25 * column.count(".")
    if _stems(extract_words(column)) & asked:
        score += 3
    if re.search(r"error|fail|reason", column, re.IGNORECASE):
        score += 1.5
    if _DULL_RE.search(column):
        return score - 1.5
    return score + (1 if _TELLING_RE.search(column) else 0)


def _shared_start(cells: list[str]) -> str:
    """What every cell of a column of paths or links starts with, up to a slash."""
    start = commonprefix(cells)
    return start[: start.rfind("/") + 1] if len(cells) >= MIN_ROWS else ""


def render_table(table: Table, budget: int, query: str, rank: Rank) -> str:
    """Write rows under one header, within about ``budget`` characters."""
    rows = table.rows
    columns = list(dict.fromkeys(name for row in rows for name, cell in row.items() if cell))
    same = _same_everywhere(rows, columns)
    columns = [name for name in columns if name not in same]

    known = {name.lower(): name for name in reversed(columns)}
    identity = next((known[name] for name in _IDENTITIES if name in known), None)
    whole = {name for name in columns if name == identity or _WHOLE_RE.search(name)}

    def widths(limit: int) -> dict[str, int]:
        found = dict.fromkeys(columns, len(rows))
        for row in rows:
            for name, cell in row.items():
                if name in found:
                    found[name] += min(len(cell), _WHOLE_CHARS if name in whole else limit)
        return found

    hidden: list[str] = []
    asked = _stems(extract_words(query))
    if sum(widths(_CELL_LIMITS[1]).values()) > budget:
        # Tell the rows apart with few columns, for as many rows as possible.
        every = columns
        if len(columns) > _MAX_COLUMNS:
            filled = Counter(name for row in rows for name in row)
            most = sorted(columns, key=lambda name: (name != identity, not _stems(extract_words(name)) & asked, -filled[name]))
            columns = sorted(most[:_MAX_COLUMNS], key=columns.index)
        repeated = _repeated(rows, columns, asked)
        worth = {name: _worth(name, rows, asked) + 5 * (name == identity) for name in columns if name not in repeated}
        ranked = sorted(worth, key=lambda name: (-worth[name], columns.index(name)))
        narrow = widths(_CELL_LIMITS[-2])
        total = sum(narrow[name] for name in ranked)
        while len(ranked) > _MIN_COLUMNS and (total > budget or worth[ranked[-1]] < _MIN_WORTH):
            total -= narrow[ranked.pop()]
        hidden = [repeated.get(name, name) for name in every if name not in ranked]
        columns = [name for name in columns if name in ranked]
    limit = next((size for size in _CELL_LIMITS if sum(widths(size).values()) <= budget), _CELL_LIMITS[-1])

    starts = {name: _shared_start([row[name] for row in rows if row.get(name)]) for name in columns}
    starts = {name: start for name, start in starts.items() if len(start) >= _MIN_START}

    def write(index: int) -> str:
        cells = (
            _cell(rows[index].get(name, "").removeprefix(starts.get(name, "")), _WHOLE_CHARS if name in whole else limit, asked)
            for name in columns
        )
        return "|".join(cells).rstrip("|")

    written = [write(i) for i in range(len(rows))]
    clipped = any(len(row.get(name, "").removeprefix(starts.get(name, ""))) > limit for row in rows for name in columns if name not in whole)
    weights = table.weights or _marked(rows, asked)
    shown = _choose_rows(rows, written, budget, rank, weights)
    # Where a row stands in the original matters once something of it is missing.
    numbered = bool(table.lines) and (bool(hidden) or clipped or table.shortened)
    header = "|".join(f"{name} ({starts[name]}…)" if name in starts else name for name in columns)
    out = [f"({len(rows)} {table.noun}) {'line|' if numbered else ''}{header}"]
    cursor = 0
    for index in [*shown, len(rows)]:
        if index > cursor:
            place = f": {_lines(table.lines[cursor][0], table.lines[index - 1][1])}" if table.lines else ""
            which = f"{table.noun} {cursor + 1}-{index}" if index - cursor > 1 else f"{table.noun[:-1]} {index}"
            out.append(f"… [{which} omitted{place}]")
        if index < len(rows):
            out.append(f"{table.lines[index][0]}|{written[index]}" if numbered else written[index])
        cursor = index + 1
    if same:
        first = sorted(same, key=lambda name: not _stems(extract_words(name)) & asked)
        rest = f"; and {_named(first[MAX_NAMED:])}" if len(first) > MAX_NAMED else ""
        out.append("Same in every row: " + "; ".join(f"{name}={_cell(same[name], 80)}" for name in first[:MAX_NAMED]) + rest)
    if hidden:
        out.append(f"More columns: {_named(hidden)}")
    if table.note:
        out.append(table.note)
    return "\n".join(out)


def _marked(rows: list[dict[str, str]], asked: set[str]) -> list[float]:
    """Which rows stand out in a flag that the question names, such as `yanked` or `draft`."""
    weights = [0.0] * len(rows)
    for name in {name for row in rows for name in row}:
        if not _stems(extract_words(name)) & asked:
            continue
        counts = Counter(row.get(name, "") for row in rows)
        if 1 < len(counts) <= 4:
            usual = counts.most_common(1)[0][0]
            weights = [max(weight, 0.5 * (row.get(name, "") != usual)) for weight, row in zip(weights, rows)]
    return weights


def _choose_rows(
    rows: list[dict[str, str]], written: list[str], budget: int, rank: Rank, weights: list[float]
) -> list[int]:
    if sum(len(line) + 1 for line in written) <= budget:
        return list(range(len(rows)))
    # Judged by the whole row: what makes it relevant may be in a clipped cell.
    ranked = rank([" ".join(f"{name}={cell}" for name, cell in row.items() if cell)[:2000] for row in rows])
    scores = [score + weight for score, weight in zip(ranked, weights)]
    chosen = {len(rows) - 1}
    used = len(written[-1])
    for index in sorted(range(len(rows)), key=lambda i: (-scores[i], i)):
        if index not in chosen and used + len(written[index]) + 40 <= budget:
            chosen.add(index)
            used += len(written[index]) + 40
    # A marker for one short row between two others would be as long as the row.
    chosen.update(i for i in range(1, len(rows) - 1) if {i - 1, i + 1} <= chosen and len(written[i]) <= _MARKER_CHARS)
    return sorted(chosen)


@dataclass
class _View:
    text: str
    query: str
    rank: Rank
    left_out: dict[str, None] = field(default_factory=dict)
    empty: dict[str, bool] = field(default_factory=dict)
    starts: list[int] = field(default_factory=list)
    shortened: bool = False

    def __post_init__(self) -> None:
        self.starts = [0, *accumulate(len(line) + 1 for line in self.text.split("\n"))]
        self.asked = _stems(extract_words(self.query))

    def line(self, offset: int) -> int:
        return bisect_right(self.starts, offset)

    def place(self, span: Span) -> str:
        return _lines(self.line(span[0]), self.line(span[1] - 1))

    def fields(self, value: dict[str, Any]) -> dict[str, Any]:
        """The fields worth showing: not the empty ones, and one link of many."""
        links = [key for key, child in value.items() if _is_link(child)]
        keep = None
        if len(links) >= 3:
            keep = next((key for key in _PAGE_LINKS if key in links), links[0])
            self.left_out.update(dict.fromkeys(key for key in links if key != keep))
        asked = {key for key, child in value.items() if child is None and _stems(extract_words(key)) & self.asked}
        for key, child in value.items():
            self.empty[key] = self.empty.get(key, True) and _is_empty(child)
        opaque = {key for key in value.keys() & _OPAQUE if not _stems(extract_words(key)) & self.asked}
        self.left_out.update(dict.fromkeys(key for key in value if key in opaque))
        return {
            key: child for key, child in value.items()
            if (not _is_empty(child) or key in asked) and key not in opaque and (keep is None or key == keep or key not in links)
        }

    def flat(self, value: dict[str, Any], terse: bool, prefix: str = "", depth: int = 1) -> Iterator[tuple[str, str]]:
        shown = self.fields(value)
        if terse and depth > 1 and (named := next((key for key in _NAMES[:-2] if isinstance(shown.get(key), str)), None)):
            shown = {key: child for key, child in shown.items() if key == named or _NESTED_RE.match(key)}
        for key, child in shown.items():
            name = f"{prefix}{key}"
            if isinstance(child, dict) and depth < _FLATTEN_DEPTH:
                yield from self.flat(child, terse, f"{name}.", depth + 1)
            elif isinstance(child, (dict, list)):
                yield name, self.inline(child)
            else:
                yield name, _scalar(child)

    def rows(self, items: list[dict[str, Any]], budget: int) -> list[dict[str, str]]:
        """The items as rows of text; nested objects by name when all of it is too much."""
        self.shortened = False
        rows = [dict(self.flat(item, False)) for item in items]
        if sum(len(name) + len(cell) for row in rows for name, cell in row.items()) <= budget:
            return rows
        terse = [dict(self.flat(item, True)) for item in items]
        self.shortened |= terse != rows
        return terse

    def inline(self, value: Any) -> str:
        if isinstance(value, dict):
            return "{" + ", ".join(f"{k}: {self.inline(v)}" for k, v in self.fields(value).items()) + "}"
        if isinstance(value, list):
            return ", ".join(self.brief(item) if isinstance(item, dict) else self.inline(item) for item in value)
        return _scalar(value)

    def brief(self, item: dict[str, Any]) -> str:
        """An object by its name, and what is telling about it: `test (conclusion: failure)`."""
        named = next((key for key in _NAMES if isinstance(item.get(key), (str, int))), None)
        if named is None:
            return self.inline(item)
        others = {key: child for key, child in self.fields(item).items() if key != named}
        small = len(item) <= _SMALL_OBJECT
        telling = {
            key: child for key, child in others.items()
            if key not in _DECORATION and not isinstance(child, (dict, list)) and not _is_link(child)
            and (_NESTED_RE.match(key) or (small and len(_scalar(child)) <= 60))
        }
        left = dict.fromkeys(key for key in others if key not in telling)
        self.left_out.update(left)
        self.shortened |= not left.keys() <= _DECORATION
        about = ", ".join(f"{key}: {_scalar(child)}" for key, child in telling.items())
        return f"{_scalar(item[named])} ({about})" if about else _scalar(item[named])

    def score(self, key: Any, span: Span) -> float:
        """How much a nested value has to do with the question."""
        words = _stems(extract_words(self.text[span[0] : min(span[1], span[0] + 20_000)]))
        share = len(self.asked & words) / len(self.asked) if self.asked else 0.0
        return share + (0.5 if self.asked & _stems(extract_words(str(key))) else 0.0)

    def render(self, value: Any, span: Span, budget: int, depth: int = 0) -> str:
        if isinstance(value, dict):
            return self.render_object(value, span, budget, depth)
        if isinstance(value, list):
            return self.render_list(value, span, budget, depth)
        return self.string(_scalar(value), span, budget)

    def string(self, text: str, span: Span, budget: int) -> str:
        text = _plain(text).rstrip()
        limit = max(_INLINE_CHARS, min(budget, _TEXT_CHARS))
        if len(text) <= limit:
            return text
        return f"{_excerpt(text, limit, self.asked).removesuffix('…')}… [+{len(text) - limit:,} chars, {self.place(span)}]"

    def fold(self, value: Any, span: Span) -> str:
        """One line for a value that stays closed: as much of it as fits, and where it is."""
        if isinstance(value, list):
            return f"[{len(value)} items] ({self.place(span)})"
        parts = [
            f"{key}: {'{…}' if isinstance(child, dict) else f'[{len(child)}]' if isinstance(child, list) else _cell(_scalar(child), 40)}"
            for key, child in self.fields(value).items()
        ]
        shown = _clip(", ".join(parts), _INLINE_CHARS)
        return f"{{{shown}}} ({len(value)} fields, {self.place(span)})"

    def render_object(self, value: dict[str, Any], span: Span, budget: int, depth: int = 0) -> str:
        shown = self.fields(value)
        spans = children(self.text, span[0])
        written: dict[str, str] = {}
        nested: list[str] = []
        room = budget
        for first, names in self.side_by_side(shown).items():
            rows = [dict(zip(names, map(_scalar, cells))) for cells in zip(*(shown[name] for name in names))]
            table = render_table(Table(rows, []), int(0.7 * room), self.query, self.rank)
            places = ", ".join(f"{name} ({self.place(spans[name])})" for name in names)
            written[first] = f"side by side: {places}\n" + "\n".join(f" {line}" for line in table.split("\n"))
            room -= len(written[first]) + 1
            shown = {key: child for key, child in shown.items() if key == first or key not in names}
        for key, child in shown.items():
            if key in written:
                continue
            if isinstance(child, (dict, list)):
                self.shortened = False
                inline = self.inline(child) if spans[key][1] - spans[key][0] <= 8 * _INLINE_CHARS else None
                if inline is None or len(inline) > _INLINE_CHARS:
                    nested.append(key)
                    continue
                written[key] = f"{key}: {inline}" + (f" ({self.place(spans[key])})" if self.shortened else "")
            elif isinstance(child, str) and len(child) > 2 * _INLINE_CHARS:
                nested.append(key)
                continue
            else:
                written[key] = f"{key}: {_scalar(child)}"
            room -= len(written[key]) + 1
        # What the question is about is opened first, then what is small. Of equal
        # entries the last is the newest: versions and dates are added at the end.
        scores = {key: self.score(key, spans[key]) for key in nested}
        nested.sort(key=lambda key: (-scores[key], spans[key][1] - spans[key][0]))
        if len(nested) * _MARKER_CHARS > 0.6 * room and len(nested) > _OPENED:
            nested.sort(key=lambda key: (-scores[key], -spans[key][0]))
            nested = nested[:_OPENED]
        for position, key in enumerate(nested):
            child = shown[key]
            # The others need at least a line each.
            free = room - _MARKER_CHARS * (len(nested) - position - 1)
            # Room is no reason to show what nobody asked about.
            beside = bool(self.asked) and scores[key] < _RELEVANT
            if isinstance(child, str):
                written[key] = f"{key}: {self.string(child, spans[key], min(int(free * 0.7), 300 if beside else _TEXT_CHARS))}"
            elif free < _MIN_ROOM or (beside and depth and isinstance(child, dict)):
                written[key] = f"{key}: {self.fold(child, spans[key])}"
            else:
                share = free if position == len(nested) - 1 else int(free * 0.7)
                body = self.render(child, spans[key], share, depth + 1)
                written[key] = f"{key}:\n" + "\n".join(f" {line}" for line in body.split("\n"))
            room -= len(written[key]) + 1
        return self._within(list(shown), written, spans, budget)

    def _within(self, keys: list[Any], written: dict[Any, str], spans: dict[Any, Span], budget: int) -> str:
        """Join the fields. Objects used as maps can have thousands: then the best ones."""
        chosen = {i for i, key in enumerate(keys) if key in written}
        if len(chosen) > 12 and sum(len(written[keys[i]]) + 1 for i in chosen) > 1.2 * budget:
            candidates = sorted(chosen)
            scores = dict(zip(candidates, self.rank([written[keys[i]][:2000] for i in candidates])))
            chosen = set()
            used = 0
            for index in sorted(candidates, key=lambda i: (-scores[i], -i)):
                cost = len(written[keys[index]]) + _MARKER_CHARS
                if used + cost <= budget:
                    chosen.add(index)
                    used += cost
        out: list[str] = []
        cursor = 0
        for index in [*sorted(chosen), len(keys)]:
            if index > cursor:
                gap = keys[cursor:index]
                if all(key in written for key in gap) and sum(len(written[key]) + 1 for key in gap) <= _MARKER_CHARS:
                    out += [written[key] for key in gap]
                else:
                    names = _clip(", ".join(map(str, gap)), 80)
                    fields = "field" if len(gap) == 1 else "fields"
                    place = self.place((spans[gap[0]][0], spans[gap[-1]][1]))
                    out.append(f"… [{len(gap)} {fields} omitted: {names}; {place}]")
            if index < len(keys):
                out.append(written[keys[index]])
            cursor = index + 1
        return "\n".join(out)

    def series(self, value: list[Any], span: Span, budget: int) -> str:
        items = [_scalar(item) for item in value]
        if len(items) <= 3:
            return ", ".join(items)
        limit = max(_INLINE_CHARS, min(budget, _TEXT_CHARS))
        fit = sum(1 for size in accumulate(len(item) + 2 for item in items) if size <= limit)
        more = f", … [+{len(items) - fit} more, {self.place(span)}]" if 0 < fit < len(items) else ""
        shown = ", ".join(items[:fit]) if fit else self.string(", ".join(items), span, budget)
        return f"({len(items)} items) {shown}{more}"

    def side_by_side(self, value: dict[str, Any]) -> dict[str, list[str]]:
        """Arrays of equal length that are the columns of one table, by the first of them."""
        groups: dict[int, list[str]] = {}
        for key, child in value.items():
            if isinstance(child, list) and len(child) >= _MIN_SERIES and not any(isinstance(item, (dict, list)) for item in child):
                groups.setdefault(len(child), []).append(key)
        # Two lists of names that happen to be as long say nothing about each other.
        return {names[0]: names for names in groups.values() if len(names) > 1 and any(map(_AXIS_RE.match, names))}

    def tree(self, items: list[Any], span: Span, folder: str = "") -> dict[str, tuple[str, Span]] | None:
        """The names in each folder of a file tree, or ``None`` when the list is something else."""
        if not all(isinstance(item, dict) and isinstance(item.get("name"), str) and item.keys() <= _TREE_KEYS for item in items):
            return None
        files = [item["name"] for item in items if not item.get("children")]
        found = {folder or "./": (", ".join(files), span)} if files else {}
        spans = children(self.text, span[0])
        for index, item in enumerate(items):
            if below := item.get("children"):
                inside = self.tree(below, children(self.text, spans[index][0])["children"], f"{folder}{item['name']}/")
                if inside is None:
                    return None
                found |= inside
        return found

    def render_list(self, value: list[Any], span: Span, budget: int, depth: int) -> str:
        if not any(isinstance(item, (dict, list)) for item in value):
            return self.series(value, span, budget)
        if any(isinstance(item, dict) and item.get("children") for item in value) and (folders := self.tree(value, span)):
            written = {name: f"{name}: {files}" for name, (files, _) in folders.items()}
            places = {name: place for name, (_, place) in folders.items()}
            return self._within(list(folders), written, places, max(budget, _TREE_CHARS))
        spans = children(self.text, span[0])
        if len(value) >= MIN_ROWS and all(isinstance(item, dict) for item in value):
            places = [(self.line(a), self.line(b - 1)) for a, b in spans.values()]
            if any(rows := self.rows(value, budget)):
                return render_table(Table(rows, places, shortened=self.shortened), budget, self.query, self.rank)
        out: list[str] = []
        room = budget
        for index, item in enumerate(value):
            if room < _MIN_ROOM and index:
                rest = (spans[index][0], spans[len(value) - 1][1])
                which = f"items {index + 1}-{len(value)}" if index + 1 < len(value) else f"item {len(value)}"
                out.append(f"… [{which} omitted: {self.place(rest)}]")
                break
            body = self.render(item, spans[index], room // min(2, len(value) - index), depth)
            out.append("- " + "\n  ".join(body.split("\n")))
            room -= len(body) + 3
        return "\n".join(out)

    def notes(self) -> str:
        empty = [key for key, always in self.empty.items() if always]
        return (f"\nFields left out: {_named(list(self.left_out))}" if self.left_out else "") + (
            f"\nEmpty: {_named(empty)}" if empty else ""
        )


def compact_json(text: str, budget: int, query: str, rank: Rank) -> str:
    """Return a view of JSON text whose folds point at the lines of ``text``."""
    view = _View(text, query, rank)
    start = _WS(text, 0).end()  # type: ignore[union-attr]
    value, end = _DECODER.raw_decode(text, start)
    return view.render(value, (start, end), budget) + view.notes()


def parse_json_lines(lines: list[str]) -> list[dict[str, Any]] | None:
    """Parse JSON Lines, or return ``None`` when any line is something else."""
    rows = []
    for line in lines:
        if not line.strip():
            continue
        if not line.lstrip().startswith("{"):
            return None
        try:
            rows.append(json.loads(line))
        except ValueError:
            return None
    return rows if len(rows) >= MIN_ROWS else None


def compact_json_lines(lines: list[str], rows: list[dict[str, Any]], budget: int, query: str, rank: Rank) -> str:
    places = [(number, number) for number, line in enumerate(lines, 1) if line.strip()]
    view = _View("", query, rank)
    table = Table(view.rows(rows, budget), places)
    table.shortened = view.shortened
    return render_table(table, budget, query, rank) + view.notes()


def compact_table(text: str, delimiter: str, budget: int, query: str, rank: Rank) -> str | None:
    """Return a view of a CSV or TSV file with a header row, or ``None`` when it has none."""
    reader = csv.reader(text.split("\n"), delimiter=delimiter)
    records: list[list[str]] = []
    places: list[tuple[int, int]] = []
    before = 0
    for record in reader:
        if record:
            records.append(record)
            places.append((before + 1, reader.line_num))
        before = reader.line_num
    if len(records) <= MIN_ROWS or len(records[0]) < 2:
        return None
    header = [name or f"column {i}" for i, name in enumerate(records[0], 1)]
    return render_table(Table([dict(zip(header, row)) for row in records[1:]], places[1:]), budget, query, rank)
