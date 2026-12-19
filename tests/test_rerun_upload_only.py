"""rerun_approved.py --upload-only: send an already rendered finance video without rendering it again."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import rerun_approved
from agents import publisher
from tests.helpers import make_valid_script


@pytest.fixture
def dirs(tmp_path: Path, monkeypatch):
    approved, archive, output = (tmp_path / n for n in ("approved", "archive", "output"))
    approved.mkdir()
    output.mkdir()
    monkeypatch.setattr(rerun_approved, "APPROVED_DIR", approved)
    monkeypatch.setattr(rerun_approved, "ARCHIVE_DIR", archive)
    monkeypatch.setattr(rerun_approved, "OUTPUT_DIR", output)
    monkeypatch.delenv("OPENLENS_ENABLED", raising=False)
    return approved, archive, output


@pytest.fixture
def uploads(monkeypatch):
    calls: list[tuple[Path, dict, Path | None]] = []
    result = {"id": "vid123"}

    def fake_upload(video_path, script, thumbnail_path=None):
        calls.append((Path(video_path), script, thumbnail_path))
        return result["id"]

    monkeypatch.setattr(publisher, "upload_video", fake_upload)
    return calls, result


def _script(approved: Path, story_hash: str = "abc123") -> Path:
    script = make_valid_script()
    script.setdefault("metadata", {})["story_hash"] = story_hash
    path = approved / f"approved_{story_hash}.json"
    path.write_text(json.dumps(script), encoding="utf-8")
    return path


def _render(output: Path, name: str = "abc123_RBI_Rate_Shock_final.mp4") -> Path:
    video = output / name
    video.write_bytes(b"video")
    return video


# ── Finding the render ───────────────────────────────────────────────────


def test_rendered_video_picks_the_newest_render(dirs):
    _, _, output = dirs
    old = _render(output, "abc123_old_name_final.mp4")
    new = _render(output, "abc123_new_name_final.mp4")
    os.utime(old, (1_000, 1_000))
    _render(output, "zzz999_other_final.mp4")
    (output / "abc123_empty_final.mp4").write_bytes(b"")
    assert rerun_approved.rendered_video("abc123") == new
    assert rerun_approved.rendered_video("nope") is None
    assert rerun_approved.rendered_video("") is None


def test_list_marks_scripts_with_a_render(dirs):
    approved, _, output = dirs
    _script(approved, "abc123")
    _script(approved, "def456")
    video = _render(output)
    rows = {row["story_hash"]: row for row in rerun_approved.list_approved()}
    assert rows["abc123"]["rendered"] == video.name
    assert rows["def456"]["rendered"] is None


# ── Uploading it ─────────────────────────────────────────────────────────


def test_upload_only_sends_the_render_and_archives_the_script(dirs, uploads):
    approved, archive, output = dirs
    script_file = _script(approved)
    video = _render(output)
    thumb = output / f"{video.stem}_thumbnail.jpg"
    thumb.write_bytes(b"jpg")
    calls, _ = uploads

    assert rerun_approved.main(["abc123", "--upload-only"]) == 0

    assert len(calls) == 1
    sent, script, thumbnail = calls[0]
    assert sent == video
    assert script["metadata"]["story_hash"] == "abc123"
    assert thumbnail == thumb
    assert not script_file.exists()
    assert (archive / script_file.name).exists()


def test_upload_only_never_renders(dirs, uploads, monkeypatch):
    approved, _, output = dirs
    _script(approved)
    _render(output)
    monkeypatch.setattr(rerun_approved, "rerun", lambda *a, **k: pytest.fail("rendered again"))
    assert rerun_approved.main(["approved_abc123.json", "--upload-only"]) == 0


def test_upload_only_without_thumbnail_sends_none(dirs, uploads):
    approved, _, output = dirs
    _script(approved)
    _render(output)
    assert rerun_approved.upload_rendered("abc123") == 0
    assert uploads[0][0][2] is None


def test_upload_only_without_a_render_fails_and_keeps_the_script(dirs, uploads):
    approved, _, _ = dirs
    script_file = _script(approved)
    assert rerun_approved.upload_rendered("abc123") == 1
    assert uploads[0] == []
    assert script_file.exists()


def test_failed_upload_keeps_the_script_for_another_try(dirs, uploads):
    approved, archive, output = dirs
    script_file = _script(approved)
    _render(output)
    uploads[1]["id"] = None
    assert rerun_approved.upload_rendered("abc123") == 1
    assert script_file.exists()
    assert not (archive / script_file.name).exists()


def test_archived_script_is_not_sent_twice(dirs, uploads):
    approved, archive, output = dirs
    archive.mkdir()
    _script(archive)
    _render(output)
    assert rerun_approved.upload_rendered("abc123") == 1
    assert uploads[0] == []


def test_unknown_script(dirs, uploads):
    assert rerun_approved.upload_rendered("nothere") == 1
    assert uploads[0] == []


def test_openlens_cut_is_sent_when_openlens_is_on(dirs, uploads, monkeypatch):
    approved, _, output = dirs
    _script(approved)
    video = _render(output)
    cut_dir = output / f"{video.stem}_openlens"
    cut_dir.mkdir()
    cut = cut_dir / "final.mp4"
    cut.write_bytes(b"cut")
    (cut_dir / "summary.json").write_text(
        json.dumps({"files": {"mp4": "final.mp4"}, "kept_duration": 20.0}), encoding="utf-8"
    )
    monkeypatch.setenv("OPENLENS_ENABLED", "1")
    assert rerun_approved.upload_rendered("abc123") == 0
    assert uploads[0][0][0] == cut


def test_openlens_cut_is_ignored_when_openlens_is_off(dirs, uploads):
    approved, _, output = dirs
    _script(approved)
    video = _render(output)
    cut_dir = output / f"{video.stem}_openlens"
    cut_dir.mkdir()
    (cut_dir / "final.mp4").write_bytes(b"cut")
    assert rerun_approved.upload_rendered("abc123") == 0
    assert uploads[0][0][0] == video
