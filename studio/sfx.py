"""Lay the script's SFX cues from a folder of your own sound files.

Name each file for its sound, such as ``door-slam.wav`` or ``crowd cheer.mp3``.
A cue uses the file whose name shares the most words with it, and plays at the
start of its scene. A cue with no match is left for you to add by hand.

Only use sounds whose licence covers every place you post.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Set

from studio.music import AUDIO_SUFFIXES

IGNORED = {"a", "an", "and", "the", "of", "on", "in", "to", "with", "sfx", "sound", "fx", "audio"}


@dataclass
class Effect:
    path: Path
    start: float
    cue: str


def _words(text: str) -> Set[str]:
    words = set(re.findall(r"[a-z]+", text.lower())) - IGNORED
    # "cheers" and "cheer" should match.
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words}


def library(folder: Path) -> List[Path]:
    if not folder.is_dir():
        raise ValueError(f"sound effects folder not found: {folder}")
    files = sorted(
        p
        for p in folder.rglob("*")
        if p.is_file() and p.suffix.lower() in AUDIO_SUFFIXES and not p.name.startswith(".")
    )
    if not files:
        raise ValueError(f"no audio files in {folder}")
    return files


def match(cue: str, files: Sequence[Path]) -> Optional[Path]:
    wanted = _words(cue)
    # Most shared words wins, then the name with the fewest extra words.
    scored = [
        (len(wanted & _words(p.stem)), -len(_words(p.stem) - wanted), -i, p)
        for i, p in enumerate(files)
    ]
    best = max(scored, default=None)
    return best[3] if best and best[0] else None


def place(
    cues: Sequence[Sequence[str]], starts: Sequence[float], files: Sequence[Path]
) -> List[Effect]:
    """One ``Effect`` per matched cue; ``cues`` and ``starts`` are per scene."""
    placed = []
    for scene_cues, start in zip(cues, starts):
        for cue in scene_cues:
            path = match(cue, files)
            if path:
                placed.append(Effect(path, start, cue))
    return placed
