"""
pipeline/openlens.py

Optional editing step: run OpenLens (github.com/SenseiBruce/openLens) on a
rendered video. OpenLens finds silences and filler words, cuts them and exports
the tightened MP4 plus subtitles, then writes a ``summary.json`` describing what
it kept. This module calls its command-line mode:

    voicecut cut final.mp4 --out final_openlens --formats mp4,srt -q

The step is off unless ``OPENLENS_ENABLED`` is set to 1/true/yes/on, and it
never stops a run: if OpenLens is missing, fails, times out or produces nothing
usable, the original video is kept and a warning is logged.

Settings (environment):
  OPENLENS_ENABLED     1 to turn the step on (default: off)
  OPENLENS_COMMAND     how to start OpenLens (default: ``voicecut``;
                       e.g. ``python -m voicecut`` or a full path)
  OPENLENS_FORMATS     export formats, comma separated (default: ``mp4,srt``;
                       ``mp4`` is always added)
  OPENLENS_LANGUAGE    transcript language passed to ``--language`` (default:
                       OpenLens's own default)
  OPENLENS_EXTRA_ARGS  extra arguments, e.g. ``--min-gap 0.6 --keep-fillers``
  OPENLENS_TIMEOUT     seconds before giving up (default: 900)
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pipeline.logger import get_logger

log = get_logger("openlens")

DEFAULT_COMMAND = "voicecut"
DEFAULT_FORMATS = ("mp4", "srt")
DEFAULT_TIMEOUT = 900.0
SUMMARY_NAME = "summary.json"
SUBTITLE_FORMATS = ("srt", "vtt")
_TRUE = {"1", "true", "yes", "on"}

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


@dataclass(frozen=True)
class OpenLensResult:
    """What OpenLens produced for one video."""

    video: Path
    subtitles: Path | None
    summary_path: Path
    summary: dict[str, Any] = field(default_factory=dict)

    @property
    def removed_seconds(self) -> float:
        return float(self.summary.get("removed_duration") or 0.0)


def is_enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get("OPENLENS_ENABLED", "").strip().lower() in _TRUE


def parse_formats(value: str | None) -> list[str]:
    """``"srt, mp4,srt"`` -> ``["mp4", "srt"]``; mp4 always comes first."""
    formats = ["mp4"]
    raw = DEFAULT_FORMATS if value is None or not value.strip() else value.split(",")
    for item in raw:
        name = item.strip().lower()
        if name and name not in formats:
            formats.append(name)
    return formats


def _timeout(env: Mapping[str, str]) -> float:
    raw = env.get("OPENLENS_TIMEOUT", "").strip()
    if not raw:
        return DEFAULT_TIMEOUT
    try:
        value = float(raw)
    except ValueError:
        log.warning("OPENLENS_TIMEOUT=%r is not a number; using %ss.", raw, DEFAULT_TIMEOUT)
        return DEFAULT_TIMEOUT
    return value if value > 0 else DEFAULT_TIMEOUT


def resolve_command(env: Mapping[str, str] | None = None) -> list[str] | None:
    """The command that starts OpenLens, or None when it isn't installed."""
    env = os.environ if env is None else env
    raw = env.get("OPENLENS_COMMAND", "").strip() or DEFAULT_COMMAND
    try:
        parts = shlex.split(raw)
    except ValueError:
        log.warning("OPENLENS_COMMAND=%r can't be parsed.", raw)
        return None
    if not parts:
        return None
    exe = shutil.which(parts[0])
    if exe is None:
        return None
    return [exe, *parts[1:]]


def output_dir_for(video: Path) -> Path:
    return video.with_name(f"{video.stem}_openlens")


def build_args(video: Path, out_dir: Path, env: Mapping[str, str]) -> list[str]:
    args = [
        "cut",
        str(video),
        "--out",
        str(out_dir),
        "--formats",
        ",".join(parse_formats(env.get("OPENLENS_FORMATS"))),
        "-q",
    ]
    language = env.get("OPENLENS_LANGUAGE", "").strip()
    if language:
        args += ["--language", language]
    extra = env.get("OPENLENS_EXTRA_ARGS", "").strip()
    if extra:
        args += shlex.split(extra)
    return args


