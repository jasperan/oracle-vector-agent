"""Undo what tools wrap around text, and take encoded files out of it."""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import Any

from .types import ShapeInput

# No word, path, hash, or key is this long. A model cannot read one that is.
_BLOB_CHARS = 400
_BLOB_RE = re.compile(rf"(?:data:([\w.+-]+/[\w.+-]+)(?:;[\w=-]+)*;base64,)?[A-Za-z0-9+/_-]{{{_BLOB_CHARS},}}={{0,2}}")
# How the first bytes of common files look in Base64.
_KINDS = {
    "iVBORw0KGgo": "image/png",
    "/9j/": "image/jpeg",
    "R0lGOD": "image/gif",
    "UklGR": "image/webp",
    "PHN2Zy": "image/svg+xml",
    "JVBERi0": "application/pdf",
    "UEsDB": "application/zip",
    "H4sI": "application/gzip",
    "d09GM": "font/woff2",
}
# The text may have this much around it, such as a name, links, or a status.
_ENVELOPE_CHARS = 3000
_MIN_LINES = 8
# A character that no tool prints.
_MARK = "\ue0f7"
_TAKEN_RE = re.compile(rf"\[[^\[\]\n]* KB{_MARK}(\d+){_MARK}\]")
_VALUE_CHARS = 300
# Links that lead to the rest of the text, unlike links to the same thing elsewhere.
_FOLLOW_RE = re.compile(r"next|prev|cursor|page|more|continu", re.IGNORECASE)
_FENCE = "\n```json\n"
_WRAPPERS = {"content", "result", "text", "output", "data", "body"}


# `gh run view --log` starts every line with the job, the step, and the time.
_JOB_LINE_RE = re.compile(r"([^\t]*)\t([^\t]*)\t\ufeff?\d{4}-\d\d-\d\dT(\d\d:\d\d:\d\d)[\d.]*Z ?")


def split_job_log(lines: list[str]) -> tuple[list[str], list[str]] | None:
    """Separate the lines of a CI log from the job, step, and time that each of them starts with."""
    matches = [_JOB_LINE_RE.match(line) for line in lines]
    if len(lines) < _MIN_LINES or sum(map(bool, matches)) < 0.9 * sum(1 for line in lines if line.strip()):
        return None
    bare, places = [], []
    place = ""
    hours: dict[str, list[str]] = {}
    for line, match in zip(lines, matches):
        if match:
            place = " / ".join(filter(None, match.groups()[:2]))
            hours.setdefault(place, []).append(match[3])
        bare.append(line[match.end() :] if match else line)
        places.append(place)
    names = {place: f"{place} ({times[0]} to {times[-1]})" for place, times in hours.items()}
    return bare, [names.get(place, place) for place in places]


def strip_blobs(text: str) -> tuple[str, Callable[[str], str]]:
    """Replace every encoded file with its type and size, and return how to put them back.

    No line is added or removed.
    """
    taken: list[str] = []

    def describe(match: re.Match[str]) -> str:
        data = match.group(0)
        encoded = data.rpartition(",")[2]
        if len(set(encoded[:200])) < 12:
            return data  # A ruler or a row of the same letter.
        kind = match.group(1) or next((k for start, k in _KINDS.items() if encoded.startswith(start)), "Base64")
        taken.append(data)
        # The hidden number tells two files of one size apart, wherever they end up.
        return f"[{kind} data, {max(1, len(encoded) * 3 // 4096):,} KB{_MARK}{len(taken) - 1}{_MARK}]"

    bare = _BLOB_RE.sub(describe, text) if len(text) >= _BLOB_CHARS else text

    return bare, lambda text: _TAKEN_RE.sub(lambda match: taken[int(match[1])], text)


def hide_marks(text: str) -> str:
    """The text without the numbers of the files that were taken out, also where one was cut."""
    return re.sub(rf"{_MARK}\d*{_MARK}?", "", text)


def _largest_string(value: Any, path: tuple[Any, ...] = ()) -> tuple[str, tuple[Any, ...]]:
    if isinstance(value, str):
        return value, path
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    best: tuple[str, tuple[Any, ...]] = ("", path)
    for key, child in items:
        found = _largest_string(child, (*path, key))
        if len(found[0]) > len(best[0]):
            best = found
    return best


