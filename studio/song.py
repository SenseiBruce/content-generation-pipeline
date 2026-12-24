"""Put a song on a finished video, with its drop on the moment you choose.

The drop is the point where the song gets loud after a quieter stretch. ``hit`` is the
second of the video it should land on. The song ducks under the voice and comes up in the
pauses. The video itself is never changed; three things come out of it:

* ``<name>_song.mp4``  how the video sounds with the song
* ``<name>_song.txt``  how to post it: which file, which part of the song
* the original video, which is the one to post

A song that is somebody's copyright is licensed inside Instagram and YouTube, by adding it
in the app. It is not licensed by being in a file you upload, so ``_song.mp4`` is only
for posting when you hold the rights to the song.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from studio import assemble
from studio.media import (
    MediaError,
    ffmpeg_bin,
    ffprobe_bin,
    measure_loudness,
    probe_duration,
    run_ffmpeg,
)

RATE = 8000
HOP = 0.1  # seconds per loudness reading
SPAN = 4.0  # seconds compared before and after a possible drop
MIN_RISE = 3.0  # dB; a smaller rise is not a drop
FLOOR = -60.0
UNDER = 20.0  # dB the song sits below the voice while someone speaks
PAUSE_UNDER = 6.0  # dB below the voice in the pauses
CLAIM_LIMIT = 60.0  # YouTube blocks a longer Short that has a copyright claim


@dataclass
class Placement:
    song_start: float  # second of the song that plays first
    delay: float  # seconds of video before the song comes in
    drop: Optional[float]  # second of the song where it drops; None when you chose the start
    hit: float


@dataclass
class Result:
    preview: Path
    note: Path
    placement: Placement


def parse_time(text: str) -> float:
    """``42``, ``42.5`` or ``1:05`` as seconds."""
    match = re.fullmatch(r"(?:(\d+):)?(\d+(?:\.\d+)?)", text.strip())
    if not match:
        raise ValueError(f"'{text}' is not a time; write 42 or 1:05")
    return int(match[1] or 0) * 60 + float(match[2])


def clock(seconds: float) -> str:
    tenths = round(seconds * 10)
    return f"{tenths // 600}:{tenths % 600 / 10:04.1f}"


def levels(song: Path, bass: bool = False) -> List[float]:
    """The song's loudness in dB, one reading every ``HOP`` seconds. ``bass``: only below 150 Hz."""
    cmd = [ffmpeg_bin(), "-v", "error", "-i", str(song), "-map", "0:a:0", "-ac", "1"]
    if bass:
        cmd += ["-af", "lowpass=f=150,lowpass=f=150"]
    cmd += ["-ar", str(RATE), "-f", "s16le", "-"]
    try:
        run = subprocess.run(cmd, capture_output=True)
    except FileNotFoundError as exc:
        raise MediaError("ffmpeg is not installed (brew install ffmpeg)") from exc
    if run.returncode != 0:
        reason = run.stderr.decode("utf-8", "replace").strip()[-300:]
        raise MediaError(f"could not read the song {song}: {reason}")
    samples = array("h", run.stdout[: len(run.stdout) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    step = int(RATE * HOP)
    out = []
    for i in range(0, len(samples) - step + 1, step):
        power = sum(s * s for s in samples[i : i + step]) / step / 32768**2
        out.append(max(10 * math.log10(power), FLOOR) if power else FLOOR)
    return out


def find_drop(loud: List[float], bass: Optional[List[float]] = None) -> float:
    """The second where the song rises most into one of its loud parts.

    A song with no clear rise gives the start of its loudest stretch.
    """
    span = int(SPAN / HOP)
    if len(loud) <= 2 * span:
        return 0.0
    total = [0.0]
    for level in loud:
        total.append(total[-1] + level)
    after = [(total[i + span] - total[i]) / span for i in range(len(loud) - span + 1)]
    peak = max(after)
    rises = {
        i: after[i] - after[i - span]
        for i in range(span, len(after))
        if after[i] >= peak - MIN_RISE
    }
    best = max(rises, key=rises.__getitem__, default=None)
    if best is None or rises[best] < MIN_RISE:
        return round(after.index(peak) * HOP, 2)
    # The windows place it to within a second or so. A drum roll or riser before the drop is
    # loud too, but the bass only comes in on the drop, so the bass says which beat it is.
    reach, half = int(1.5 / HOP), int(0.5 / HOP)
    near = range(max(best - reach, half), min(best + reach + 1, len(loud) - half))
    if bass and len(bass) >= len(loud):
        rise = {i: sum(bass[i : i + half]) - sum(bass[i - half : i]) for i in near}
        beat = max(rise, key=rise.__getitem__)
        if rise[beat] >= 2 * MIN_RISE * half:
            return round(beat * HOP, 2)
    return round(max(near, key=lambda i: loud[i] - loud[i - 1]) * HOP, 2)


def place(song: Path, hit: float = 0.0, start: Optional[float] = None) -> Placement:
    if start is not None:
        return Placement(start, 0.0, None, hit)
    drop = find_drop(levels(song), levels(song, bass=True))
    return Placement(round(max(drop - hit, 0), 2), round(max(hit - drop, 0), 2), drop, hit)


def check(song: Path, hit: float, start: Optional[float]) -> None:
    """Refuse what can be known to be wrong before a video exists."""
    if not song.is_file():
        raise ValueError(f"song not found: {song}")
    if hit and start is not None:
        raise ValueError("choose where the drop lands or where the song starts, not both")


def _has_audio(video: Path) -> bool:
    cmd = [ffprobe_bin(), "-v", "error", "-select_streams", "a", "-show_entries", "stream=index"]
    out = subprocess.run(cmd + ["-of", "csv=p=0", str(video)], capture_output=True, text=True)
    return bool(out.stdout.strip())


def _name(song: Path) -> str:
    """ "Title" by Artist from the file's tags, else its file name."""
    cmd = [ffprobe_bin(), "-v", "error", "-show_entries", "format_tags=title,artist"]
    out = subprocess.run(cmd + ["-of", "json", str(song)], capture_output=True, text=True)
    try:
        raw = json.loads(out.stdout).get("format", {}).get("tags", {})
    except ValueError:
        raw = {}
    tags = {k.lower(): v for k, v in raw.items()}
    if not tags.get("title"):
        return song.stem
    return f'"{tags["title"]}"' + (f" by {tags['artist']}" if tags.get("artist") else "")


def _mix(video: Path, song: Path, at: Placement, length: float, under: float, out: Path) -> None:
    """The video's own sound with the song under it, as WAV."""
    fade = f"afade=t=out:st={max(length - 1.5, 0):.2f}:d=1.5"
    cut = f"atrim=start={at.song_start}:duration={length - at.delay:.3f},asetpts=PTS-STARTPTS"
    late = f",adelay={int(at.delay * 1000)}:all=1" if at.delay else ""
    bed = f"{cut},aresample=48000,aformat=channel_layouts=stereo{late},apad,{fade}"
    wav = ["-t", f"{length:.3f}", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(out)]
    voice = measure_loudness(video) if _has_audio(video) else None
    if voice is None:  # nothing to stay clear of
        run_ffmpeg(["-i", str(song), "-filter_complex", f"[0:a]{bed}[a]", "-map", "[a]", *wav])
        return
    part = out.with_name(f".{out.stem}_part.wav")
    peak = out.with_name(f".{out.stem}_peak.wav")
    try:
        run_ffmpeg(["-i", str(song), "-af", f"{cut},aresample=48000", str(part)])
        # Set by the loudest stretch: a quiet build must not leave the drop too loud.
        loud = levels(part)
        span = min(int(SPAN / HOP), len(loud))
        first = max(range(len(loud) - span + 1), key=lambda i: sum(loud[i : i + span]))
        run_ffmpeg(["-ss", f"{first * HOP:.2f}", "-t", str(SPAN), "-i", str(part), str(peak)])
        music = measure_loudness(peak)
    finally:
        part.unlink(missing_ok=True)
        peak.unlink(missing_ok=True)
    if music is None:
        raise MediaError(f"the song is silent from {clock(at.song_start)}")
    pause = min(PAUSE_UNDER, under)
    gain = voice["input_i"] - pause - music["input_i"]
    # At this ratio the song drops by nearly all of what the voice is over the threshold.
    threshold = 10 ** ((voice["input_i"] - (under - pause) - 9) / 20)
    duck = (
        f"sidechaincompress=threshold={min(max(threshold, 0.001), 1):.5f}"
        ":ratio=20:attack=15:release=350:detection=rms"
    )
    graph = (
        "[0:a]aresample=48000,aformat=channel_layouts=stereo,apad,asplit=2[v][key];"
        f"[1:a]{bed},volume={gain:.2f}dB[m0];[m0][key]{duck}[m];"
        "[v][m]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95:level=0[a]"
    )
    run_ffmpeg(["-i", str(video), "-i", str(song), "-filter_complex", graph, "-map", "[a]", *wav])


def add(
    video: Path,
    song: Path,
    hit: float = 0.0,
    start: Optional[float] = None,
    under: float = UNDER,
) -> Result:
    """Write the preview and the posting note next to ``video``."""
    check(song, hit, start)
    if not video.is_file():
        raise ValueError(f"video not found: {video}")
    if under < 0:
        raise ValueError("the song can't be set louder than the voice; use 0 or more")
    length = probe_duration(video)
    if hit >= length:
        raise ValueError(f"the video is {length:.1f}s long, so nothing can land at {hit:g}s")
    if start is not None and start >= probe_duration(song):
        raise ValueError(f"the song is over before {clock(start)}")
    at = place(song, hit, start)
    preview = video.with_name(f"{video.stem}_song.mp4")
    mixed = video.with_name(f".{video.stem}_song.wav")
    try:
        _mix(video, song, at, length, under, mixed)
        target = assemble.loudness_target()
        measured = (
            measure_loudness(mixed, target, assemble.TRUE_PEAK, assemble.LOUDNESS_RANGE)
            if target is not None
            else None
        )
        level = ["-af", assemble.loudnorm_filter(measured, target)] if measured and target else []
        run_ffmpeg(
            ["-i", str(video), "-i", str(mixed), "-map", "0:v:0", "-map", "1:a"]
            + level
            + ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
            + ["-movflags", "+faststart", str(preview)]
        )
    finally:
        mixed.unlink(missing_ok=True)
    note = video.with_name(f"{video.stem}_song.txt")
    note.write_text(posting_note(video, song, at, length), encoding="utf-8")
    return Result(preview, note, at)


def posting_note(video: Path, song: Path, at: Placement, length: float) -> str:
    begin = f"Start the song at {clock(at.song_start)}."
    if at.drop is not None:
        begin += f" Its drop ({clock(at.drop)}) then lands at {clock(at.hit)} of the video."
    if at.delay:
        begin = (
            f"The song comes in {clock(at.delay)} into the video, from its beginning, so its "
            f"drop lands at {clock(at.hit)}. If the app can't start a song late, pick a song "
            "with a later drop, or start at the drop with --hit 0."
        )
    lines = [
        f"Song: {_name(song)}",
        "",
        f"1. Upload {video.name}, the one without the song.",
        "2. In Instagram or YouTube, tap Music / Sound and pick the song there.",
        f"3. {begin}",
        "   The app's version can differ by a second or two from your file, so listen once.",
        "4. Turn the music down until every word is clear. The app does not dip it for the voice.",
        "",
        f"{video.stem}_song.mp4 has the song inside the file. Post that one only if you hold",
        "the rights to the song; otherwise it can be muted, claimed or blocked.",
    ]
    if length > CLAIM_LIMIT:
        lines += [
            "",
            f"WARNING: this video is {length:.0f}s. YouTube blocks a Short over 60s that has a",
            "copyright claim. Cut it to 60s or less for YouTube, or check in the app how many",
            "seconds of the song it lets you use.",
        ]
    return "\n".join(lines) + "\n"
