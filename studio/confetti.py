"""Falling confetti over a scene: ``Confetti: on`` in a script, or its colours.

Little paper rectangles that turn and sway as they fall, drawn with Pillow into a
see-through film that ``studio/story.py`` lays over the clip, under the captions.
"""

from __future__ import annotations

import math
import random
import subprocess
from pathlib import Path
from typing import List, Sequence, Tuple

from PIL import Image, ImageColor, ImageDraw

from studio.media import MediaError, ffmpeg_bin

FPS = 30
PIECES = 190
Colour = Tuple[int, int, int]
USUAL: List[Colour] = [(245, 184, 65), (246, 243, 235), (117, 170, 219)]  # gold, ivory, sky


def colours(text: str, usual: Sequence[Colour] = USUAL) -> List[Colour]:
    """The colours named in ``text`` ("skyblue, white, #F5B841"); the usual ones if none are."""
    found: List[Colour] = []
    for word in text.replace(",", " ").split():
        try:
            rgb = ImageColor.getrgb(word)
        except ValueError:
            continue
        found.append((rgb[0], rgb[1], rgb[2]))
    return found or list(usual)


def _frame(size: Tuple[int, int], t: float, palette: Sequence[Colour]) -> Image.Image:
    width, height = size
    scale = height / 1920
    page = Image.new("RGBA", size)
    draw = ImageDraw.Draw(page)
    dice = random.Random(12)  # the same pieces in every frame
    for _ in range(PIECES):
        x, y, speed, phase, pick, big = (dice.random() for _ in range(6))
        half = (5 + 11 * big**3) * scale
        # The first pieces are already at the top edge, the last ones arrive later.
        cy = (-20 - y * 1500 + t * (330 + 300 * speed + 200 * big)) * scale
        if not -40 * scale < cy < height + 40 * scale:
            continue
        cx = x * width + 40 * scale * math.sin(t * 1.7 + phase * 9)
        # Turning over makes a piece look thin, then wide again.
        thin = half * abs(math.sin(t * 5 * speed + phase * 6)) + scale
        turn = math.radians(t * 200 * (speed + 0.3) + phase * 360)
        cos, sin = math.cos(turn), math.sin(turn)
        corners = [
            (cx + a * cos - b * sin, cy + a * sin + b * cos)
            for a, b in ((-half, -thin), (half, -thin), (half, thin), (-half, thin))
        ]
        draw.polygon(corners, fill=(*palette[int(pick * len(palette))], 255))
    return page


def film(size: Tuple[int, int], seconds: float, named: str, out: Path, since: float = 0.0) -> Path:
    """A see-through film of confetti. ``since``: how long it has been falling already."""
    palette = colours(named)
    command = [ffmpeg_bin(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba"]
    command += ["-s", f"{size[0]}x{size[1]}", "-r", str(FPS), "-i", "-"]
    command += ["-c:v", "qtrle", "-pix_fmt", "argb", str(out)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE) as made:
        assert made.stdin is not None and made.stderr is not None
        try:
            for i in range(math.ceil(seconds * FPS) + 1):
                made.stdin.write(_frame(size, since + i / FPS, palette).tobytes())
            made.stdin.close()
        except BrokenPipeError:
            pass  # ffmpeg says why below
        why = made.stderr.read().decode(errors="replace").strip()
        if made.wait() != 0:
            raise MediaError(f"confetti could not be drawn: {why[-300:]}")
    return out
