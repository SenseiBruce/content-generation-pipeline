"""Captions: word-by-word highlighted ASS subtitles (burned in) and a plain SRT.

The ASS file gives the "Shorts" look: a few words at a time, the spoken word
highlighted. The SRT is for editing software, so captions can be restyled there.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import List, Sequence, Tuple

from studio.models import SceneAudio, WordTiming

HIGHLIGHT = "&H0000E5FF"  # yellow, ASS is &HAABBGGRR
WHITE = "&H00FFFFFF"


def _fmt_ass(t: float) -> str:
    t = max(t, 0.0)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _fmt_srt(t: float) -> str:
    t = max(t, 0.0)
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _escape(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def group_words(words: Sequence[WordTiming], max_words: int) -> List[List[WordTiming]]:
    """Split into short groups, breaking early after punctuation."""
    groups: List[List[WordTiming]] = []
    current: List[WordTiming] = []
    for w in words:
        current.append(w)
        if len(current) >= max_words or re.search(r"[.!?,;:—]$", w.text):
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return groups


def absolute_words(audios: Sequence[SceneAudio], starts: Sequence[float]) -> List[WordTiming]:
    out: List[WordTiming] = []
    for audio, start in zip(audios, starts):
        for w in audio.words:
            out.append(WordTiming(text=w.text, start=start + w.start, end=start + w.end))
    return out


def build_ass(
    words: Sequence[WordTiming],
    size: Tuple[int, int],
    titles: Sequence[Tuple[float, float, str]] = (),
    max_words: int | None = None,
    uppercase: bool | None = None,
) -> str:
    width, height = size
    vertical = height > width
    max_words = max_words or int(os.getenv("STUDIO_CAPTION_WORDS", "3" if vertical else "6"))
    if uppercase is None:
        uppercase = vertical
    font = os.getenv("STUDIO_CAPTION_FONT", "Montserrat ExtraBold")
    font_size = int(height * (0.045 if vertical else 0.06))
    margin_v = int(height * (0.28 if vertical else 0.08))
    title_size = int(font_size * 0.8)

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font},{font_size},{WHITE},{WHITE},&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{max(3, font_size // 14)},2,2,60,60,{margin_v},1
Style: Title,{font},{title_size},{WHITE},{WHITE},&H00000000,&HA0000000,-1,0,0,0,100,100,0,0,3,12,0,8,60,60,{int(height * 0.08)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines: List[str] = []
    for start, end, text in titles:
        if text.strip():
            body = _escape(text.upper() if uppercase else text)
            lines.append(f"Dialogue: 1,{_fmt_ass(start)},{_fmt_ass(end)},Title,,0,0,0,,{body}")

    groups = group_words(words, max_words)
    for gi, group in enumerate(groups):
        next_start = groups[gi + 1][0].start if gi + 1 < len(groups) else None
        group_end = group[-1].end + 0.3
        if next_start is not None:
            group_end = min(group_end, next_start)
        for wi, word in enumerate(group):
            start = word.start
            end = group[wi + 1].start if wi + 1 < len(group) else group_end
            if end <= start:
                end = start + 0.05
            parts = []
            for wj, other in enumerate(group):
                token = _escape(other.text.upper() if uppercase else other.text)
                if wj == wi:
                    on = f"{{\\c{HIGHLIGHT}&\\fscx108\\fscy108}}"
                    off = f"{{\\c{WHITE}&\\fscx100\\fscy100}}"
                    token = f"{on}{token}{off}"
                parts.append(token)
            text = " ".join(parts)
            lines.append(f"Dialogue: 0,{_fmt_ass(start)},{_fmt_ass(end)},Caption,,0,0,0,,{text}")
    return header + "\n".join(lines) + "\n"


def build_srt(words: Sequence[WordTiming], max_words: int = 8) -> str:
    blocks: List[str] = []
    for i, group in enumerate(group_words(words, max_words), start=1):
        text = " ".join(w.text for w in group)
        blocks.append(f"{i}\n{_fmt_srt(group[0].start)} --> {_fmt_srt(group[-1].end)}\n{text}\n")
    return "\n".join(blocks)


def write_captions(
    words: Sequence[WordTiming],
    size: Tuple[int, int],
    titles: Sequence[Tuple[float, float, str]],
    ass_path: Path,
    srt_path: Path,
) -> None:
    ass_path.write_text(build_ass(words, size, titles), encoding="utf-8")
    srt_path.write_text(build_srt(words), encoding="utf-8")
