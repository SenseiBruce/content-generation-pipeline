"""Small ffmpeg / ffprobe helpers shared by the studio stages."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Sequence

# Homebrew's plain ``ffmpeg`` is built without libass, which burning captions
# needs. ``ffmpeg-full`` has it, but Homebrew keeps that one off PATH.
FFMPEG_FULL_DIRS = ("/opt/homebrew/opt/ffmpeg-full/bin", "/usr/local/opt/ffmpeg-full/bin")
NO_CAPTIONS_HELP = (
    "no FFmpeg that can burn captions was found (it needs libass). On a Mac: "
    "brew install ffmpeg-full (found automatically), or set FFMPEG_BIN, or use --no-captions"
)


class MediaError(RuntimeError):
    """ffmpeg or ffprobe failed."""


@lru_cache(maxsize=None)
def _has_ass(binary: str) -> bool:
    try:
        result = subprocess.run(
            [binary, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return re.search(r"^\s*\S+\s+ass\s", result.stdout, re.MULTILINE) is not None


def ffmpeg_bin() -> str:
    """The ffmpeg to run: ``FFMPEG_BIN``, else one that can burn captions, else PATH's."""
    chosen = os.getenv("FFMPEG_BIN", "").strip()
    if chosen:
        return os.path.expanduser(chosen)
    on_path = shutil.which("ffmpeg")
    if on_path and _has_ass(on_path):
        return on_path
    for folder in FFMPEG_FULL_DIRS:
        full = os.path.join(folder, "ffmpeg")
        if os.path.exists(full) and _has_ass(full):
            return full
    return on_path or "ffmpeg"


def ffprobe_bin() -> str:
    """The ffprobe next to the chosen ffmpeg, else PATH's."""
    ffmpeg = shutil.which(ffmpeg_bin())
    if ffmpeg:
        beside = os.path.join(os.path.dirname(ffmpeg), "ffprobe")
        if os.path.exists(beside):
            return beside
    return shutil.which("ffprobe") or "ffprobe"


def can_burn_captions() -> bool:
    return _has_ass(ffmpeg_bin())


def run_ffmpeg(args: Sequence[str], cwd: Optional[Path] = None) -> None:
    cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", *args]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    except FileNotFoundError as exc:
        raise MediaError("ffmpeg is not installed (brew install ffmpeg)") from exc
    if result.returncode != 0:
        raise MediaError(f"ffmpeg failed: {result.stderr.strip()[-1200:]}")


def measure_loudness(
    path: Path, target: float = -14.0, true_peak: float = -1.5, lra: float = 11.0
) -> Optional[Dict[str, float]]:
    """First loudnorm pass: the file's integrated loudness, true peak and range.

    Returns None for silence or when ffmpeg prints nothing usable, so callers
    simply skip normalising.
    """
    cmd = [ffmpeg_bin(), "-hide_banner", "-nostats", "-i", str(path), "-vn"]
    cmd += ["-af", f"loudnorm=I={target}:TP={true_peak}:LRA={lra}:print_format=json"]
    cmd += ["-f", "null", "-"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise MediaError("ffmpeg is not installed (brew install ffmpeg)") from exc
    if result.returncode != 0:
        raise MediaError(f"ffmpeg failed: {result.stderr.strip()[-1200:]}")
    blocks = re.findall(r"\{[^{}]*\}", result.stderr)
    if not blocks:
        return None
    try:
        raw = json.loads(blocks[-1])
        out = {
            key: float(raw[key])
            for key in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
        }
    except (KeyError, ValueError, json.JSONDecodeError):
        return None
    if not all(math.isfinite(v) for v in out.values()) or out["input_i"] < -70:
        return None  # silence: nothing to normalise
    return out


def probe_duration(path: Path) -> float:
    cmd = [
        ffprobe_bin(),
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return float(json.loads(result.stdout)["format"]["duration"])
    except (subprocess.CalledProcessError, KeyError, ValueError, FileNotFoundError) as exc:
        raise MediaError(f"could not read duration of {path}: {exc}") from exc


def short_hash(*parts: object) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(str(part).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:10]


def concat_file(paths: List[Path], list_path: Path) -> Path:
    lines = []
    for p in paths:
        escaped = str(p.resolve()).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return list_path
