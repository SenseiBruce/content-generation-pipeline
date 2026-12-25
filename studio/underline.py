"""Chalk underline under a scene's big type: ``Underline: on`` in a script, or its colour.

One rough, hand-drawn chalk stroke drawn left to right just after the big type lands,
then held until the scene ends. One cached picture, revealed by ffmpeg.
"""

from __future__ import annotations

import hashlib
import math
import random
from pathlib import Path
from typing import List, Tuple

from PIL import Image, ImageDraw

from studio import thumbnail
from studio.confetti import Colour, colours
from studio.media import short_hash

USUAL: List[Colour] = [(246, 243, 235)]  # chalk white
START = 0.3  # seconds into the scene, just after POP_IN (0.2s) and DROP (0.25s) land
DURATION = 0.4  # seconds to draw left to right


def _words(text: str) -> str:
    return " ".join(text.split()).upper()


def _seed(words: str) -> int:
    digest = hashlib.sha256(words.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def timing(clip_duration: float) -> Tuple[float, float]:
    """Start time and draw duration for an underline on a clip of ``clip_duration`` seconds."""
    if clip_duration <= START:
        return 0.0, max(clip_duration * 0.6, 0.05)
    end = min(START + DURATION, max(clip_duration - 0.05, START + 0.05))
    return START, max(end - START, 0.05)


def layout(text: str, size: Tuple[int, int]) -> Tuple[int, int, int, int]:
    """Frame box ``(x0, y0, x1, y1)`` for the chalk underline under ``text``."""
    width, height = size
    words = _words(text)
    font_size = int(height * 0.24)
    font = thumbnail.load_font(font_size)
    while font.getlength(words) > width * 0.86 and font_size > 24:
        font_size = int(font_size * 0.92)
        font = thumbnail.load_font(font_size)
    at = (width / 2, height * 0.2)
    dummy = Image.new("RGBA", (1, 1))
    left, _top, right, bottom = ImageDraw.Draw(dummy).textbbox(at, words, font=font, anchor="mm")
    thickness = max(4, int(round(height * 0.0085)))
    gap = max(4, int(round(height * 0.012)))
    wave = max(2, int(round(thickness * 0.45)))
    strip_h = max(12, int(round(thickness * 2.4 + wave * 2 + 4)))
    margin_x = max(2, int(round(width * 0.02)))
    pad_x = max(2, int(round((right - left) * 0.015)))
    x0 = max(margin_x, int(math.floor(left - pad_x)))
    x1 = min(width - margin_x, int(math.ceil(right + pad_x)))
    if x1 <= x0 + 4:
        x0 = max(margin_x, width // 2 - 4)
        x1 = min(width - margin_x, x0 + 8)
    y0 = int(math.ceil(bottom)) + gap
    y0 = min(y0, max(0, height - strip_h - 2))
    return x0, y0, x1, y0 + strip_h


def picture(text: str, size: Tuple[int, int], named: str, out_dir: Path) -> Path:
    """The cached see-through chalk underline strip for ``text``."""
    words = _words(text)
    palette = colours(named, USUAL)
    colour = palette[0]
    out = out_dir / f"underline_{short_hash('underline', words, str(colour), *size)}.png"
    if out.exists():
        return out
    x0, y0, x1, y1 = layout(text, size)
    strip_w = max(8, x1 - x0)
    strip_h = max(8, y1 - y0)
    _width, height = size
    thickness = max(4.0, height * 0.0085)
    wave_amp = max(1.5, thickness * 0.35)

    rng = random.Random(_seed(words))
    phase1 = rng.uniform(0.0, math.tau)
    phase2 = rng.uniform(0.0, math.tau)
    freq1 = rng.uniform(1.8, 3.2)
    freq2 = rng.uniform(4.5, 7.5)
    bow = rng.uniform(-0.25, 0.25) * wave_amp
    t_phase1 = rng.uniform(0.0, math.tau)
    t_phase2 = rng.uniform(0.0, math.tau)
    t_freq1 = rng.uniform(2.0, 4.0)
    t_freq2 = rng.uniform(5.0, 9.0)

    mid_y = strip_h / 2.0
    denom = max(strip_w - 1, 1)
    alpha_bytes = bytearray(strip_w * strip_h)

    for x in range(strip_w):
        u = x / denom
        cy = (
            mid_y
            + wave_amp
            * (
                0.65 * math.sin(u * math.tau * freq1 + phase1)
                + 0.35 * math.sin(u * math.tau * freq2 + phase2)
            )
            + bow * (1.0 - (2.0 * u - 1.0) ** 2)
        )
        taper = 0.65 + 0.35 * (max(math.sin(math.pi * u), 0.0) ** 0.35)
        vary = (
            1.0
            + 0.22 * math.sin(u * math.tau * t_freq1 + t_phase1)
            + 0.12 * math.sin(u * math.tau * t_freq2 + t_phase2)
        )
        half = max(1.5, thickness * 0.5 * taper * vary)
        y_start = max(1, int(math.floor(cy - half * 1.5 - 1)))
        y_end = min(strip_h - 1, int(math.ceil(cy + half * 1.5 + 1)))
        for y in range(y_start, y_end):
            dist = abs(y - cy)
            noise = rng.random()
            if dist <= half * 0.65:
                val = 235 if noise > 0.14 else int(130 + 90 * noise / 0.14)
            elif dist <= half * 1.15:
                edge = 1.0 - (dist - half * 0.65) / (half * 0.5)
                val = int(235 * edge * (0.35 + 0.65 * noise)) if noise > 0.28 * (1.0 - edge) else 0
            elif dist <= half * 1.5 and noise > 0.92:
                val = int(110 + 100 * rng.random())
            else:
                val = 0
            alpha_bytes[y * strip_w + x] = max(0, min(255, val))

    alpha = Image.frombytes("L", (strip_w, strip_h), bytes(alpha_bytes))
    page = Image.new("RGBA", (strip_w, strip_h), (*colour, 255))
    page.putalpha(alpha)
    out_dir.mkdir(parents=True, exist_ok=True)
    page.save(out)
    return out


def reveal(clip_duration: float) -> str:
    """ffmpeg filter preparing the PNG so it draws itself left to right, then stays."""
    start, span = timing(clip_duration)
    return (
        "format=rgba,"
        "geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':"
        f"a='alpha(X,Y)*lte(X,W*clip((T-{start:.3f})/{span:.3f},0,1))'"
    )


def where(text: str, size: Tuple[int, int], clip_duration: float) -> str:
    """Where to lay it, for ``overlay``: hidden before it starts, then stays on screen."""
    start, _ = timing(clip_duration)
    x0, y0, _x1, _y1 = layout(text, size)
    return f"x={x0}:y={y0}:enable='gte(t,{start:.3f})'"
