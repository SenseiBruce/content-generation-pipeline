"""Tests for the optional OpenLens editing step. No real media, network or OpenLens."""

import json
import subprocess
from pathlib import Path

import pytest

from pipeline import openlens

ON = {"OPENLENS_ENABLED": "1"}


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "story_final.mp4"
    path.write_bytes(b"not really a video")
    return path


@pytest.fixture
def installed(monkeypatch):
    """Pretend every command is installed at /opt/bin/<name>."""
    monkeypatch.setattr(openlens.shutil, "which", lambda name: f"/opt/bin/{name}")


def _fake_openlens(
    tmp_path: Path,
    *,
    formats=("mp4", "srt"),
    kept=12.5,
    returncode=0,
    print_summary=True,
    calls=None,
):
    """A stand-in for subprocess.run that writes what `voicecut cut` would."""

    def runner(cmd, **kwargs):
        if calls is not None:
            calls.append((cmd, kwargs))
        out_dir = Path(cmd[cmd.index("--out") + 1])
        if returncode != 0:
            return subprocess.CompletedProcess(cmd, returncode, "", "voicecut: ffmpeg failed\n")
        out_dir.mkdir(parents=True, exist_ok=True)
        files = {}
        for fmt in formats:
            path = out_dir / f"story_final.{fmt}"
            path.write_text("data")
            files[fmt] = str(path)
        summary_path = out_dir / "summary.json"
        summary_path.write_text(
            json.dumps(
                {
                    "duration": 15.0,
                    "kept_duration": kept,
                    "removed_duration": 15.0 - kept,
                    "files": files,
                }
            )
        )
        stdout = f"{summary_path}\n" if print_summary else ""
        return subprocess.CompletedProcess(cmd, 0, stdout, "")

    return runner


def _never_called(*args, **kwargs):
    raise AssertionError("OpenLens should not run")


# ── switched off ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("value", ["", "0", "false", "no", "off", "maybe"])
def test_off_unless_enabled(video, value):
    env = {"OPENLENS_ENABLED": value} if value else {}
    assert openlens.is_enabled(env) is False
    assert openlens.run_openlens(video, env=env, runner=_never_called) is None
    assert openlens.apply_openlens(video, env=env, runner=_never_called) is video


@pytest.mark.parametrize("value", ["1", "true", "YES", " on "])
def test_enabled_values(value):
    assert openlens.is_enabled({"OPENLENS_ENABLED": value}) is True


def test_reads_process_environment_by_default(monkeypatch, video):
    monkeypatch.delenv("OPENLENS_ENABLED", raising=False)
    assert openlens.apply_openlens(video, runner=_never_called) is video


# ── fails safely ────────────────────────────────────────────────────────────


def test_not_installed_keeps_original(monkeypatch, video):
    monkeypatch.setattr(openlens.shutil, "which", lambda name: None)
    assert openlens.apply_openlens(video, env=ON, runner=_never_called) is video


def test_missing_video_keeps_original(installed, tmp_path):
    missing = tmp_path / "nope.mp4"
    assert openlens.apply_openlens(missing, env=ON, runner=_never_called) is missing


def test_nonzero_exit_keeps_original(installed, video, tmp_path):
    runner = _fake_openlens(tmp_path, returncode=1)
    assert openlens.apply_openlens(video, env=ON, runner=runner) is video