@dataclass
class Envelope:
    """The text inside a JSON envelope, and what else the envelope said."""

    inner: ShapeInput
    # Follows the text wherever all of it is stored or shown.
    tail: str = ""
    # Goes under a shortened text. The lines it names depend on how many the text has where it is stored.
    note: Callable[[int], str] | None = None


def unwrap(input_: ShapeInput) -> Envelope | None:
    """Open a JSON envelope, or return ``None`` when there is none.

    MCP servers answer with ``{"content": "<the text>"}`` or ``{"result": ...}``,
    where every newline and quote is escaped.
    """
    text = input_.text
    if input_.tool not in ("mcp", "bash"):
        return None
    if envelope := _said_twice(input_):
        return envelope
    if not text.lstrip().startswith(("{", "[")):
        return None
    # Escaped text has long lines; do not parse a large pretty document for nothing.
    if len(text) / (text.count("\n") + 1) < _BLOB_CHARS:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    inner, path = _largest_string(value)
    if not path:
        return None
    holder = value
    for key in path[:-1]:
        holder = holder[key]
    if inner.lstrip().startswith(("{", "[")):
        try:
            holder[path[-1]] = json.loads(inner)
        except ValueError:
            return None
        # A document inside a document: show it as one, without what only wraps it.
        while isinstance(value, dict) and len(value) == 1 and next(iter(value)) in _WRAPPERS:
            (value,) = value.values()
        return Envelope(replace(input_, text=json.dumps(value, indent=1, ensure_ascii=False)))
    if inner.count("\n") < _MIN_LINES:
        return None
    del holder[path[-1]]
    if len(json.dumps(value)) > min(_ENVELOPE_CHARS, len(inner)):
        return None
    said = [(key, text) for key, text in _scalars(value) if (key, text) != ("type", "text")]
    # A file server says which file it is, and that decides how to read it.
    named = next((text for wanted in ("path", "filename", "name") for key, text in said if key == wanted), None)
    envelope = Envelope(replace(input_, text=inner, path=named or input_.path))
    if said:
        # After the text, so that its lines keep their own numbers.
        envelope.tail = "\n\n" + "\n".join(f"{key}: {text}" for key, text in said)
        shown = [
            f"{key}={text if len(text) <= _VALUE_CHARS else text[:_VALUE_CHARS] + '…'}"
            for key, text in said if "://" not in text or _FOLLOW_RE.search(key)
        ]
        links = list(dict.fromkeys(key for key, text in said if "://" in text and not _FOLLOW_RE.search(key)))
        if links:
            shown.append(f"links {', '.join(links)}")
        about = "; ".join(shown)
        envelope.note = lambda lines: f"With the text came {about} (lines {lines + 2}-{lines + 1 + len(said)})"
    return envelope


def _said_twice(input_: ShapeInput) -> Envelope | None:
    """Find a result that comes as text and once more as JSON, which is how omp prints those of MCP servers."""
    text = input_.text.rstrip()
    at = text.rfind(_FENCE)
    if at < 0 or not text.endswith("\n```"):
        return None
    try:
        value = json.loads(text[at + len(_FENCE) : -4])
        said = text[:at].strip()
        if isinstance(value, dict) and len(value) == 1:
            (value,) = value.values()
        if not (value.strip() == said if isinstance(value, str) else value == json.loads(said)):
            return None
    except ValueError:
        return None
    count = text.count("\n", at)
    return Envelope(
        replace(input_, text=text[:at]),
        tail=input_.text[at:],
        note=lambda lines: f"The same follows as JSON (lines {lines + 1}-{lines + count})",
    )


def _scalars(value: Any, name: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _scalars(child, key)
    elif isinstance(value, list):
        for child in value:
            yield from _scalars(child, name)
    elif value not in (None, ""):
        # One line each, so that lines can be counted.
        yield name or "text", json.dumps(value, ensure_ascii=False) if "\n" in str(value) else str(value)
