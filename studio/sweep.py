"""Diagonal light sweep passing over a scene: ``Sweep: on`` in a script, or its colour.

One soft band of light glides left to right across the picture and haze once, behind
the big type, score, clock, confetti and captions. One cached picture, moved by ffmpeg.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import List, Tuple

from PIL import Image

from studio.confetti import Colour, colours
from studio.media import short_hash

USUAL: List[Colour] = [(255, 248, 232)]  # warm white, like stadium light
START = 0.3  # seconds into the scene before the sweep begins
DURATION = 1.2  # seconds for the band to glide across
STRENGTH = 0.35  # at most ~35% strength, so faces stay clear
SMALL = 4  # drawn smaller; the band is all soft falloff, so nothing is lost


def timing(clip_duration: float) -> Tuple[float, float]:
    """Start time and duration for a sweep on a clip of ``clip_duration`` seconds."""
    if clip_duration <= START:
        return 0.0, max(clip_duration * 0.8, 0.05)
    end = min(START + DURATION, max(clip_duration - 0.05, START + 0.05))
    return START, max(end - START, 0.05)


def picture(size: Tuple[int, int], named: str, out_dir: Path) -> Path:
    """The see-through diagonal light band, soft on every edge."""
    palette = colours(named, USUAL)
    colour = palette[0]
    out = out_dir / f"sweep_{short_hash('sweep', str(colour), *size)}.png"
    if out.exists():
        return out
    width, height = size
    slant = height * 0.22
    band_w = width * 0.30
    png_w = max(8, int(slant + band_w) // 2 * 2)
    w = max(8, png_w // SMALL)
    h = max(8, height // SMALL)
    scale_x = w / png_w
    slant_s = slant * scale_x
    half_w = max(1.0, (band_w * scale_x) / 2.0)
    denom = max(h - 1, 1)
    peak = 255.0 * STRENGTH
    alpha_bytes = bytearray(w * h)
    idx = 0
    for y in range(h):
        cx = w * 0.5 + (0.5 - y / denom) * slant_s
        for x in range(w):
            u = (x - cx) / half_w
            if -1.0 < u < 1.0:
                val = 0.5 * (1.0 + math.cos(math.pi * u))
                alpha_bytes[idx] = int(peak * (val**1.5))
            idx += 1
    alpha = Image.frombytes("L", (w, h), bytes(alpha_bytes))
    page = Image.new("RGBA", (w, h), (*colour, 255))
    page.putalpha(alpha)
    out_dir.mkdir(parents=True, exist_ok=True)
    page.resize((png_w, height), Image.Resampling.BICUBIC).save(out)
    return out


def glide(clip_duration: float) -> str:
    """Where to lay it, for ``overlay``: glides left to right once, hidden before and after."""
    start, span = timing(clip_duration)
    end = start + span
    return f"x='-w+(W+w)*(t-{start:.3f})/{span:.3f}':y=0:enable='between(t,{start:.3f},{end:.3f})'"
