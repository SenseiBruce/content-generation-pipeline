"""The upload queue: what's scheduled, what's waiting, and uploading the backlog a few at a time."""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import run_channel
from agents import publisher
from channels import PSYCH, base


@pytest.fixture
def tmp_root(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "ROOT", tmp_path)
    monkeypatch.delenv("PSYCH_YOUTUBE_TOKEN", raising=False)
    return tmp_path


def _login() -> None:
    PSYCH.token_file.parent.mkdir(parents=True, exist_ok=True)
    PSYCH.token_file.write_text("{}", encoding="utf-8")


def _video(root: Path, name: str, age_minutes: int, channel: str = "psych", **upload) -> Path:
    folder = root / "data/channels/psych/videos" / name
    folder.mkdir(parents=True)
    final = folder / "final.mp4"
    final.write_bytes(b"video")
    stamp = datetime.now().timestamp() - age_minutes * 60
    os.utime(final, (stamp, stamp))
    meta = {"channel": channel, "title": f"Title {name}", "timezone": "America/New_York"}
    (folder / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    if upload:
        (folder / "upload.json").write_text(json.dumps(upload), encoding="utf-8")
    return folder


def _iso(delta: timedelta) -> str:
    return (datetime.now(timezone.utc) + delta).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Which videos are waiting ─────────────────────────────────────────────


def test_waiting_videos_oldest_first_and_only_unsent(tmp_root):
    newer = _video(tmp_root, "b_newer", age_minutes=5)
    older = _video(tmp_root, "a_older", age_minutes=50)
    _video(tmp_root, "c_sent", age_minutes=90, video_id="v1", publish_at=_iso(timedelta(days=1)))
    _video(tmp_root, "d_other", age_minutes=99, channel="finance")
    plan_only = tmp_root / "data/channels/psych/videos/e_plan_only"
    plan_only.mkdir()
    (plan_only / "metadata.json").write_text("{}", encoding="utf-8")
    assert run_channel.waiting_videos(PSYCH) == [older, newer]


def test_waiting_videos_with_nothing_rendered(tmp_root):
    assert run_channel.waiting_videos(PSYCH) == []


# ── --queue ──────────────────────────────────────────────────────────────


def test_queue_lists_scheduled_in_channel_time_then_waiting(tmp_root, capsys):
    _video(tmp_root, "past", 30, video_id="v0", publish_at=_iso(timedelta(days=-2)))
    _video(
        tmp_root,
        "later",
        30,
        video_id="v2",
        url="https://youtu.be/v2",
        publish_at=_iso(timedelta(days=3)),
    )
    _video(
        tmp_root,
        "soon",
        30,
        video_id="v1",
        url="https://youtu.be/v1",
        publish_at="2099-01-02T17:00:00Z",
    )
    _video(tmp_root, "waiting", 10)
    assert run_channel.main(["psych", "--queue"]) == 0
    out = capsys.readouterr().out
    assert "Scheduled on YouTube: 2" in out
    assert out.index("https://youtu.be/v2") < out.index("https://youtu.be/v1")  # soonest first
    assert "Fri 02 Jan 12:00 EST" in out  # 17:00 UTC is noon in New York
    assert "Title past" not in out
    assert "Rendered, not uploaded: 1" in out and "Title waiting" in out
    assert "--publish-next 1" in out


def test_queue_caps_the_waiting_list(tmp_root, capsys):
    for i in range(23):
        _video(tmp_root, f"v{i:02d}", age_minutes=100 - i)
    assert run_channel.main(["psych", "--queue"]) == 0
    out = capsys.readouterr().out
    assert "Rendered, not uploaded: 23" in out and "... and 3 more" in out


# ── --publish-next ───────────────────────────────────────────────────────


def _fake_uploads(monkeypatch, fail_on: int | None = None) -> list:
    sent = []

    def fake(video, meta, token, thumb):
        if fail_on is not None and len(sent) == fail_on:
            return None
        sent.append(meta["title"])
        return {"video_id": f"id{len(sent)}", "publish_at": _iso(timedelta(days=len(sent)))}

    monkeypatch.setattr(publisher, "upload_channel_video", fake)
    return sent


def test_publish_next_sends_the_oldest_first(tmp_root, monkeypatch, capsys):
    _login()
    a = _video(tmp_root, "a", 300)
    b = _video(tmp_root, "b", 200)
    c = _video(tmp_root, "c", 100)
    sent = _fake_uploads(monkeypatch)
    assert run_channel.main(["psych", "--publish-next", "2"]) == 0
    assert sent == ["Title a", "Title b"]
    assert (a / "upload.json").exists() and (b / "upload.json").exists()
    assert not (c / "upload.json").exists()
    assert "Uploaded 2; 1 still waiting." in capsys.readouterr().out
    # The next run picks up where this one stopped.
    assert run_channel.main(["psych", "--publish-next", "5"]) == 0
    assert sent == ["Title a", "Title b", "Title c"]


def test_publish_next_stops_at_the_first_failure(tmp_root, monkeypatch, capsys):
    _login()
    _video(tmp_root, "a", 300)
    b = _video(tmp_root, "b", 200)
    _video(tmp_root, "c", 100)
    sent = _fake_uploads(monkeypatch, fail_on=1)
    assert run_channel.main(["psych", "--publish-next", "3"]) == 5
    assert sent == ["Title a"]
    assert not (b / "upload.json").exists()
    assert "Stopped after 1 upload(s); 2 still waiting." in capsys.readouterr().err


def test_publish_next_needs_a_login_before_anything(tmp_root, monkeypatch, capsys):
    _video(tmp_root, "a", 300)
    sent = _fake_uploads(monkeypatch)
    assert run_channel.main(["psych", "--publish-next", "1"]) == 4
    assert sent == [] and "auth_youtube.py --channel psych" in capsys.readouterr().err


def test_publish_next_with_nothing_waiting(tmp_root, capsys):
    assert run_channel.main(["psych", "--publish-next", "1"]) == 0
    assert "Nothing waiting" in capsys.readouterr().out


def test_publish_next_rejects_zero(tmp_root):
    assert run_channel.main(["psych", "--publish-next", "0"]) == 2


def test_publish_next_warns_about_the_daily_quota(tmp_root, monkeypatch, capsys):
    _login()
    _video(tmp_root, "a", 300)
    _fake_uploads(monkeypatch)
    assert run_channel.main(["psych", "--publish-next", "9"]) == 0
    assert "about 5 uploads a day" in capsys.readouterr().out


# ── Publish slots for a long queue ───────────────────────────────────────


def _taken_days(days: int, slots, tz: str) -> set:
    start = datetime.now(timezone.utc) + timedelta(days=1)
    taken = set()
    for offset in range(days):
        day = start + timedelta(days=offset)
        base_day = datetime(day.year, day.month, day.day)
        for hour, minute in slots:
            taken.add(publisher.slot_to_utc(base_day, hour, minute, tz))
    return taken


def test_a_full_week_queues_further_out_instead_of_doubling_up(monkeypatch):
    slots, tz = [(12, 0), (15, 0), (19, 0)], "America/New_York"
    taken = _taken_days(9, slots, tz)
    monkeypatch.setattr(publisher, "_fetch_occupied_slots", lambda yt: taken)
    start = datetime.now(timezone.utc) + timedelta(days=1)
    got = publisher._find_next_slot(object(), start, slots, tz)
    at = datetime.fromisoformat(got.replace("Z", "+00:00"))
    assert at not in taken
    assert at > max(taken)  # the first free slot after the nine full days


def test_slot_search_survives_a_youtube_error():
    class Broken:
        def channels(self):
            raise RuntimeError("HttpError 403: quotaExceeded")

    assert publisher._fetch_occupied_slots(Broken()) == set()
