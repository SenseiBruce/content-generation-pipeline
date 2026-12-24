"""A small copy of a video that opens on a phone (``make_video.py --phone-copy``).

A finished reel is 20 to 50 MB, too big for a quick send. This makes a copy under
a size you choose (6.5 MB unless told otherwise), beside the original, which is
never touched. The picture gets every bit the limit allows: two passes, and a
smaller frame only when a full-size one would turn to blocks.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Tuple

from studio.media import MediaError, ffmpeg_bin, ffprobe_bin, run_ffmpeg

DEFAULT_MB = 6.5
SUFFIX = "_phone"
CODECS = ("hevc", "h264")
ENCODERS = {"hevc": "libx265", "h264": "libx264"}
AUDIO_KBPS = 96
# Short side of the frame, and the least picture kbit/s it still looks clean at (30 fps).
STEPS: Dict[str, List[Tuple[int, int]]] = {
    "hevc": [(1080, 550), (720, 280), (540, 160)],
    "h264": [(1080, 1500), (720, 700), (540, 400)],
}
LOWEST = {"hevc": 80, "h264": 180}  # under this even the smallest frame is unwatchable


@lru_cache(maxsize=None)
def _has_encoder(binary: str, name: str) -> bool:
    try:
        listed = subprocess.run(
            [binary, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return f" {name} " in listed.stdout


def _probe(video: Path) -> Dict[str, Any]:
    cmd = [ffprobe_bin(), "-v", "error", "-show_streams", "-show_format", "-of", "json"]
    try:
        found = subprocess.run([*cmd, str(video)], capture_output=True, text=True, check=True)
        info = json.loads(found.stdout)
        picture = next(s for s in info["streams"] if s["codec_type"] == "video")
        return {
            "seconds": float(info["format"]["duration"]),
            "short": min(int(picture["width"]), int(picture["height"])),
            "sound": any(s["codec_type"] == "audio" for s in info["streams"]),
        }
    except (subprocess.CalledProcessError, OSError, KeyError, ValueError, StopIteration) as exc:
        raise MediaError(f"{video} is not a video FFmpeg can read") from exc


def _find(path: Path) -> Path:
    if path.is_dir():
        final = path / "final.mp4"
        if not final.is_file():
            raise MediaError(f"there is no finished video in {path}")
        return final
    if not path.is_file():
        raise MediaError(f"no such video: {path}")
    return path


def pick_size(codec: str, short: int, kbps: float) -> int:
    """The largest frame (its short side) this many kbit/s can fill, never above the original."""
    for side, needed in STEPS[codec]:
        if side <= short and kbps >= needed:
            return side
    return min(short, STEPS[codec][-1][0])


def make(path: Path, limit_mb: float = DEFAULT_MB, codec: str = "hevc") -> Path:
    """Write ``<name>_phone.mp4`` beside the video, no bigger than ``limit_mb``."""
    if limit_mb <= 0:
        raise MediaError("the size limit must be more than 0 MB")
    video = _find(path)
    out = video.with_name(f"{video.stem}{SUFFIX}.mp4")
    limit = int(limit_mb * 1_000_000)
    info = _probe(video)
    if video.stat().st_size <= limit and video.suffix.lower() == ".mp4":
        shutil.copyfile(video, out)  # small enough: a second squeeze would only cost quality
        return out
    if codec == "hevc" and not _has_encoder(ffmpeg_bin(), ENCODERS["hevc"]):
        codec = "h264"

    sound = AUDIO_KBPS if info["sound"] else 0
    with tempfile.TemporaryDirectory(prefix="phone-copy-") as tmp:
        made = Path(tmp) / "copy.mp4"
        aim = 0.96  # the file's own bookkeeping takes a little
        for _ in range(3):
            kbps = limit * aim * 8 / 1000 / info["seconds"] - sound
            if kbps < LOWEST[codec]:
                raise MediaError(
                    f"{info['seconds']:.0f} seconds don't fit in {limit_mb:g} MB; allow more with "
                    "--phone-mb"
                )
            _encode(video, made, codec, kbps, pick_size(codec, info["short"], kbps), Path(tmp))
            if made.stat().st_size <= limit:
                break
            aim *= 0.97 * limit / made.stat().st_size
        else:
            raise MediaError(f"could not get the copy under {limit_mb:g} MB")
        part = out.with_name(f".{out.name}")
        try:
            shutil.copyfile(made, part)
            part.replace(out)
        finally:
            part.unlink(missing_ok=True)
    return out


def _encode(video: Path, out: Path, codec: str, kbps: float, short: int, tmp: Path) -> None:
    # Only ever scales down, keeps the shape, and lands on even sizes.
    scale = (
        f"scale=w='if(gt(iw,ih),-2,min(iw,{short}))':h='if(gt(iw,ih),min(ih,{short}),-2)'"
        ":flags=lanczos,format=yuv420p"
    )
    base = ["-i", str(video.resolve()), "-map", "0:v:0", "-vf", scale]
    base += ["-c:v", ENCODERS[codec], "-preset", "medium", "-b:v", f"{int(kbps)}k"]

    def one_pass(n: int) -> List[str]:
        if codec == "hevc":
            return ["-x265-params", f"pass={n}:stats=stats.log:log-level=error"]
        return ["-pass", str(n), "-passlogfile", "stats"]

    run_ffmpeg([*base, *one_pass(1), "-an", "-f", "null", "-"], cwd=tmp)
    # Without the hvc1 tag, iPhones and Macs refuse to play HEVC.
    tag = ["-tag:v", "hvc1"] if codec == "hevc" else []
    sound = ["-map", "0:a:0?", "-c:a", "aac", "-b:a", f"{AUDIO_KBPS}k"]
    run_ffmpeg(
        [*base, *one_pass(2), *tag, *sound, "-movflags", "+faststart", str(out.resolve())],
        cwd=tmp,
    )
