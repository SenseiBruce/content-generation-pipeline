"""Timing and assembly: scene clips + voiceover + captions -> finished MP4.

Each scene lasts as long as its narration plus a short breath (``GAP``). Stills
get a Ken Burns move; generated motion clips are fitted to the scene length.
Scenes are joined with short crossfades whose timing keeps the picture in sync
with the voice. Outputs:

* ``final.mp4``    captions burned in, ready to post
* ``clean.mp4``    same cut without captions, for adding SFX in an editor
* ``voiceover.wav``, ``captions.srt``, ``captions.ass``
* ``timeline.json`` scene start/end times and the script's SFX notes
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from studio.media import concat_file, probe_duration, run_ffmpeg

FPS = 30
GAP = float(os.getenv("STUDIO_SCENE_GAP", "0.35"))
TRANSITION = float(os.getenv("STUDIO_TRANSITION_SECONDS", "0.4"))
ENCODE = ["-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p"]

# Alternating camera moves for stills. Expressions use the output frame number
# ``on`` over total frames ``N`` so motion is smooth and deterministic.
_MOVES = [
    ("1.0+0.14*on/{N}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),  # push in
    ("1.14-0.14*on/{N}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),  # pull out
    ("1.12", "(iw-iw/zoom)*on/{N}", "ih/2-(ih/zoom/2)"),  # pan left to right
    ("1.0+0.10*on/{N}", "iw/2-(iw/zoom/2)", "(ih-ih/zoom)*(1-on/{N})"),  # rise and push
    ("1.12", "(iw-iw/zoom)*(1-on/{N})", "ih/2-(ih/zoom/2)"),  # pan right to left
]


def scene_lengths(durations: Sequence[float], gap: float = GAP) -> List[float]:
    return [round(d + gap, 3) for d in durations]


def scene_starts(lengths: Sequence[float]) -> List[float]:
    starts, t = [], 0.0
    for length in lengths:
        starts.append(round(t, 3))
        t += length
    return starts


def render_still(image: Path, length: float, index: int, size: Tuple[int, int], out: Path) -> Path:
    w, h = size
    frames = max(int(round(length * FPS)), 1)
    up = float(os.getenv("STUDIO_KENBURNS_UPSCALE", "2"))
    bw, bh = int(w * up) // 2 * 2, int(h * up) // 2 * 2
    z, x, y = (part.format(N=frames) for part in _MOVES[index % len(_MOVES)])
    vf = (
        f"scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
        f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s={w}x{h}:fps={FPS},setsar=1,format=yuv420p"
    )
    run_ffmpeg(
        [
            "-loop",
            "1",
            "-framerate",
            str(FPS),
            "-i",
            str(image),
            "-vf",
            vf,
            "-frames:v",
            str(frames),
        ]
        + ENCODE
        + ["-an", str(out)]
    )
    return out


def render_motion(clip: Path, length: float, size: Tuple[int, int], out: Path) -> Path:
    """Fit a generated clip to the scene: slow it a little, then hold the last frame."""
    w, h = size
    clip_len = max(probe_duration(clip), 0.1)
    stretch = min(max(length / clip_len, 1.0), float(os.getenv("STUDIO_MAX_SLOWDOWN", "1.5")))
    hold = max(length - clip_len * stretch, 0) + 0.5
    vf = (
        f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
        f"setpts={stretch:.4f}*PTS,fps={FPS},tpad=stop_mode=clone:stop_duration={hold:.2f},"
        "setsar=1,format=yuv420p"
    )
    frames = max(int(round(length * FPS)), 1)
    run_ffmpeg(["-i", str(clip), "-vf", vf, "-frames:v", str(frames)] + ENCODE + ["-an", str(out)])
    return out


def join_clips(
    clips: Sequence[Path], starts: Sequence[float], out: Path, transition: float
) -> Path:
    """Join scene clips. With crossfades, clip k>0 must be ``transition`` longer than its scene."""
    if transition <= 0 or len(clips) == 1:
        lst = concat_file(list(clips), out.with_suffix(".txt"))
        run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out)])
        return out
    args: List[str] = []
    for clip in clips:
        args += ["-i", str(clip)]
    parts = [f"[{i}:v]settb=AVTB,fps={FPS},format=yuv420p[s{i}]" for i in range(len(clips))]
    prev = "s0"
    for k in range(1, len(clips)):
        label = f"x{k}" if k < len(clips) - 1 else "vout"
        offset = max(starts[k] - transition, 0.0)
        parts.append(
            f"[{prev}][s{k}]xfade=transition=fade:duration={transition}:offset={offset:.3f}[{label}]"
        )
        prev = label
    run_ffmpeg(args + ["-filter_complex", ";".join(parts), "-map", "[vout]"] + ENCODE + [str(out)])
    return out


def build_voiceover(
    audio_paths: Sequence[Path], lengths: Sequence[float], work: Path, out: Path
) -> Path:
    padded: List[Path] = []
    for i, (path, length) in enumerate(zip(audio_paths, lengths)):
        p = work / f"pad_{i:02d}.wav"
        run_ffmpeg(
            ["-i", str(path), "-af", "aresample=48000,apad", "-t", f"{length:.3f}", "-ac", "2"]
            + ["-c:a", "pcm_s16le", str(p)]
        )
        padded.append(p)
    lst = concat_file(padded, work / "voice_list.txt")
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out)])
    return out


def mux(
    video: Path,
    voice: Path,
    out: Path,
    music: Optional[Path] = None,
    music_volume: float = 0.12,
) -> Path:
    total = probe_duration(voice)
    if music:
        fade_at = max(total - 2.0, 0)
        run_ffmpeg(
            ["-i", str(video), "-i", str(voice), "-stream_loop", "-1", "-i", str(music)]
            + [
                "-filter_complex",
                f"[2:a]volume={music_volume},afade=t=out:st={fade_at:.2f}:d=2,aresample=48000[m];"
                "[1:a][m]amix=inputs=2:duration=first:normalize=0[a]",
                "-map",
                "0:v",
                "-map",
                "[a]",
            ]
            + ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}"]
            + ["-movflags", "+faststart", str(out)]
        )
    else:
        run_ffmpeg(
            ["-i", str(video), "-i", str(voice), "-map", "0:v", "-map", "1:a"]
            + ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}"]
            + ["-movflags", "+faststart", str(out)]
        )
    return out


def burn_captions(video: Path, ass: Path, out: Path) -> Path:
    fonts = os.getenv("STUDIO_FONTS_DIR")
    vf = f"ass={ass.name}" + (f":fontsdir={fonts}" if fonts else "")
    run_ffmpeg(
        ["-i", str(video.resolve()), "-vf", vf]
        + ENCODE
        + ["-c:a", "copy", "-movflags", "+faststart", str(out.resolve())],
        cwd=ass.parent,
    )
    return out
