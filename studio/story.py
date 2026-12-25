"""The painted story finish: huge type, a score bar, hit shake, vignette and film grain.

``big_type`` draws the words as a see-through picture. Moving layers place it behind
the person (``studio/layers.py``); ``dress`` puts it on top of any other scene.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFilter

from studio import confetti, haze, sweep, thumbnail, underline
from studio.media import probe_duration, run_ffmpeg, short_hash

FINISHES = ("", "painted")
GOLD = (245, 184, 65, 255)
# The type fades in and settles from slightly above.
POP_IN = "format=rgba,fade=t=in:st=0:d=0.2:alpha=1"
DROP = "x=0:y='-H*0.02*max(0,1-t/0.25)'"
_GRADE = "eq=contrast=1.04:saturation=1.05,vignette=PI/5,noise=alls=7:allf=t"


class FinishError(ValueError):
    """There is no finish with that name."""


def check_finish(finish: str) -> None:
    if finish not in FINISHES:
        raise FinishError(f"unknown finish '{finish}'; choose painted, or leave it empty")


def big_type(text: str, size: Tuple[int, int], out_dir: Path) -> Path:
    """``text`` across the upper part of a see-through frame."""
    out = out_dir / f"big_{short_hash('big', text, *size)}.png"
    if out.exists():
        return out
    width, height = size
    words = " ".join(text.split()).upper()
    font_size = int(height * 0.24)
    font = thumbnail.load_font(font_size)
    while font.getlength(words) > width * 0.86 and font_size > 24:
        font_size = int(font_size * 0.92)
        font = thumbnail.load_font(font_size)
    at = (width / 2, height * 0.2)
    shadow = Image.new("RGBA", size)
    ImageDraw.Draw(shadow).text(at, words, font=font, fill=(0, 0, 0, 190), anchor="mm")
    page = shadow.filter(ImageFilter.GaussianBlur(height / 90))
    ImageDraw.Draw(page).text(at, words, font=font, fill=GOLD, anchor="mm")
    out_dir.mkdir(parents=True, exist_ok=True)
    page.save(out)
    return out


def _format_clock(text: str) -> str:
    cleaned = " ".join(text.split()).rstrip("'’").upper()
    return f"{cleaned}'" if cleaned else ""


def score_bar(text: str, size: Tuple[int, int], out_dir: Path, clock: str = "") -> Path:
    """A small dark bar near the top with the score and optional match clock."""
    words = " ".join(text.split()).upper()
    minute = _format_clock(clock)
    if not minute:
        out = out_dir / f"score_{short_hash('score', text, *size)}.png"
    else:
        out = out_dir / f"score_{short_hash('score', text, minute, *size)}.png"
    if out.exists():
        return out
    width, height = size
    font_size = int(height * 0.024)
    font = thumbnail.load_font(font_size)
    fill, ink = (10, 14, 22, 200), (246, 243, 235, 255)
    page = Image.new("RGBA", size)
    draw = ImageDraw.Draw(page)
    middle = height * 0.07
    if not minute or not words:
        label = words or minute
        while font.getlength(label) > width * 0.8 and font_size > 12:
            font_size = int(font_size * 0.92)
            font = thumbnail.load_font(font_size)
        pad = font_size * 0.8
        half = font.getlength(label) / 2 + pad
        box = (width / 2 - half, middle - pad, width / 2 + half, middle + pad)
        draw.rounded_rectangle(box, radius=pad / 2, fill=fill)
        draw.text((width / 2, middle), label, font=font, fill=ink, anchor="mm")
    else:
        margin = width * 0.03
        while font.getlength(words) > width * 0.8 and font_size > 12:
            font_size = int(font_size * 0.92)
            font = thumbnail.load_font(font_size)
        pad, gap = font_size * 0.8, font_size * 0.4
        score_w = font.getlength(words) + 2 * pad
        clock_w = font.getlength(minute) + 2 * pad
        pair_w = score_w + gap + clock_w
        while pair_w > width - 2 * margin and font_size > 12:
            font_size = int(font_size * 0.92)
            font = thumbnail.load_font(font_size)
            pad, gap = font_size * 0.8, font_size * 0.4
            score_w = font.getlength(words) + 2 * pad
            clock_w = font.getlength(minute) + 2 * pad
            pair_w = score_w + gap + clock_w
        left = min(width / 2 - score_w / 2, width - margin - pair_w)
        score_box = (left, middle - pad, left + score_w, middle + pad)
        clock_left = left + score_w + gap
        clock_box = (clock_left, middle - pad, clock_left + clock_w, middle + pad)
        draw.rounded_rectangle(score_box, radius=pad / 2, fill=fill)
        draw.text((left + score_w / 2, middle), words, font=font, fill=ink, anchor="mm")
        draw.rounded_rectangle(clock_box, radius=pad / 2, fill=fill)
        draw.text((clock_left + clock_w / 2, middle), minute, font=font, fill=ink, anchor="mm")
    out_dir.mkdir(parents=True, exist_ok=True)
    page.save(out)
    return out


def scores(lines: Sequence[str]) -> List[str]:
    """The score showing in each scene: it stays until changed, and ``off`` takes it down."""
    showing, out = "", []
    for line in lines:
        if line.strip():
            showing = "" if line.strip().lower() == "off" else line.strip()
        out.append(showing)
    return out


def clocks(lines: Sequence[str]) -> List[str]:
    """The match clock in each scene: it stays until changed, and ``off`` takes it down."""
    return scores(lines)


def _hit(size: Tuple[int, int]) -> str:
    """A short shake and warm flash as the big type lands."""
    w, h = size
    amp = max(w // 90, 2)
    return (
        f"scale={w + 4 * amp}:{h + 4 * amp},"
        f"crop={w}:{h}:x='{2 * amp}+{amp}*sin(71*t)*exp(-t/0.13)':"
        f"y='{2 * amp}+{amp}*cos(83*t)*exp(-t/0.13)',"
        "eq=brightness='0.22*exp(-t/0.09)':eval=frame,"
    )


def dress(
    clip: Path,
    text: str,
    finish: str,
    size: Tuple[int, int],
    out_dir: Path,
    hit: bool = False,
    score: str = "",
    paper: str = "",
    falling: float = 0.0,
    smoke: str = "",
    drifting: float = 0.0,
    clock: str = "",
    light: str = "",
    chalk: str = "",
) -> Path:
    """``clip`` with its words, score and finish; unchanged if there are none.

    ``text`` is big type still to be put on top; ``hit`` shakes and flashes a painted
    scene that has big type, whether it is already in the clip or not. ``paper`` is
    confetti ("on" or its colours), which has been ``falling`` for that many seconds.
    ``smoke`` is haze, the same way, which has been ``drifting``; the words stay in front of it.
    ``clock`` is the match minute shown beside the score bar, or centred on its own.
    ``light`` is a diagonal light sweep passing over the picture and haze once.
    ``chalk`` is a hand-drawn chalk underline drawn left to right under ``text``.
    """
    if not (text or finish or score or clock or paper or smoke or light):
        return clip
    out = clip.with_name(f"{clip.stem}_dressed.mp4")
    grade = _GRADE if finish == "painted" else "null"
    if finish == "painted" and hit:
        grade = _hit(size) + grade
    inputs = ["-i", str(clip)]
    steps = [f"[0:v]{grade}[v0]"]
    over = []
    duration = probe_duration(clip) if (light or (chalk and text) or paper) else 0.0
    if smoke:
        over.append((haze.picture(size, smoke, out_dir), "format=rgba", haze.drift(drifting)))
    if light:
        over.append((sweep.picture(size, light, out_dir), "format=rgba", sweep.glide(duration)))
    if text:
        over.append((big_type(text, size, out_dir), POP_IN, DROP))
    if chalk and text:
        over.append(
            (
                underline.picture(text, size, chalk, out_dir),
                underline.reveal(duration),
                underline.where(text, size, duration),
            )
        )
    if score or clock:
        over.append((score_bar(score, size, out_dir, clock=clock), "format=rgba", "x=0:y=0"))
    for i, (picture, prepare, where) in enumerate(over, 1):
        inputs += ["-loop", "1", "-framerate", "30", "-i", str(picture)]
        steps.append(f"[{i}:v]{prepare}[t{i}];[v{i - 1}][t{i}]overlay={where}:shortest=1[v{i}]")
    if paper:
        film = clip.with_name(f"{clip.stem}_confetti.mov")
        inputs += ["-i", str(confetti.film(size, duration, paper, film, falling))]
        steps.append(f"[v{len(over)}][{len(over) + 1}:v]overlay=shortest=0:eof_action=pass[paper]")
    last = "paper" if paper else f"v{len(over)}"
    steps.append(f"[{last}]setsar=1,format=yuv420p[v]")
    run_ffmpeg(
        [*inputs, "-filter_complex", ";".join(steps), "-map", "[v]", "-an"]
        + ["-c:v", "libx264", "-preset", "medium", "-crf", "19", str(out)]
    )
    if paper:
        film.unlink()  # large, and quick to draw again
    return out
