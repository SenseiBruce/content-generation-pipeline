"""Is a finished video fit to post? (``make_video.py --ready <video>``).

Watches the whole file once with FFmpeg and lists what a viewer or the app would
trip on: black or frozen picture, silence, sound that is too quiet or distorts, the
wrong shape, too long for a Short, a format iPhones refuse. It works on any video,
not only ones made here, and changes nothing.

It can't judge the story, the facts or whether a picture looks right.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from studio.media import MediaError, ffmpeg_bin, ffprobe_bin

MAX_SECONDS = 180  # Shorts stop at 3 minutes; Instagram shows longer reels to followers only
SONG_SECONDS = 60  # YouTube blocks a longer Short that has a copyright claim on it
LOUDNESS = (-17.0, -11.0)  # both apps play at about -14 LUFS
PEAK = -0.5  # dBTP; above this the app's own squeeze can crackle
BLACK, FROZEN, SILENT = 0.4, 3.0, 2.0  # seconds that count as a fault

Span = Tuple[float, float]


@dataclass
class Report:
    video: Path
    facts: str = ""
    problems: List[str] = field(default_factory=list)  # fix before posting
    notes: List[str] = field(default_factory=list)  # worth knowing

    @property
    def ok(self) -> bool:
        return not self.problems


def _probe(video: Path) -> Dict[str, Any]:
    cmd = [ffprobe_bin(), "-v", "error", "-show_streams", "-show_format", "-of", "json"]
    try:
        found = subprocess.run([*cmd, str(video)], capture_output=True, text=True, check=True)
        info: Dict[str, Any] = json.loads(found.stdout)
        float(info["format"]["duration"])
    except (subprocess.CalledProcessError, OSError, KeyError, ValueError) as exc:
        raise MediaError(f"{video} is not a video FFmpeg can read") from exc
    return info


def _stream(info: Dict[str, Any], kind: str) -> Optional[Dict[str, Any]]:
    for s in info["streams"]:
        if s.get("codec_type") == kind and not s.get("disposition", {}).get("attached_pic"):
            return dict(s)
    return None


def _rate(text: str) -> float:
    top, _, bottom = text.partition("/")
    try:
        return float(top) / float(bottom or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _size(picture: Dict[str, Any]) -> Tuple[int, int]:
    """Width and height as a player shows them; phones store upright video sideways."""
    wide, high = int(picture["width"]), int(picture["height"])
    turns = [int(d.get("rotation", 0)) for d in picture.get("side_data_list", [])]
    return (high, wide) if any(t % 180 for t in turns) else (wide, high)


def _watch(video: Path, sound: bool) -> str:
    cmd = [ffmpeg_bin(), "-hide_banner", "-nostats", "-nostdin", "-i", str(video)]
    # Small frames find the same faults several times faster.
    cmd += ["-map", "0:v:0", "-vf"]
    cmd += [f"scale=270:-2,blackdetect=d={BLACK}:pix_th=0.06,freezedetect=n=0.0003:d={FROZEN}"]
    if sound:
        cmd += ["-map", "0:a:0", "-af", f"silencedetect=n=-50dB:d={SILENT},ebur128=peak=true"]
    done = subprocess.run(
        [*cmd, "-f", "null", "-"], capture_output=True, text=True, errors="replace"
    )
    if done.returncode:
        raise MediaError(f"FFmpeg could not play {video} to the end:\n{done.stderr[-500:]}")
    return done.stderr


def _spans(log: str, name: str, end: float) -> List[Span]:
    """Start and end of each fault; one still going when the video stops ends there."""
    starts = [float(x) for x in re.findall(rf"{name}_start: ?(-?[\d.]+)", log)]
    ends = [float(x) for x in re.findall(rf"{name}_end: ?(-?[\d.]+)", log)]
    ends += [end] * (len(starts) - len(ends))
    return [(max(a, 0.0), min(b, end)) for a, b in zip(starts, ends)]


def _say(spans: List[Span]) -> str:
    shown = ", ".join(f"{a:.1f} to {b:.1f} s" for a, b in spans[:5])
    return shown + (f" and {len(spans) - 5} more" if len(spans) > 5 else "")


def _last(log: str, label: str) -> Optional[float]:
    """A number from ebur128's summary, which comes after its running values."""
    found = re.findall(rf"{label}:\s+(-?[\d.]+|-?inf|nan) ", log.rpartition("Summary:")[2])
    return float(found[-1]) if found else None


