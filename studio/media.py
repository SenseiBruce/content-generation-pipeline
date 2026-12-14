"""Small ffmpeg / ffprobe helpers shared by the studio stages."""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Sequence


class MediaError(RuntimeError):
    """ffmpeg or ffprobe failed."""


def run_ffmpeg(args: Sequence[str], cwd: Optional[Path] = None) -> None:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args]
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
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn"]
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
        "ffprobe",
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
