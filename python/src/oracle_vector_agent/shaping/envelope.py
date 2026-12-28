"""Undo what tools wrap around text, and take encoded files out of it."""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import replace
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
_WRAPPERS = {"content", "result", "text", "output", "data", "body"}


# `gh run view --log` starts every line with the job, the step, and the time.
_JOB_LINE_RE = re.compile(r"([^\t]*)\t([^\t]*)\t\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ?")


def split_job_log(lines: list[str]) -> tuple[list[str], list[str]] | None:
    """Separate the lines of a CI log from the job and step that each of them names."""
    matches = [_JOB_LINE_RE.match(line) for line in lines]
    if len(lines) < _MIN_LINES or sum(map(bool, matches)) < 0.9 * sum(1 for line in lines if line.strip()):
        return None
    bare, places = [], []
    place = ""
    for line, match in zip(lines, matches):
        if match:
            place = " / ".join(filter(None, match.groups()))
        bare.append(line[match.end() :] if match else line)
        places.append(place)
    return bare, places


def strip_blobs(text: str) -> str:
    """Replace every encoded file with its type and size. No line is added or removed."""

    def describe(match: re.Match[str]) -> str:
        data = match.group(0)
        encoded = data.rsplit(",", 1)[-1]
        if len(set(encoded[:200])) < 12:
            return data  # A ruler or a row of the same letter.
        kind = match.group(1) or next((k for start, k in _KINDS.items() if encoded.startswith(start)), "Base64")
        return f"[{kind} data, {max(1, len(encoded) * 3 // 4096):,} KB]"

    return _BLOB_RE.sub(describe, text) if len(text) >= _BLOB_CHARS else text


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


def unwrap(input_: ShapeInput) -> ShapeInput | None:
    """Return the text that a JSON envelope carries, or ``None`` when there is no envelope.

    MCP servers answer with ``{"content": "<the text>"}`` or ``{"result": ...}``,
    where every newline and quote is escaped. What else the envelope says goes on
    a line after the text.
    """
    text = input_.text
    if input_.tool not in ("mcp", "bash") or not text.lstrip().startswith(("{", "[")):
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
        return replace(input_, text=json.dumps(value, indent=1, ensure_ascii=False))
    if inner.count("\n") < _MIN_LINES:
        return None
    del holder[path[-1]]
    if len(json.dumps(value)) > min(_ENVELOPE_CHARS, len(inner)):
        return None
    # A file server says which file it is, and that decides how to read it.
    said = dict(_scalars(value))
    named = next((said[key] for key in ("path", "filename", "name") if key in said), None)
    rest = "; ".join(f"{key}={text}" for key, text in said.items() if len(text) <= 200 and "://" not in text)
    # Last, so that the lines of the text keep their own numbers.
    tail = f"\n[{rest}]" if rest and rest != "type=text" else ""
    return replace(input_, text=inner + tail, path=named or input_.path)


def _scalars(value: Any, name: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _scalars(child, key)
    elif isinstance(value, list):
        for child in value:
            yield from _scalars(child, name)
    elif value not in (None, ""):
        yield name, str(value)
