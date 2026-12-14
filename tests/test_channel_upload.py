"""Uploads for extra channels: own login, own time zone, never twice, never the finance token."""

import json
import os
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import auth_youtube
import run_channel
from agents import publisher
from channels import PSYCH, base


@pytest.fixture
def tmp_root(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "ROOT", tmp_path)
    monkeypatch.delenv("PSYCH_YOUTUBE_TOKEN", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    return tmp_path


def _video_folder(root: Path, channel: str = "psych") -> Path:
    folder = root / "video"
    folder.mkdir()
    (folder / "final.mp4").write_bytes(b"video")
    meta = {
        "channel": channel,
        "title": "Anchoring: the first number wins",
        "description": "Hook.\n\n#psychology",
        "tags": ["Shorts", "psychology"],
        "timezone": "America/New_York",
        "publish_slots": ["12:00", "15:00", "19:00"],
    }
    (folder / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


def _give_login(root: Path) -> Path:
    token = PSYCH.token_file
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text("{}", encoding="utf-8")
    return token


# ── Time zones and slots ─────────────────────────────────────────────────


def test_slot_to_utc_follows_daylight_saving():
    winter = publisher.slot_to_utc(datetime(2026, 1, 15), 12, 0, "America/New_York")
    summer = publisher.slot_to_utc(datetime(2026, 7, 15), 12, 0, "America/New_York")
    assert winter == datetime(2026, 1, 15, 17, 0, tzinfo=timezone.utc)
    assert summer == datetime(2026, 7, 15, 16, 0, tzinfo=timezone.utc)


def test_slot_to_utc_matches_the_india_slots():
    day = datetime(2026, 3, 1)
    for hour, minute in publisher.PREFERRED_SLOTS_IST:
        assert publisher.slot_to_utc(day, hour, minute) == publisher._ist_slot_to_utc(
            day, hour, minute
        )


def test_unknown_time_zone_falls_back_to_utc():
    got = publisher.slot_to_utc(datetime(2026, 1, 15), 9, 30, "Mars/Olympus")
    assert got == datetime(2026, 1, 15, 9, 30, tzinfo=timezone.utc)


def test_parse_slots():
    assert publisher.parse_slots(["19:00", "12:30", "bad", "25:00"]) == [(12, 30), (19, 0)]


def test_next_slot_skips_taken_ones(monkeypatch):
    day = datetime.now(timezone.utc) + timedelta(days=30)
    noon = publisher.slot_to_utc(day, 12, 0, "America/New_York")
    monkeypatch.setattr(publisher, "_fetch_occupied_slots", lambda yt: {noon})
    got = publisher._find_next_slot(
        object(), day.replace(hour=0, minute=0), [(12, 0), (15, 0)], "America/New_York"
    )
    expected = publisher.slot_to_utc(day, 15, 0, "America/New_York")
    assert got == expected.strftime("%Y-%m-%dT%H:%M:%SZ")


# ── The upload itself, against a fake YouTube ───────────────────────────


class _Request:
    def __init__(self, response):
        self.response = response

    def next_chunk(self):
        return None, self.response


class _Videos:
    def __init__(self, sink, response):
        self.sink, self.response = sink, response

    def insert(self, part, body, media_body):
        self.sink["body"] = body
        return _Request(self.response)


class _YouTube:
    def __init__(self, response=None):
        self.sink = {}
        self.response = response or {"id": "abc123XYZ_-", "kind": "youtube#video"}

    def videos(self):
        return _Videos(self.sink, self.response)


@pytest.fixture
def fake_google(monkeypatch):
    """Stand-ins for googleapiclient's upload helpers, which tests can't reach the network with."""
    http = types.ModuleType("googleapiclient.http")
    http.MediaFileUpload = lambda *a, **k: ("media", a, k)
    errors = types.ModuleType("googleapiclient.errors")

    class HttpError(Exception):
        pass

    errors.HttpError = HttpError
    pkg = types.ModuleType("googleapiclient")
    pkg.http, pkg.errors = http, errors
    monkeypatch.setitem(sys.modules, "googleapiclient", pkg)
    monkeypatch.setitem(sys.modules, "googleapiclient.http", http)
    monkeypatch.setitem(sys.modules, "googleapiclient.errors", errors)


def test_upload_channel_video_uses_channel_token_and_slots(tmp_path, monkeypatch, fake_google):
    yt = _YouTube()
    seen = {}

    def client(token_file):
        seen["token"] = token_file
        return yt

    monkeypatch.setattr(publisher, "_get_youtube_client", client)
    monkeypatch.setattr(publisher, "_fetch_occupied_slots", lambda youtube: set())
    meta = json.loads((_video_folder(tmp_path) / "metadata.json").read_text())
    token = tmp_path / "psych_token.json"

    result = publisher.upload_channel_video(tmp_path / "video" / "final.mp4", meta, token)

    assert seen["token"] == token
    assert result is not None and result["video_id"] == "abc123XYZ_-"
    body = yt.sink["body"]
    assert body["snippet"]["title"] == meta["title"]
    assert body["snippet"]["tags"] == ["Shorts", "psychology"]
    assert "capitalarchitects" not in body["snippet"]["tags"]  # no finance tags
    assert body["status"]["privacyStatus"] == "private"
    assert body["status"]["publishAt"] == result["publish_at"]
    at = datetime.fromisoformat(result["publish_at"].replace("Z", "+00:00"))
    local = at.astimezone(__import__("zoneinfo").ZoneInfo("America/New_York"))
    assert (local.hour, local.minute) in [(12, 0), (15, 0), (19, 0)]
    assert at > datetime.now(timezone.utc) + timedelta(hours=12)


def test_upload_channel_video_without_login_returns_none(tmp_path):
    meta = {"title": "x", "timezone": "UTC", "publish_slots": ["12:00"]}
    assert publisher.upload_channel_video(tmp_path / "v.mp4", meta, tmp_path / "none.json") is None


def test_upload_channel_video_rejects_bad_response(tmp_path, monkeypatch, fake_google):
    monkeypatch.setattr(publisher, "_get_youtube_client", lambda token: _YouTube({"oops": 1}))
    monkeypatch.setattr(publisher, "_fetch_occupied_slots", lambda youtube: set())
    meta = {"title": "x", "timezone": "UTC", "publish_slots": ["12:00"]}
    assert publisher.upload_channel_video(tmp_path / "v.mp4", meta, tmp_path / "t.json") is None


# ── Logins ───────────────────────────────────────────────────────────────


def test_channel_token_is_its_own(tmp_root, monkeypatch):
    assert PSYCH.token_file == tmp_root / "data/channels/psych/youtube_token.json"
    assert PSYCH.token_file != publisher.TOKEN_FILE
    monkeypatch.setenv("PSYCH_YOUTUBE_TOKEN", "/secure/psych.json")
    assert PSYCH.token_file == Path("/secure/psych.json")


def test_auth_youtube_token_path(tmp_root):
    assert auth_youtube.token_path() == auth_youtube.TOKEN_FILE
    assert auth_youtube.token_path("psych") == PSYCH.token_file
    assert auth_youtube.token_path("psych", Path("x.json")) == Path("x.json")
    with pytest.raises(KeyError):
        auth_youtube.token_path("nope")
    assert auth_youtube.main(["--channel", "nope"]) == 2


def test_auth_youtube_reads_token_path_from_env_file(tmp_root, monkeypatch):
    saved = []
    monkeypatch.setattr(auth_youtube, "PROJECT_ROOT", tmp_root)
    monkeypatch.setattr(auth_youtube, "authenticate", saved.append)
    (tmp_root / ".env").write_text(f"PSYCH_YOUTUBE_TOKEN={tmp_root / 'psych.json'}\n")
    try:
        assert auth_youtube.main(["--channel", "psych"]) == 0
        assert saved == [tmp_root / "psych.json"] == [PSYCH.token_file]
    finally:
        os.environ.pop("PSYCH_YOUTUBE_TOKEN", None)


def test_finance_token_is_refused(tmp_root, monkeypatch):
    monkeypatch.setenv("PSYCH_YOUTUBE_TOKEN", str(publisher.TOKEN_FILE))
    assert "finance channel's login" in run_channel.login_problem(PSYCH)


# ── run_channel.py --publish / --upload ──────────────────────────────────


def test_publish_without_login_says_how(tmp_root, capsys):
    folder = _video_folder(tmp_root)
    assert run_channel.main(["psych", "--publish", str(folder)]) == 4
    assert "python3 auth_youtube.py --channel psych" in capsys.readouterr().err
    assert not (folder / "upload.json").exists()


def test_publish_records_and_never_sends_twice(tmp_root, monkeypatch, capsys):
    folder = _video_folder(tmp_root)
    (folder / "thumbnail.jpg").write_bytes(b"jpg")
    token = _give_login(tmp_root)
    calls = []

    def fake_upload(video, meta, token_file, thumb):
        calls.append((video, meta["title"], token_file, thumb))
        return {"video_id": "vid42", "publish_at": "2026-12-15T17:00:00Z"}

    monkeypatch.setattr(publisher, "upload_channel_video", fake_upload)
    assert run_channel.main(["psych", "--publish", str(folder)]) == 0
    assert calls == [
        (folder / "final.mp4", "Anchoring: the first number wins", token, folder / "thumbnail.jpg")
    ]
    record = json.loads((folder / "upload.json").read_text())
    assert record["video_id"] == "vid42" and record["url"] == "https://youtu.be/vid42"
    assert record["publish_at"] == "2026-12-15T17:00:00Z"

    assert run_channel.main(["psych", "--publish", str(folder)]) == 0
    assert len(calls) == 1
    assert "Already uploaded" in capsys.readouterr().out


def test_publish_failure_records_nothing(tmp_root, monkeypatch):
    folder = _video_folder(tmp_root)
    _give_login(tmp_root)
    monkeypatch.setattr(publisher, "upload_channel_video", lambda *a: None)
    assert run_channel.main(["psych", "--publish", str(folder)]) == 5
    assert not (folder / "upload.json").exists()


def test_publish_refuses_another_channels_video(tmp_root):
    folder = _video_folder(tmp_root, channel="finance")
    _give_login(tmp_root)
    assert run_channel.main(["psych", "--publish", str(folder)]) == 2


def test_publish_needs_a_rendered_folder(tmp_root, tmp_path):
    assert run_channel.main(["psych", "--publish", str(tmp_path / "missing")]) == 2


def test_upload_without_login_stops_before_rendering(tmp_root, monkeypatch):
    def no_render(*a, **k):
        raise AssertionError("rendered without a login")

    monkeypatch.setattr(run_channel, "render", no_render)
    assert run_channel.main(["psych", "--no-llm", "--topic", "Anchoring", "--upload"]) == 4


def test_upload_after_render(tmp_root, monkeypatch):
    _give_login(tmp_root)

    class Result:
        final = Path("final.mp4")
        duration = 48.0

        class plan:  # noqa: N801 - mimics the attribute
            scenes = [1, 2, 3, 4]

    def fake_render(plan, folder, opts):
        (folder / "final.mp4").write_bytes(b"video")
        return Result()

    uploads = []
    monkeypatch.setattr(run_channel, "render", fake_render)
    monkeypatch.setattr(
        publisher,
        "upload_channel_video",
        lambda video, meta, token, thumb: (
            uploads.append(meta["channel"])
            or {"video_id": "v1", "publish_at": "2026-12-15T17:00:00Z"}
        ),
    )
    assert run_channel.main(["psych", "--no-llm", "--topic", "Anchoring", "--upload"]) == 0
    assert uploads == ["psych"]
    records = list((tmp_root / "data/channels/psych/videos").glob("*/upload.json"))
    assert len(records) == 1


def test_upload_channel_video_keeps_tags_within_youtube_limit(tmp_path, monkeypatch, fake_google):
    yt = _YouTube()
    monkeypatch.setattr(publisher, "_get_youtube_client", lambda token_file: yt)
    monkeypatch.setattr(publisher, "_fetch_occupied_slots", lambda youtube: set())
    meta = json.loads((_video_folder(tmp_path) / "metadata.json").read_text())
    meta["tags"] = [f"a long psychology tag {i}" for i in range(60)]
    meta["title"] = "Why we <anchor> on the first number " * 4
    result = publisher.upload_channel_video(tmp_path / "video" / "final.mp4", meta, tmp_path / "t")
    assert result is not None
    snippet = yt.sink["body"]["snippet"]
    assert len(snippet["title"]) <= 100 and "<" not in snippet["title"]
    from pipeline.youtube_meta import tags_length

    assert tags_length(snippet["tags"]) <= 500
