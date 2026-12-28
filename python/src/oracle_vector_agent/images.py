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
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image

logger = logging.getLogger(__name__)

PATCH = 28
# The limits of the standard tier: long edge in pixels, and patches.
MAX_EDGE = 1568
MAX_TOKENS = 1568
# What models with high resolution accept, above which the API itself shrinks.
HIGH_EDGE = 2576
HIGH_TOKENS = 4784
# Share of the fine detail that the smaller picture may lose. Up to here, neither
# Claude nor OCR read less of 40 screenshots; at 0.44, Claude misread digits.
# See docs/FILTERS.md.
MAX_LOSS = 0.15
MIN_REDUCTION = 0.2
_MAX_PIXELS = 40_000_000
# Others, such as 16-bit gray, do not survive a plain conversion.
_MODES = {"1", "L", "LA", "P", "RGB", "RGBA"}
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


def _loss(gray: Image.Image, size: tuple[int, int]) -> float | None:
    """The share of the fine detail that is gone at a smaller size; ``None`` for a picture without any."""
    from PIL import Image, ImageChops, ImageFilter, ImageStat

    restored = gray.resize(size, Image.Resampling.LANCZOS).resize(gray.size, Image.Resampling.BICUBIC)
    lost = ImageStat.Stat(ImageChops.difference(gray, restored)).sum2[0]
    detail = ImageStat.Stat(ImageChops.difference(gray, gray.filter(ImageFilter.GaussianBlur(3)))).sum2[0]
    return lost / detail if detail else None


def fit(data: str, model: str | None) -> Fitted | None:
    """Return a smaller version of a picture, or ``None`` when it should stay as it is."""
    if not takes_high_resolution(model):
        return None
    from PIL import Image, ImageOps

    try:
        picture = Image.open(io.BytesIO(base64.b64decode(data)))
        kind = picture.format
        if math.prod(picture.size) > _MAX_PIXELS or getattr(picture, "is_animated", False) or picture.mode not in _MODES:
            return None
        # A photo may say that it lies on its side.
        picture = ImageOps.exif_transpose(picture)
        width, height = picture.size
        before = tokens(*fitting(width, height, HIGH_EDGE, HIGH_TOKENS))
        size = fitting(width, height)
        after = tokens(*size)
        if after > before * (1 - MIN_REDUCTION):
            return None
        transparent = picture.has_transparency_data
        picture = picture.convert("RGBA" if transparent else "RGB")
        # Black letters on nothing can only be seen on white, and white ones only on black.
        views = [Image.alpha_composite(Image.new("RGBA", picture.size, back), picture) for back in ("white", "black")] if transparent else [picture]
        losses = [loss for view in views if (loss := _loss(view.convert("L"), size)) is not None]
        if not losses or max(losses) > MAX_LOSS:
            return None
        smaller = picture.resize(size, Image.Resampling.LANCZOS)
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
