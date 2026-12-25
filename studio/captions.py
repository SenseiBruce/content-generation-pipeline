"""Captions: word-by-word highlighted ASS subtitles (burned in) and a plain SRT.

The ASS file gives the "Shorts" look: a few words at a time, the spoken word
highlighted. The SRT is for editing software, so captions can be restyled there.

``LOOKS`` are the styles to choose from (``--caption-look``). ``STUDIO_CAPTION_FONT``
and ``STUDIO_CAPTION_WORDS`` override the font and words at a time of any look.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from studio.media import MediaError
from studio.models import SceneAudio, WordTiming

HIGHLIGHT = "&H0000E5FF"  # yellow, ASS is &HAABBGGRR
WHITE = "&H00FFFFFF"
GREEN = "&H006EFF3D"
GOLD = "&H0045B8F5"  # ASS colours are blue, green, red


class LookError(MediaError):
    """There is no caption look with that name."""


@dataclass(frozen=True)
class Look:
    """One caption style. Pairs are (vertical, other shapes)."""

    name: str
    label: str  # for the --ui page
    font: str  # one that every Mac has, except the default's; FFmpeg replaces a missing font
    words: Tuple[int, int]  # at a time
    size: Tuple[float, float]  # share of the frame's height
    margin: Tuple[float, float]  # distance from the bottom, share of the height
    uppercase: Optional[bool] = None  # None = only in vertical videos
    highlight: str = HIGHLIGHT  # the spoken word
    pop: int = 100  # its size, percent
    box: bool = False  # one dark box behind the words instead of an outline
    middle: bool = False  # centred in the frame; margin is not used
    fit: bool = True  # shrink a word too long for the frame


LOOKS: Dict[str, Look] = {
    look.name: look
    for look in (
        Look(
            "classic",
            "Classic: capitals, spoken word in yellow",
            "Montserrat ExtraBold",
            (3, 6),
            (0.045, 0.06),
            (0.28, 0.08),
            pop=108,
            fit=False,
        ),
        Look(
            "boxed",
            "Boxed: normal letters in a dark box",
            "Avenir Next",
            (4, 7),
            (0.036, 0.05),
            (0.24, 0.08),
            uppercase=False,
            box=True,
        ),
        Look(
            "punch",
            "Punch: one big word in the middle",
            "Impact",
            (1, 1),
            (0.085, 0.16),
            (0.0, 0.0),
            uppercase=True,
            highlight=WHITE,
            middle=True,
        ),
        Look(
            "bright",
            "Bright: capitals, spoken word large and green",
            "Arial Rounded MT Bold",
            (2, 4),
            (0.05, 0.065),
            (0.36, 0.12),
            uppercase=True,
            highlight=GREEN,
            pop=118,
        ),
        Look(
            "story",
            "Story: a short phrase, spoken word in gold",
            "Montserrat ExtraBold",
            (3, 6),
            (0.047, 0.06),
            (0.22, 0.08),
            uppercase=False,
            highlight=GOLD,
            pop=112,
        ),
        Look(
            "calm",
            "Calm: small plain subtitles near the bottom",
            "Helvetica Neue",
            (6, 10),
            (0.031, 0.042),
            (0.18, 0.06),
            uppercase=False,
            highlight=WHITE,
        ),
    )
}


def pick_look(name: str) -> Look:
    """The look with this name, else the one in ``STUDIO_CAPTION_LOOK``, else classic."""
    name = name or os.getenv("STUDIO_CAPTION_LOOK", "").strip().lower() or "classic"
    if name not in LOOKS:
        raise LookError(f"unknown caption look '{name}'; choose {', '.join(LOOKS)}")
    return LOOKS[name]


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


def _outline(font_size: int) -> int:
    return max(3, font_size // 14)


def _smaller(group: Sequence[WordTiming], font_size: int, pop: int, room: int) -> str:
    """A size override when the longest word wouldn't fit; words are never broken."""
    widest = (
        max(len(w.text) for w in group) * 0.62 * font_size * pop / 100
    )  # wide capitals, on average
    return f"{{\\fs{int(font_size * room / widest)}}}" if widest > room else ""


def build_ass(
    words: Sequence[WordTiming],
    size: Tuple[int, int],
    titles: Sequence[Tuple[float, float, str]] = (),
    max_words: int | None = None,
    uppercase: bool | None = None,
    look: str = "",
) -> str:
    width, height = size
    vertical = height > width
    chosen = pick_look(look)
    shape = 0 if vertical else 1
    max_words = max_words or int(os.getenv("STUDIO_CAPTION_WORDS", str(chosen.words[shape])))
    if uppercase is None:
        uppercase = vertical if chosen.uppercase is None else chosen.uppercase
    font = os.getenv("STUDIO_CAPTION_FONT", chosen.font)
    font_size = int(height * chosen.size[shape])
    margin_v = int(height * chosen.margin[shape])
    title_size = int(height * LOOKS["classic"].size[shape])
    title_size = int(title_size * 0.8)
    # Border 4 draws one box behind the whole line, padded by the shadow size.
    border, outline, shadow = (4, 0, font_size // 4) if chosen.box else (1, _outline(font_size), 2)
    back = "&H40101010" if chosen.box else "&H80000000"
    align = 5 if chosen.middle else 2

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font},{font_size},{WHITE},{WHITE},&H00000000,{back},-1,0,0,0,100,100,0,0,{border},{outline},{shadow},{align},60,60,{margin_v},1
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
            smaller = _smaller(group, font_size, chosen.pop, width - 120) if chosen.fit else ""
            for wj, other in enumerate(group):
                token = _escape(other.text.upper() if uppercase else other.text)
                if wj == wi:
                    on = f"{{\\c{chosen.highlight}&\\fscx{chosen.pop}\\fscy{chosen.pop}}}"
                    off = f"{{\\c{WHITE}&\\fscx100\\fscy100}}"
                    token = f"{on}{token}{off}"
                parts.append(token)
            text = smaller + " ".join(parts)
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
    look: str = "",
) -> None:
    ass_path.write_text(build_ass(words, size, titles, look=look), encoding="utf-8")
    srt_path.write_text(build_srt(words), encoding="utf-8")