def check(path: Path) -> Report:
    """Look at a video, or at ``final.mp4`` in a video's folder."""
    video = path / "final.mp4" if path.is_dir() else path
    if not video.is_file():
        raise MediaError(f"no such video: {video}")
    info = _probe(video)
    picture, sound = _stream(info, "video"), _stream(info, "audio")
    if picture is None:
        raise MediaError(f"{video} has no picture")
    report = Report(video)
    seconds = float(info["format"]["duration"])
    wide, high = _size(picture)
    fps = _rate(picture.get("avg_frame_rate", ""))
    log = _watch(video, sound is not None)

    _check_file(report, picture, wide, high, fps, seconds)
    _check_picture(report, log, seconds)
    loudness = _check_sound(report, log, sound, picture, seconds) if sound else None
    if not sound:
        report.problems.append("There is no sound at all.")

    size = video.stat().st_size / 1_000_000
    heard = f", {loudness:.1f} LUFS" if loudness is not None else ""
    report.facts = f"{wide}x{high}, {seconds:.1f} s, {fps:.0f} fps, {size:.1f} MB{heard}"
    return report


def _check_file(
    r: Report, picture: Dict[str, Any], wide: int, high: int, fps: float, seconds: float
) -> None:
    if wide >= high:
        r.problems.append(f"It is {wide}x{high}, not upright. Reels and Shorts want 1080x1920.")
    elif abs(wide / high - 9 / 16) > 0.01:
        r.notes.append(f"It is {wide}x{high}, not 9:16, so the app adds bars or crops it.")
    if min(wide, high) < 720:
        r.problems.append(f"Only {wide}x{high}: it will look soft. Post the full-size video.")
    elif min(wide, high) < 1080:
        r.notes.append(f"{wide}x{high} is a small copy. Post the 1080x1920 one if you have it.")
    if seconds > MAX_SECONDS:
        r.problems.append(f"{seconds:.1f} seconds is over the 3 minutes a Short may last.")
    elif seconds > SONG_SECONDS:
        r.notes.append(
            f"{seconds:.1f} seconds is over a minute: with a famous song, YouTube blocks it."
        )
    if 0 < fps < 23:
        r.notes.append(f"{fps:.0f} pictures a second will look jerky.")
    codec = picture.get("codec_name", "")
    if codec not in ("h264", "hevc"):
        r.problems.append(f"The picture is saved as {codec}; use H.264, which plays everywhere.")
    elif codec == "hevc" and picture.get("codec_tag_string") != "hvc1":
        r.problems.append("iPhones and Macs won't play this HEVC file (it lacks the hvc1 tag).")
    if codec == "h264" and picture.get("pix_fmt") not in ("yuv420p", "yuvj420p"):
        r.problems.append(f"Many phones can't play its colour format ({picture.get('pix_fmt')}).")


def _check_picture(r: Report, log: str, seconds: float) -> None:
    black = _spans(log, "black", seconds)
    if black and black[0][0] < 0.1:
        r.problems.append(
            f"It opens on black for {black[0][1]:.1f} s. The first second decides who stays."
        )
        black = black[1:]
    if black and black[-1][1] > seconds - 0.1 and black[-1][1] - black[-1][0] < 1.5:
        black = black[:-1]  # a short fade out at the end is fine
    if black:
        r.problems.append(f"Black picture at {_say(black)}.")
    # A black stretch is frozen too; say it once.
    frozen = [
        (a, b)
        for a, b in _spans(log, "freeze", seconds)
        if not any(a < d and c < b for c, d in _spans(log, "black", seconds))
    ]
    if frozen:
        r.notes.append(f"Nothing moves at {_say(frozen)}.")


def _check_sound(
    r: Report, log: str, sound: Dict[str, Any], picture: Dict[str, Any], seconds: float
) -> Optional[float]:
    loudness, peak = _last(log, "I"), _last(log, "Peak")
    if loudness is None or loudness <= -70:
        r.problems.append("The sound track is silent.")
        return None
    if loudness < LOUDNESS[0]:
        r.problems.append(f"Too quiet: {loudness:.1f} LUFS, and the apps play at about -14.")
    elif loudness > LOUDNESS[1]:
        r.notes.append(f"Very loud ({loudness:.1f} LUFS): the apps will turn it down to about -14.")
    if peak is not None and peak > PEAK:
        r.notes.append(f"Peaks reach {peak:+.1f} dBTP and may crackle in the app; aim for -1.")
    silent = _spans(log, "silence", seconds)
    if silent:
        r.notes.append(f"No sound at {_say(silent)}.")
    try:
        gap = float(picture["duration"]) - float(sound["duration"])
    except (KeyError, ValueError):
        return loudness
    if abs(gap) > 0.5:
        early, late = ("sound", "picture") if gap > 0 else ("picture", "sound")
        r.problems.append(f"The {early} stops {abs(gap):.1f} s before the {late}.")
    return loudness


def text(report: Report) -> str:
    """The report as printed."""
    lines = [f"{report.video}", f"  {report.facts}"]
    lines += [f"  FIX   {p}" for p in report.problems]
    lines += [f"  note  {n}" for n in report.notes]
    if report.ok:
        lines.append("  Ready to post. Watch it once for the story and the facts.")
    return "\n".join(lines)
