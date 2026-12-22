"""Approximate token counter used by shaping thresholds (chars / 4)."""
from __future__ import annotations


def count_tokens(text: str) -> int:
    if not text:
        return 0
    return (len(text) + 3) // 4
