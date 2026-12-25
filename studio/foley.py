"""Sound effects made from scratch, for ``--sfx made``: nothing to download or license.

Each file is named for its sound, so the script's ``SFX:`` lines find it the same
way they find files of your own (``studio/sfx.py``).
"""

from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path
from typing import Callable, Dict, Tuple

RATE = 44100


def _sweep(t: float, high: float, low: float, fade: float) -> float:
    """A drum-like tone that starts at ``high`` Hz and drops towards ``low``."""
    phase = low * t + (high - low) * (1 - math.exp(-20 * t)) / 20
    return math.sin(2 * math.pi * phase) * math.exp(-t / fade)


def _heartbeat(t: float, noise: float) -> float:
    second = _sweep(t - 0.27, 64, 40, 0.08) * 0.75 if t >= 0.27 else 0.0
    return _sweep(t, 70, 42, 0.07) + second


def _kick(t: float, noise: float) -> float:
    return _sweep(t, 128, 38, 0.2) + noise * math.exp(-t / 0.012) * 0.5


def _net(t: float, noise: float) -> float:
    return _sweep(t, 92, 56, 0.12) * 0.7 + noise * math.exp(-t / 0.09) * min(t / 0.02, 1) * 0.35


def _boom(t: float, noise: float) -> float:
    return _sweep(t, 110, 34, 0.45)


def _whoosh(t: float, noise: float) -> float:
    return noise * math.sin(math.pi * min(t / 0.5, 1)) ** 2 * 0.5


SOUNDS: Dict[str, Tuple[Callable[[float, float], float], float, float]] = {
    # name: (the sound, seconds, how soft the noise is: 0 = raw, near 1 = muffled)
    "heartbeat": (_heartbeat, 0.9, 0.0),
    "boot kick": (_kick, 0.9, 0.3),
    "goal net": (_net, 1.0, 0.2),
    "boom impact": (_boom, 1.6, 0.0),
    "whoosh": (_whoosh, 0.5, 0.85),
}


def write(folder: Path) -> Path:
    """Put every sound into ``folder`` (the same files every time) and return it."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, (sound, seconds, soften) in SOUNDS.items():
        out = folder / f"{name}.wav"
        if out.exists():
            continue
        rng = random.Random(name)
        noise = 0.0
        values = []
        for n in range(int(seconds * RATE)):
            noise = soften * noise + (1 - soften) * rng.uniform(-1, 1)
            values.append(sound(n / RATE, noise))
        peak = max(abs(v) for v in values) or 1.0
        data = b"".join(struct.pack("<h", int(v / peak * 0.8 * 32767)) for v in values)
        with wave.open(str(out), "wb") as fh:
            fh.setnchannels(1)
            fh.setsampwidth(2)
            fh.setframerate(RATE)
            fh.writeframes(data)
    return folder