def test_timeout_keeps_original(installed, video):
    def runner(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    assert openlens.apply_openlens(video, env=ON, runner=runner) is video


def test_start_error_keeps_original(installed, video):
    def runner(cmd, **kwargs):
        raise PermissionError("not executable")

    assert openlens.apply_openlens(video, env=ON, runner=runner) is video


def test_no_mp4_in_output_keeps_original(installed, video, tmp_path):
    runner = _fake_openlens(tmp_path, formats=("srt",))
    assert openlens.apply_openlens(video, env=ON, runner=runner) is video


def test_everything_cut_keeps_original(installed, video, tmp_path):
    runner = _fake_openlens(tmp_path, kept=0)
    assert openlens.apply_openlens(video, env=ON, runner=runner) is video


def test_bad_summary_keeps_original(installed, video):
    def runner(cmd, **kwargs):
        out_dir = Path(cmd[cmd.index("--out") + 1])
        out_dir.mkdir(parents=True)
        (out_dir / "summary.json").write_text("{not json")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert openlens.apply_openlens(video, env=ON, runner=runner) is video


def test_bad_extra_args_keep_original(installed, video):
    env = {**ON, "OPENLENS_EXTRA_ARGS": '--prompt "unclosed'}
    assert openlens.apply_openlens(video, env=env, runner=_never_called) is video


# ── success ─────────────────────────────────────────────────────────────────


def test_uses_cut_video_and_subtitles(installed, video, tmp_path):
    calls = []
    result = openlens.run_openlens(video, env=ON, runner=_fake_openlens(tmp_path, calls=calls))

    assert result is not None
    out_dir = tmp_path / "story_final_openlens"
    assert result.video == out_dir / "story_final.mp4"
    assert result.subtitles == out_dir / "story_final.srt"
    assert result.summary_path == out_dir / "summary.json"
    assert result.removed_seconds == pytest.approx(2.5)

    (cmd, kwargs) = calls[0]
    assert cmd[:3] == ["/opt/bin/voicecut", "cut", str(video)]
    assert cmd[cmd.index("--out") + 1] == str(out_dir)
    assert cmd[cmd.index("--formats") + 1] == "mp4,srt"
    assert "-q" not in cmd
    assert "--language" not in cmd
    assert kwargs["timeout"] == openlens.DEFAULT_TIMEOUT
    assert kwargs["check"] is False


def test_apply_returns_edited_path(installed, video, tmp_path):
    edited = openlens.apply_openlens(video, env=ON, runner=_fake_openlens(tmp_path))
    assert edited == str(tmp_path / "story_final_openlens" / "story_final.mp4")


def test_finds_summary_without_stdout(installed, video, tmp_path):
    runner = _fake_openlens(tmp_path, print_summary=False)
    result = openlens.run_openlens(video, env=ON, runner=runner)
    assert result is not None and result.video.name == "story_final.mp4"


def test_settings_are_passed_through(installed, video, tmp_path):
    calls = []
    env = {
        **ON,
        "OPENLENS_COMMAND": "python3 -m voicecut",
        "OPENLENS_FORMATS": "srt, vtt,srt",
        "OPENLENS_LANGUAGE": "en",
        "OPENLENS_EXTRA_ARGS": "--min-gap 0.6 --keep-fillers",
        "OPENLENS_TIMEOUT": "120",
    }
    result = openlens.run_openlens(
        video, env=env, runner=_fake_openlens(tmp_path, formats=("mp4", "vtt"), calls=calls)
    )

    assert result is not None and result.subtitles is not None
    assert result.subtitles.suffix == ".vtt"
    cmd, kwargs = calls[0]
    assert cmd[:4] == ["/opt/bin/python3", "-m", "voicecut", "cut"]
    assert cmd[cmd.index("--formats") + 1] == "mp4,srt,vtt"
    assert cmd[cmd.index("--language") + 1] == "en"
    assert cmd[-3:] == ["--min-gap", "0.6", "--keep-fillers"]
    assert kwargs["timeout"] == 120.0


@pytest.mark.parametrize("raw", ["soon", "-5", "0"])
def test_bad_timeout_falls_back(raw):
    assert openlens._timeout({"OPENLENS_TIMEOUT": raw}) == openlens.DEFAULT_TIMEOUT


def test_parse_formats_defaults_and_mp4_first():
    assert openlens.parse_formats(None) == ["mp4", "srt"]
    assert openlens.parse_formats("  ") == ["mp4", "srt"]
    assert openlens.parse_formats("fcpxml,MP4") == ["mp4", "fcpxml"]


def test_relative_paths_in_summary(tmp_path):
    (tmp_path / "cut.mp4").write_text("data")
    (tmp_path / "summary.json").write_text(json.dumps({"files": {"mp4": "cut.mp4"}}))
    result = openlens.read_result(tmp_path / "summary.json")
    assert result is not None
    assert result.video == tmp_path / "cut.mp4"
    assert result.subtitles is None
