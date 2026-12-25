"""Estimated token counts, from the length of the text and the model at work.

The sizes were measured in real sessions; see ``docs/TOKENS.md``.
"""
from __future__ import annotations

import math

# Characters per token, by what the model's name contains.
CHARS_PER_TOKEN = {"claude": 2.2, "gpt": 3.4, "deepseek": 3.3}
DEFAULT_CHARS_PER_TOKEN = 4.0


def chars_per_token(model: str | None) -> float:
    name = (model or "").lower()
    return next((size for family, size in CHARS_PER_TOKEN.items() if family in name), DEFAULT_CHARS_PER_TOKEN)


def tokens_for(chars: int, model: str | None = None) -> int:
    return math.ceil(chars / chars_per_token(model))


def count_tokens(text: str, model: str | None = None) -> int:
    return tokens_for(len(text), model)
