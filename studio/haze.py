"""Coloured haze drifting over a scene: ``Haze: on`` in a script, or its colours.

Soft glowing smoke, thick at the bottom and gone at the top, so faces, the score and
the big type stay clear. One wide picture, slowly pushed sideways behind the words.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import List, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from studio.confetti import Colour, colours
from studio.media import short_hash

USUAL: List[Colour] = [(245, 184, 65)]  # warm gold, like floodlights in smoke
WIDER = 1.6  # the picture's width against the frame's: the rest is room to drift
STRENGTH = 0.55  # how much of the scene the thickest smoke may hide
SMALL = 6  # drawn this many times smaller; it is all blur, so nothing is lost


def picture(size: Tuple[int, int], named: str, out_dir: Path) -> Path:
    """The see-through smoke, wider than the frame."""
    palette = colours(named, USUAL)
    out = out_dir / f"haze_{short_hash('haze', str(palette), *size)}.png"
    if out.exists():
        return out
    whole = (int(size[0] * WIDER) // 2 * 2, size[1])
    width, height = whole[0] // SMALL, whole[1] // SMALL
    dice = random.Random(5)
    tint = Image.new("RGB", (width, height), palette[0])
    thick = Image.new("L", (width, height), 90)  # a thin veil, so no hole shows between puffs
    paint = ImageDraw.Draw(tint)
    for i in range(46):
        x, y = dice.random() * width, height * (1.05 - 0.75 * dice.random() ** 1.6)
        rx, ry = width * (0.06 + 0.12 * dice.random()), height * (0.03 + 0.06 * dice.random())
        box = (x - rx, y - ry, x + rx, y + ry)
        paint.ellipse(box, fill=palette[i % len(palette)])
        puff = Image.new("L", (width, height))
        ImageDraw.Draw(puff).ellipse(box, fill=50 + int(70 * dice.random()))
        thick = ImageChops.screen(thick, puff)
    thick = thick.filter(ImageFilter.GaussianBlur(height / 45))
    # Clear at the top, where the score and the big type are, thick at the bottom.
    fade = Image.linear_gradient("L").resize((width, height))
    thick = ImageChops.multiply(thick, fade).point(lambda v: int(v * STRENGTH))
    page = tint.filter(ImageFilter.GaussianBlur(height / 20)).convert("RGBA")
    page.putalpha(thick)
    out_dir.mkdir(parents=True, exist_ok=True)
    page.resize(whole, Image.Resampling.BICUBIC).save(out)
    return out


def drift(since: float) -> str:
    """Where to lay it, for ``overlay``. ``since``: how long it has been drifting already."""
    return f"x='(W-w)*(0.5+0.5*sin(0.35*(t+{since:.3f})))':y=0"
