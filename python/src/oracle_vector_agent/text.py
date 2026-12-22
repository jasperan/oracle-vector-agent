"""Artifact references: ``local://<id>.log`` with an optional line range."""
from __future__ import annotations

import re

_REF_RE = re.compile(r"local://(\d+)\.log(?::(?:raw:)?(\d+)(?:-(\d+))?)?", re.IGNORECASE)


def artifact_ref(identifier: int) -> str:
    """Return a fixed-width reference so shaped output size is stable."""
    return f"local://{identifier:06d}.log"


def parse_artifact_ref(ref: str) -> tuple[int, int | None, int | None]:
    """Return ``(id, start, end)``; lines are 1-based and inclusive.

    A single line number selects from that line on.
    """
    match = _REF_RE.fullmatch(ref.strip())
    if match is None:
        raise ValueError(f"invalid artifact reference: {ref!r}")
    start, end = match.group(2), match.group(3)
    return int(match.group(1)), int(start) if start else None, int(end) if end else None
