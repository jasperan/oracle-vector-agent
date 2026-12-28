"""Read listings that terminals print, such as ``git log`` and ``docker ps``, as tables."""
from __future__ import annotations

import re
from email.utils import parsedate_to_datetime

from .structured import Table

_COMMIT_RE = re.compile(r"^commit ([0-9a-f]{7,40})(?: \((.+)\))?$")
_STAT_RE = re.compile(r"^ (\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?$")
_FILE_RE = re.compile(r"^ (\S.*?) +\| +(?:\d+|Bin)\b")
_CHANGED_RE = re.compile(r"^ (\S.*?) +\| +(\d+|Bin.*?)(?: \+*-*)?$")
MIN_COMMITS = 3
_HEADER_RE = re.compile(r"[A-Z][A-Z0-9 ()/%_-]*[A-Z0-9)%]$")
MIN_LISTED = 6


def _day(date: str) -> str:
    try:
        # `Thu Nov 19 01:21:56 2026 -0800`: the day is what a reader looks for.
        _, month, day, clock, year, zone = date.split()
        return parsedate_to_datetime(f"{day} {month} {year} {clock} {zone}").date().isoformat()
    except ValueError:
        return date


def parse_log(lines: list[str]) -> Table | None:
    """Read the default format of ``git log``, with or without ``--stat``."""
    starts = [index for index, line in enumerate(lines) if _COMMIT_RE.match(line)]
    if len(starts) < MIN_COMMITS or any(line.strip() for line in lines[: starts[0]]):
        return None
    rows: list[dict[str, str]] = []
    places: list[tuple[int, int]] = []
    for start, end in zip(starts, [*starts[1:], len(lines)]):
        commit, refs = _COMMIT_RE.match(lines[start]).groups()  # type: ignore[union-attr]
        row = {"commit": commit[:8], "date": "", "author": "", "subject": "", "refs": refs or ""}
        message: list[str] = []
        files: list[str] = []
        for line in lines[start + 1 : end]:
            if line.startswith("Author:"):
                row["author"] = re.sub(r"\s*<.*>$", "", line[7:]).strip()
            elif line.startswith("Date:"):
                row["date"] = _day(line[5:].strip())
            elif line.startswith("    "):
                message.append(line.strip())
            elif match := _STAT_RE.match(line):
                row["changed"] = f"{match[1]} file{'s' * (match[1] != '1')}, +{match[2] or 0} -{match[3] or 0}"
            elif match := _FILE_RE.match(line):
                files.append(match[1])
            elif line.strip() and not re.match(r"^(?:Merge|\w+Date|Commit|Notes.*): ?", line):
                return None  # A patch or a format of its own.
        said = [line for line in message if line]
        if not said:
            return None
        row["subject"] = said[0]
        row["message"] = " ".join(said[1:])
        row["files"] = ", ".join(files)
        rows.append(row)
        last = next(i for i in range(end - 1, start - 1, -1) if lines[i].strip())
        places.append((start + 1, last + 1))
    return Table(rows, places, "commits")


def parse_stat(lines: list[str]) -> Table | None:
    """Read ``git diff --stat``. The largest changes matter most; the bars repeat the numbers."""
    filled = [(index, line) for index, line in enumerate(lines) if line.strip()]
    if len(filled) <= MIN_LISTED or not _STAT_RE.match(filled[-1][1]):
        return None
    rows: list[dict[str, str]] = []
    changed: list[int] = []
    for _, line in filled[:-1]:
        match = _CHANGED_RE.match(line)
        if not match:
            return None
        rows.append({"file": match[1], "changed": match[2]})
        changed.append(int(match[2]) if match[2].isdigit() else 0)
    most = max(*changed, 1)
    places = [(index + 1, index + 1) for index, _ in filled[:-1]]
    return Table(rows, places, "files", [count / most for count in changed], filled[-1][1].strip())


def parse_columns(lines: list[str]) -> Table | None:
    """Read a table with a header in capitals and aligned columns, as docker and kubectl print it."""
    end = max((i + 1 for i, line in enumerate(lines) if line.strip()), default=0)
    if end <= MIN_LISTED or not lines[0]:
        return None
    titles = [(match.group(0), match.start()) for match in re.finditer(r"\S+(?: \S+)*", lines[0])]
    if len(titles) < 3 or not all(_HEADER_RE.match(title) for title, _ in titles):
        return None
    starts = [start for _, start in titles]
    rows = []
    for line in lines[1:end]:
        # A cell that runs into the next column would be read wrong.
        if not line.strip() or any(len(line) > at and line[at - 1] != " " for at in starts[1:]):
            return None
        cells = [line[a:b].strip() for a, b in zip(starts, [*starts[1:], None])]
        rows.append(dict(zip((title for title, _ in titles), cells)))
    return Table(rows, [(number, number) for number in range(2, end + 1)])
