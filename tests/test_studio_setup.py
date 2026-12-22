"""Setup checks: the FFmpeg that is picked, and what ``--check`` calls ready."""

import json
import stat
from pathlib import Path

import pytest

from studio import doctor, media, run
from studio.models import Scene, VideoPlan

KEYS = (
    "OPENROUTER_API_KEY ELEVENLABS_API_KEY STUDIO_VOICE KLING_API_KEY KLING_ACCESS_KEY "
    "KLING_SECRET_KEY RUNWARE_API_KEY FAL_KEY OPENAI_API_KEY GEMINI_API_KEY FFMPEG_BIN"
).split()


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)


def _fake_ffmpeg(folder: Path, libass: bool) -> Path:
    folder.mkdir(parents=True)
    line = (
        " ... ass               V->V       Render ASS subtitles" if libass else " ... scale V->V x"
    )
    for name in ("ffmpeg", "ffprobe"):
        path = folder / name
        path.write_text(f"#!/bin/sh\necho '{line}'\n")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return folder / "ffmpeg"


def test_ffmpeg_full_is_used_when_plain_one_lacks_libass(monkeypatch, tmp_path):
    plain = _fake_ffmpeg(tmp_path / "plain", libass=False)
    full = _fake_ffmpeg(tmp_path / "full", libass=True)
    monkeypatch.setenv("PATH", f"{plain.parent}:/bin:/usr/bin")
    monkeypatch.setattr(media, "FFMPEG_FULL_DIRS", (str(full.parent),))
    assert media.ffmpeg_bin() == str(full)
    assert media.ffprobe_bin() == str(full.parent / "ffprobe")
    assert media.can_burn_captions()
    monkeypatch.setenv("FFMPEG_BIN", str(plain))
    assert media.ffmpeg_bin() == str(plain)
    assert not media.can_burn_captions()


def test_missing_libass_fails_check_and_stops_render_before_paid_calls(monkeypatch, tmp_path):
    monkeypatch.setenv("FFMPEG_BIN", str(_fake_ffmpeg(tmp_path / "plain", libass=False)))
    check = doctor._ffmpeg()
    assert not check.ok and "ffmpeg-full" in check.detail

    def paid(*args, **kwargs):
        raise AssertionError("a provider was called")

    monkeypatch.setattr("studio.voice.synthesize", paid)
    monkeypatch.setattr("studio.visuals.generate_image", paid)
    plan = VideoPlan(title="Gold", scenes=[Scene(id=1, narration="Gold hit a record.")])
    with pytest.raises(media.MediaError, match="ffmpeg-full"):
        run.render(plan, tmp_path / "out", run.Options())


class Reply:
    def __init__(self, status: int, payload: dict):
        self.status_code = status
        self.payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


@pytest.mark.parametrize(
    "status, code, ok, words",
    [
        (200, 0, True, "key accepted"),
        (404, 1203, True, "key accepted"),
        (401, 1002, False, "key rejected"),
        (429, 1102, False, "no usable credit"),
        (503, 5001, False, "unexpected Kling reply"),
    ],
)
def test_kling_check_reads_the_service_code(monkeypatch, status, code, ok, words):
    monkeypatch.setenv("KLING_API_KEY", "k")
    monkeypatch.setattr("pipeline.http_client.get", lambda *a, **k: Reply(status, {"code": code}))
    check = doctor._kling()
    assert check.ok is ok and words in check.detail


def test_elevenlabs_key_without_permission_is_explained(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "e")
    reply = Reply(401, {"detail": {"status": "missing_permissions"}})
    monkeypatch.setattr("pipeline.http_client.get", lambda *a, **k: reply)
    assert "permission" in doctor._elevenlabs().detail


def test_report_names_the_free_stand_ins(monkeypatch):
    monkeypatch.setattr(doctor, "_ffmpeg", lambda: doctor.Check("assembly", "ffmpeg", True, "ok"))
    report = doctor.report(doctor.run_checks())
    assert "set ELEVENLABS_API_KEY" in report and "set KLING_API_KEY" in report
    assert report.endswith("free stand-ins for: voice, images, motion.")
    chosen = doctor.report(doctor.run_checks("edge", "pollinations", "kenburns"))
    assert chosen.endswith("Ready to make videos.")
