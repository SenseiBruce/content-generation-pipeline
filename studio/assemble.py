"""Timing and assembly: scene clips + voiceover + captions -> finished MP4.

Each scene lasts as long as its narration plus a short breath (``GAP``). Stills
get a Ken Burns move; generated motion clips are fitted to the scene length.
Scenes are joined with short crossfades whose timing keeps the picture in sync
with the voice. Outputs:

* ``final.mp4``    captions burned in, ready to post
* ``clean.mp4``    same cut without captions, for adding SFX in an editor
* ``voiceover.wav``, ``captions.srt``, ``captions.ass``
* ``timeline.json`` scene start/end times and the script's SFX notes

The soundtrack is brought to YouTube's loudness (-14 LUFS, true peak -1.5 dB)
in two passes, so every video plays at the same volume as the rest of the
feed. Background music ducks under the voice and comes back up in the pauses.
``STUDIO_LOUDNESS`` sets another target (``off`` to skip), and
``STUDIO_MUSIC_DUCK=0`` keeps the music at a flat level.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from studio.media import concat_file, measure_loudness, probe_duration, run_ffmpeg
from studio.sfx import Effect

FPS = 30
GAP = float(os.getenv("STUDIO_SCENE_GAP", "0.35"))
TRANSITION = float(os.getenv("STUDIO_TRANSITION_SECONDS", "0.4"))
LOUDNESS_TARGET = -14.0  # LUFS; YouTube turns louder uploads down to this
TRUE_PEAK = -1.5
LOUDNESS_RANGE = 11.0
SFX_VOLUME = 0.5
DUCK = (
    "sidechaincompress=threshold=0.005:ratio=8:attack=20:release=400"  # about -12 dB under speech
)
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


def scene_lengths(
    durations: Sequence[float], gap: float = GAP, pauses: Sequence[float] = ()
) -> List[float]:
    """Each scene's length: a pause before its voice if it has one, the voice, a short gap."""
    waits = pauses or [0.0] * len(durations)
    return [round(wait + d + gap, 3) for wait, d in zip(waits, durations)]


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
    audio_paths: Sequence[Path],
    lengths: Sequence[float],
    work: Path,
    out: Path,
    pauses: Sequence[float] = (),
) -> Path:
    padded: List[Path] = []
    for i, (path, length) in enumerate(zip(audio_paths, lengths)):
        p = work / f"pad_{i:02d}.wav"
        wait = f"adelay={round(pauses[i] * 1000)}:all=1," if pauses and pauses[i] else ""
        run_ffmpeg(
            [
                "-i",
                str(path),
                "-af",
                f"aresample=48000,{wait}apad",
                "-t",
                f"{length:.3f}",
                "-ac",
                "2",
            ]
            + ["-c:a", "pcm_s16le", str(p)]
        )
        padded.append(p)
    lst = concat_file(padded, work / "voice_list.txt")
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out)])
    return out


def loudness_target() -> Optional[float]:
    """Target in LUFS from ``STUDIO_LOUDNESS``; None turns normalising off."""
    raw = os.getenv("STUDIO_LOUDNESS", "").strip().lower()
    if not raw:
        return LOUDNESS_TARGET
    if raw in ("off", "none", "no", "false"):
        return None
    try:
        value = float(raw)
    except ValueError:
        return LOUDNESS_TARGET
    return min(max(value, -31.0), -5.0)  # the range loudnorm accepts, kept sane


def duck_music() -> bool:
    return os.getenv("STUDIO_MUSIC_DUCK", "1").strip().lower() not in ("0", "off", "no", "false")


