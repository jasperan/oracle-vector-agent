"""Approximate token counter used by shaping thresholds (chars / 4)."""
from __future__ import annotations


def tokens_for(chars: int) -> int:
    return (chars + 3) // 4


def count_tokens(text: str) -> int:
    return tokens_for(len(text))
