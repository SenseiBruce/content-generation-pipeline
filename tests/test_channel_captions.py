"""Captions on YouTube: each upload gets its own captions.srt as a caption track, once."""

import json
import sys
import types
from pathlib import Path

import pytest

import run_channel
from agents import publisher
from channels import PSYCH, base

SRT = "1\n00:00:00,000 --> 00:00:01,500\nThe first number wins\n"


class _Call:
    def __init__(self, result):
        self.result = result

    def execute(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class _Captions:
    def __init__(self, yt):
        self.yt = yt

    def list(self, part, videoId):
        self.yt.listed.append(videoId)
        return _Call({"items": self.yt.tracks.get(videoId, [])})

    def insert(self, part, body, media_body):
        self.yt.inserted.append((body, media_body))
        return _Call(self.yt.insert_result)


class _YouTube:
    def __init__(self, tracks=None, insert_result=None):
        self.tracks = tracks or {}
        self.insert_result = {"id": "cap1"} if insert_result is None else insert_result
        self.listed, self.inserted = [], []

    def captions(self):
        return _Captions(self)


@pytest.fixture
def fake_google(monkeypatch):
    http = types.ModuleType("googleapiclient.http")
    http.MediaFileUpload = lambda path, mimetype=None: ("media", path, mimetype)
    pkg = types.ModuleType("googleapiclient")
    pkg.http = http
    monkeypatch.setitem(sys.modules, "googleapiclient", pkg)
    monkeypatch.setitem(sys.modules, "googleapiclient.http", http)


@pytest.fixture
def tmp_root(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "ROOT", tmp_path)
    monkeypatch.delenv("PSYCH_YOUTUBE_TOKEN", raising=False)
    token = PSYCH.token_file
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text("{}", encoding="utf-8")
    return tmp_path


def _srt(tmp_path: Path, text: str = SRT) -> Path:
    path = tmp_path / "captions.srt"
    path.write_text(text, encoding="utf-8")
    return path


# ── publisher.add_caption_track ───────────────────────────────────────────


def test_adds_the_srt_as_an_english_track(tmp_path, fake_google):
    yt = _YouTube()
    srt = _srt(tmp_path)
    assert publisher.add_caption_track("vid1", srt, youtube=yt) == "added"
    body, media = yt.inserted[0]
    assert body["snippet"] == {
        "videoId": "vid1",
        "language": "en",
        "name": "English",
        "isDraft": False,
    }
    assert media == ("media", str(srt), "application/octet-stream")


def test_automatic_captions_do_not_count_as_a_track(tmp_path, fake_google):
    yt = _YouTube(tracks={"vid1": [{"snippet": {"trackKind": "asr", "language": "en"}}]})
    assert publisher.add_caption_track("vid1", _srt(tmp_path), youtube=yt) == "added"
    assert len(yt.inserted) == 1


def test_never_adds_a_second_copy(tmp_path, fake_google):
    yt = _YouTube(tracks={"vid1": [{"snippet": {"trackKind": "standard", "language": "en-US"}}]})
    assert publisher.add_caption_track("vid1", _srt(tmp_path), youtube=yt) == "exists"
    assert yt.inserted == []


def test_a_track_in_another_language_is_not_ours(tmp_path, fake_google):
    yt = _YouTube(tracks={"vid1": [{"snippet": {"trackKind": "standard", "language": "es"}}]})
    assert publisher.add_caption_track("vid1", _srt(tmp_path), youtube=yt) == "added"


def test_a_refusal_is_logged_not_raised(tmp_path, fake_google):
    yt = _YouTube(insert_result=RuntimeError("403 forbidden"))
    assert publisher.add_caption_track("vid1", _srt(tmp_path), youtube=yt) == "failed"


def test_missing_or_empty_srt_is_not_sent(tmp_path, fake_google):
    yt = _YouTube()
    assert publisher.add_caption_track("vid1", tmp_path / "none.srt", youtube=yt) == "failed"
    assert publisher.add_caption_track("vid1", _srt(tmp_path, "  \n"), youtube=yt) == "failed"
    assert yt.listed == [] and yt.inserted == []


def test_without_a_login_it_fails_quietly(tmp_path):
    srt = _srt(tmp_path)
    assert publisher.add_caption_track("vid1", srt, tmp_path / "no_token.json") == "failed"


# ── run_channel.py: on upload, and --add-captions for older uploads ──────


def _folder(root: Path, name: str, captions: bool = True, record: dict | None = None) -> Path:
    folder = root / "data/channels/psych/videos" / name
    folder.mkdir(parents=True)
    (folder / "final.mp4").write_bytes(b"video")
    meta = {"channel": "psych", "title": f"Video {name}", "timezone": "UTC"}
    (folder / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    if captions:
        _srt(folder)
    if record is not None:
        (folder / "upload.json").write_text(json.dumps(record), encoding="utf-8")
    return folder


def test_publish_adds_captions_and_records_it(tmp_root, monkeypatch, capsys):
    folder = _folder(tmp_root, "anchoring")
    sent = []
    monkeypatch.setattr(
        publisher,
        "upload_channel_video",
        lambda video, meta, token, thumb: {"video_id": "v9", "publish_at": "2026-12-20T17:00:00Z"},
    )
    monkeypatch.setattr(
        publisher,
        "add_caption_track",
        lambda video_id, srt, token: sent.append((video_id, srt, token)) or "added",
    )
    assert run_channel.main(["psych", "--publish", str(folder)]) == 0
    assert sent == [("v9", folder / "captions.srt", PSYCH.token_file)]
    record = json.loads((folder / "upload.json").read_text())
    assert record["video_id"] == "v9" and record["captions"] == "added"
    assert "Captions added" in capsys.readouterr().out


def test_failed_captions_keep_the_upload(tmp_root, monkeypatch, capsys):
    folder = _folder(tmp_root, "anchoring")
    monkeypatch.setattr(
        publisher,
        "upload_channel_video",
        lambda *a: {"video_id": "v9", "publish_at": "2026-12-20T17:00:00Z"},
    )
    monkeypatch.setattr(publisher, "add_caption_track", lambda *a: "failed")
    assert run_channel.main(["psych", "--publish", str(folder)]) == 0
    record = json.loads((folder / "upload.json").read_text())
    assert record["video_id"] == "v9" and record["captions"] == "failed"
    assert "--add-captions" in capsys.readouterr().out


def test_publish_without_captions_file_sends_none(tmp_root, monkeypatch):
    folder = _folder(tmp_root, "anchoring", captions=False)
    monkeypatch.setattr(
        publisher,
        "upload_channel_video",
        lambda *a: {"video_id": "v9", "publish_at": "2026-12-20T17:00:00Z"},
    )

    def boom(*a):
        raise AssertionError("no captions.srt, nothing to send")

    monkeypatch.setattr(publisher, "add_caption_track", boom)
    assert run_channel.main(["psych", "--publish", str(folder)]) == 0
    assert "captions" not in json.loads((folder / "upload.json").read_text())


def test_add_captions_backfills_only_what_is_missing(tmp_root, monkeypatch, capsys):
    _folder(tmp_root, "a_done", record={"channel": "psych", "video_id": "v1", "captions": "added"})
    old = _folder(tmp_root, "b_old", record={"channel": "psych", "video_id": "v2"})
    _folder(tmp_root, "c_nofile", captions=False, record={"channel": "psych", "video_id": "v3"})
    retry = _folder(
        tmp_root, "d_retry", record={"channel": "psych", "video_id": "v4", "captions": "failed"}
    )
    _folder(tmp_root, "e_not_uploaded")
    sent = []
    monkeypatch.setattr(
        publisher,
        "add_caption_track",
        lambda video_id, srt, token: sent.append(video_id) or "added",
    )
    assert run_channel.main(["psych", "--add-captions"]) == 0
    assert sent == ["v2", "v4"]
    for folder in (old, retry):
        assert json.loads((folder / "upload.json").read_text())["captions"] == "added"
    out = capsys.readouterr().out
    assert "2 added, 1 already there, 0 failed, 1 without captions.srt" in out


def test_add_captions_reports_failures(tmp_root, monkeypatch):
    _folder(tmp_root, "b_old", record={"channel": "psych", "video_id": "v2"})
    monkeypatch.setattr(publisher, "add_caption_track", lambda *a: "failed")
    assert run_channel.main(["psych", "--add-captions"]) == 5


def test_add_captions_needs_the_channel_login(tmp_root, capsys):
    _folder(tmp_root, "b_old", record={"channel": "psych", "video_id": "v2"})
    PSYCH.token_file.unlink()
    assert run_channel.main(["psych", "--add-captions"]) == 4
    assert "auth_youtube.py --channel psych" in capsys.readouterr().err


def test_add_captions_with_no_uploads(tmp_root, capsys):
    assert run_channel.main(["psych", "--add-captions"]) == 0
    assert "no uploads yet" in capsys.readouterr().out