def add_effects(mixed: Path, out: Path, effects: Sequence[Effect]) -> Path:
    """Overlay each sound effect at its start time, keeping the length of ``mixed``."""
    inputs = ["-i", str(mixed)]
    chains = []
    for i, effect in enumerate(effects, 1):
        inputs += ["-i", str(effect.path)]
        chains.append(
            f"[{i}:a]aresample=48000,volume={SFX_VOLUME},"
            f"adelay={int(effect.start * 1000)}:all=1[e{i}]"
        )
    labels = "".join(f"[e{i}]" for i in range(1, len(effects) + 1))
    graph = ";".join(chains) + (
        f";[0:a]{labels}amix=inputs={len(effects) + 1}:duration=first:normalize=0[a]"
    )
    run_ffmpeg(
        inputs
        + ["-filter_complex", graph, "-map", "[a]", "-ac", "2", "-ar", "48000"]
        + ["-c:a", "pcm_s16le", str(out)]
    )
    return out


def mix_audio(
    voice: Path,
    out: Path,
    music: Optional[Path] = None,
    music_volume: float = 0.12,
    effects: Sequence[Effect] = (),
) -> Path:
    """Voice plus optional looping music and sound effects, as WAV."""
    if not effects:
        return _mix_music(voice, out, music, music_volume)
    bed = out.with_name(f".{out.stem}_bed.wav")
    try:
        _mix_music(voice, bed, music, music_volume)
        return add_effects(bed, out, effects)
    finally:
        bed.unlink(missing_ok=True)


def _mix_music(voice: Path, out: Path, music: Optional[Path], music_volume: float) -> Path:
    """Voice plus optional looping music (faded out, ducked under the voice) as WAV."""
    total = probe_duration(voice)
    if not music:
        run_ffmpeg(["-i", str(voice), "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(out)])
        return out
    fade_at = max(total - 2.0, 0)
    bed = f"[1:a]volume={music_volume},afade=t=out:st={fade_at:.2f}:d=2,aresample=48000"
    if duck_music():
        graph = (
            "[0:a]aresample=48000,asplit=2[v][key];"
            f"{bed}[m0];[m0][key]{DUCK}[m];"
            "[v][m]amix=inputs=2:duration=first:normalize=0[a]"
        )
    else:
        graph = (
            f"[0:a]aresample=48000[v];{bed}[m];[v][m]amix=inputs=2:duration=first:normalize=0[a]"
        )
    run_ffmpeg(
        ["-i", str(voice), "-stream_loop", "-1", "-i", str(music)]
        + ["-filter_complex", graph, "-map", "[a]", "-ac", "2"]
        + ["-c:a", "pcm_s16le", "-t", f"{total:.3f}", str(out)]
    )
    return out


def loudnorm_filter(measured: Dict[str, float], target: float) -> str:
    """Second loudnorm pass, using the first pass's numbers (linear, no pumping)."""
    return (
        f"loudnorm=I={target}:TP={TRUE_PEAK}:LRA={LOUDNESS_RANGE}"
        f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
        f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
        f":offset={measured['target_offset']}:linear=true,aresample=48000"
    )


def mux(
    video: Path,
    voice: Path,
    out: Path,
    music: Optional[Path] = None,
    music_volume: float = 0.12,
    report: Optional[Dict[str, Any]] = None,
    effects: Sequence[Effect] = (),
) -> Path:
    """Picture + mixed soundtrack, normalised to the loudness target.

    ``report``, when given, is filled with the target and what was measured.
    """
    total = probe_duration(voice)
    mixed = out.with_name(f".{out.stem}_mix.wav")
    try:
        mix_audio(voice, mixed, music, music_volume, effects)
        target = loudness_target()
        measured = (
            measure_loudness(mixed, target, TRUE_PEAK, LOUDNESS_RANGE)
            if target is not None
            else None
        )
        audio_filter = ["-af", loudnorm_filter(measured, target)] if measured and target else []
        run_ffmpeg(
            ["-i", str(video), "-i", str(mixed), "-map", "0:v", "-map", "1:a"]
            + audio_filter
            + ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
            + ["-t", f"{total:.3f}", "-movflags", "+faststart", str(out)]
        )
    finally:
        mixed.unlink(missing_ok=True)
    if report is not None:
        report.update(
            {
                "target_lufs": target,
                "measured_lufs": measured["input_i"] if measured else None,
                "normalized": bool(audio_filter),
                "music_ducked": bool(music) and duck_music(),
            }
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
