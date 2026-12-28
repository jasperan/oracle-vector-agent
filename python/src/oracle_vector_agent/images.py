"""Make a picture cheaper when the model would read the same in a smaller one.

Claude bills a picture by its size: one token for each patch of 28 by 28 pixels.
Models from 4.7 on accept three times as many patches as the ones before, and a
screenshot of a high-density display uses them to draw every letter with twice
the pixels it needs. Such a picture shrinks to the older limit without losing a
word. One with small text does not, so each picture is measured first.
"""
from __future__ import annotations

import base64
import io
import logging
import math
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

PATCH = 28
# The limits of the standard tier: long edge in pixels, and patches.
MAX_EDGE = 1568
MAX_TOKENS = 1568
# What models with high resolution accept, above which the API itself shrinks.
HIGH_EDGE = 2576
HIGH_TOKENS = 4784
# Share of the fine detail that the smaller picture may lose. Up to here, neither
# Claude nor OCR read less of 60 screenshots; from 0.4 on, Claude misread digits.
# See docs/FILTERS.md.
MAX_LOSS = 0.15
MIN_REDUCTION = 0.2
_MAX_PIXELS = 40_000_000
_VERSION_RE = re.compile(r"claude-[a-z]+-(\d+)(?:-(\d{1,2}))?(?!\d)")


@dataclass
class Fitted:
    """A smaller picture, Base64-encoded, and what both cost."""

    data: str
    mime: str
    width: int
    height: int
    original_width: int
    original_height: int
    in_tokens: int
    out_tokens: int


def takes_high_resolution(model: str | None) -> bool:
    """Whether the model bills pictures above the standard limit. Only documented models count."""
    match = _VERSION_RE.search((model or "").lower())
    return bool(match) and (int(match[1]), int(match[2] or 0)) >= (4, 7)


def tokens(width: int, height: int) -> int:
    return math.ceil(width / PATCH) * math.ceil(height / PATCH)


def fitting(width: int, height: int, edge: int = MAX_EDGE, most: int = MAX_TOKENS) -> tuple[int, int]:
    """The largest size of the same shape within both limits."""
    scale = min(1.0, edge / max(width, height))
    while tokens(size := max(1, round(width * scale)), other := max(1, round(height * scale))) > most:
        scale *= 0.995
    return size, other


def fit(data: str, model: str | None) -> Fitted | None:
    """Return a smaller version of a picture, or ``None`` when it should stay as it is."""
    if not takes_high_resolution(model):
        return None
    from PIL import Image, ImageChops, ImageFilter, ImageStat

    try:
        picture = Image.open(io.BytesIO(base64.b64decode(data)))
        width, height = picture.size
        if width * height > _MAX_PIXELS or getattr(picture, "is_animated", False):
            return None
        before = tokens(*fitting(width, height, HIGH_EDGE, HIGH_TOKENS))
        size = fitting(width, height)
        after = tokens(*size)
        if after > before * (1 - MIN_REDUCTION):
            return None
        kind = picture.format
        gray = picture.convert("L")
        restored = gray.resize(size, Image.Resampling.LANCZOS).resize(gray.size, Image.Resampling.BICUBIC)
        lost = ImageStat.Stat(ImageChops.difference(gray, restored)).sum2[0]
        detail = ImageStat.Stat(ImageChops.difference(gray, gray.filter(ImageFilter.GaussianBlur(3)))).sum2[0]
        if lost > MAX_LOSS * detail:
            return None
        smaller = picture.convert("RGBA" if picture.has_transparency_data else "RGB").resize(size, Image.Resampling.LANCZOS)
        out = io.BytesIO()
        if kind == "JPEG":
            smaller.save(out, "JPEG", quality=90)
        else:
            smaller.save(out, "PNG")
    except (OSError, ValueError, Image.DecompressionBombError):
        logger.warning("could not measure a picture", exc_info=True)
        return None
    return Fitted(
        base64.b64encode(out.getvalue()).decode("ascii"),
        "image/jpeg" if kind == "JPEG" else "image/png",
        *size, width, height, before, after,
    )
