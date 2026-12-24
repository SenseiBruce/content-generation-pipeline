"""Pick a background track by the story's mood from a folder you fill.

``--music`` takes a file, or a folder laid out as::

    music/tense/*.mp3
    music/triumphant/*.mp3
    music/emotional/*.mp3
    music/calm/*.mp3

Only use tracks whose licence covers every place you post.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import List, Optional, Tuple

MOODS = ("tense", "triumphant", "emotional", "calm")
AUDIO_SUFFIXES = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg")

# Whole words only, so "war" doesn't match "warm".
KEYWORDS = {
    "tense": "war crash danger escape trapped storm fire missile attack survive survival "
    "fear alone lost crisis seconds deadly crashed crashes panic collapse collapsed "
    "plunge plunged selloff scam fraud",
    "triumphant": "win wins won victory champion champions trophy final goal record "
    "historic triumph comeback beat glory",
    "emotional": "died death mother father daughter son wife loss grief cried tears "
    "remember sacrifice poor family goodbye",
}


def detect_mood(text: str) -> str:
    """The mood whose words appear most; ``calm`` when none do."""
    words = re.findall(r"[a-z]+", text.lower())
    scores = {
        mood: sum(word in set(keywords.split()) for word in words)
        for mood, keywords in KEYWORDS.items()
    }
    best = max(scores, key=scores.__getitem__)
    return best if scores[best] else "calm"


def _tracks(folder: Path) -> List[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        p
        for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in AUDIO_SUFFIXES and not p.name.startswith(".")
    )


def choose(
    music: Optional[Path], text: str, seed: str = "", mood: str = ""
) -> Tuple[Optional[Path], str]:
    """The track to use and its mood ("" when ``music`` is a single file or unset).

    The same ``seed`` picks the same track on every render. A mood with no tracks
    falls back to ``calm``, then to the files at the top of the folder.
    """
    if music is None:
        return None, ""
    if music.is_file():
        return music, ""
    if not music.is_dir():
        raise ValueError(f"music file or folder not found: {music}")
    wanted = mood or detect_mood(text)
    if wanted not in MOODS:
        raise ValueError(f"unknown mood '{wanted}'; pick one of {', '.join(MOODS)}")
    for name, folder in ((wanted, music / wanted), ("calm", music / "calm"), ("", music)):
        tracks = _tracks(folder)
        if tracks:
            digest = hashlib.sha256(seed.encode("utf-8")).digest()
            return tracks[int.from_bytes(digest[:4], "big") % len(tracks)], name or wanted
    raise ValueError(f"no audio files for mood '{wanted}' in {music}")