def _summary_path(stdout: str, out_dir: Path) -> Path:
    """OpenLens prints the summary path as its last stdout line in quiet mode."""
    lines = [line.strip() for line in (stdout or "").splitlines() if line.strip()]
    if lines:
        printed = Path(lines[-1])
        if printed.name == SUMMARY_NAME and printed.is_file():
            return printed
    return out_dir / SUMMARY_NAME


def read_result(summary_path: Path) -> OpenLensResult | None:
    """Turn OpenLens's summary.json into a result, or None if it's unusable."""
    try:
        summary = json.loads(summary_path.read_text())
    except (OSError, ValueError) as e:
        log.warning("OpenLens summary %s can't be read: %s", summary_path, e)
        return None
    if not isinstance(summary, dict):
        log.warning("OpenLens summary %s is not a JSON object.", summary_path)
        return None

    files = summary.get("files")
    if not isinstance(files, dict):
        files = {}

    def _existing(key: str) -> Path | None:
        value = files.get(key)
        if not isinstance(value, str) or not value:
            return None
        path = Path(value)
        if not path.is_absolute():
            path = summary_path.parent / path
        return path if path.is_file() and path.stat().st_size > 0 else None

    video = _existing("mp4")
    if video is None:
        log.warning("OpenLens wrote no usable MP4 (summary: %s).", summary_path)
        return None
    kept = summary.get("kept_duration")
    if isinstance(kept, (int, float)) and kept <= 0:
        log.warning("OpenLens kept nothing of the video; ignoring its output.")
        return None

    subtitles = next((p for p in (_existing(f) for f in SUBTITLE_FORMATS) if p), None)
    return OpenLensResult(
        video=video, subtitles=subtitles, summary_path=summary_path, summary=summary
    )


def run_openlens(
    video_path: str | Path,
    env: Mapping[str, str] | None = None,
    runner: Runner = subprocess.run,
) -> OpenLensResult | None:
    """Run OpenLens on ``video_path``; None means keep the original video."""
    env = os.environ if env is None else env
    if not is_enabled(env):
        return None

    video = Path(video_path)
    if not video.is_file():
        log.warning("OpenLens skipped: video not found at %s.", video)
        return None

    command = resolve_command(env)
    if command is None:
        log.warning(
            "OpenLens is turned on but %r isn't installed; keeping the original video.",
            env.get("OPENLENS_COMMAND", "").strip() or DEFAULT_COMMAND,
        )
        return None

    out_dir = output_dir_for(video)
    try:
        args = build_args(video, out_dir, env)
    except ValueError as e:
        log.warning("OPENLENS_EXTRA_ARGS can't be parsed (%s); keeping the original video.", e)
        return None

    log.info("OpenLens: cutting silences and fillers from %s", video.name)
    try:
        proc = runner(
            [*command, *args],
            capture_output=True,
            text=True,
            timeout=_timeout(env),
            check=False,
        )
    except subprocess.TimeoutExpired:
        log.warning("OpenLens timed out on %s; keeping the original video.", video.name)
        return None
    except OSError as e:
        log.warning("OpenLens couldn't start (%s); keeping the original video.", e)
        return None

    if proc.returncode != 0:
        detail = (proc.stderr or "").strip().splitlines()
        log.warning(
            "OpenLens failed (exit %s): %s; keeping the original video.",
            proc.returncode,
            detail[-1] if detail else "no error output",
        )
        return None

    result = read_result(_summary_path(proc.stdout, out_dir))
    if result is not None:
        log.info(
            "OpenLens: removed %.1fs; edited video %s%s",
            result.removed_seconds,
            result.video,
            f", subtitles {result.subtitles}" if result.subtitles else "",
        )
    return result


def apply_openlens(
    video_path: str | Path,
    env: Mapping[str, str] | None = None,
    runner: Runner = subprocess.run,
) -> str | Path:
    """Pipeline hook: the OpenLens-edited video's path, or ``video_path`` unchanged."""
    result = run_openlens(video_path, env=env, runner=runner)
    return str(result.video) if result else video_path
