"""Small ffmpeg / ffprobe helpers shared by the studio stages."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import List, Optional, Sequence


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
