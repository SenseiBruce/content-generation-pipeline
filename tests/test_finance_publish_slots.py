"""Finance channel publish times: FINANCE_PUBLISH_SLOTS and FINANCE_PUBLISH_LEAD_HOURS."""

import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

from agents import publisher

# ── Reading the settings ─────────────────────────────────────────────────


def test_default_slots_when_unset():
    assert publisher.finance_publish_slots({}) == publisher.PREFERRED_SLOTS_IST


def test_slots_from_env_sorted_and_deduplicated():
    env = {"FINANCE_PUBLISH_SLOTS": "20:30, 08:00,13:00,08:00"}
    assert publisher.finance_publish_slots(env) == [(8, 0), (13, 0), (20, 30)]


def test_bad_slots_are_skipped_and_all_bad_keeps_defaults():
    assert publisher.finance_publish_slots({"FINANCE_PUBLISH_SLOTS": "9:15,25:00,noon"}) == [
        (9, 15)
    ]
    assert publisher.finance_publish_slots({"FINANCE_PUBLISH_SLOTS": "noon, 24:00"}) == (
        publisher.PREFERRED_SLOTS_IST
    )


def test_lead_hours():
    assert publisher.finance_lead_hours({}) is None
    assert publisher.finance_lead_hours({"FINANCE_PUBLISH_LEAD_HOURS": "2"}) == 2.0
    assert publisher.finance_lead_hours({"FINANCE_PUBLISH_LEAD_HOURS": "0.5"}) == 0.5
    assert publisher.finance_lead_hours({"FINANCE_PUBLISH_LEAD_HOURS": "0"}) == 0.0
    for bad in ("soon", "-1", "nan", "inf", "100000"):
        assert publisher.finance_lead_hours({"FINANCE_PUBLISH_LEAD_HOURS": bad}) is None


# ── not_before in the slot search ────────────────────────────────────────


def test_not_before_skips_earlier_slots_that_day(monkeypatch):
    monkeypatch.setattr(publisher, "_fetch_occupied_slots", lambda yt: set())
    day = datetime.now(timezone.utc) + timedelta(days=10)
    base = datetime(day.year, day.month, day.day)
    slots = [(8, 0), (13, 0), (20, 30)]
    start = base.replace(tzinfo=timezone.utc)
    # Without not_before the day's first slot is taken.
    first = publisher._find_next_slot(object(), start, slots)
    assert first == publisher.slot_to_utc(base, 8, 0).strftime("%Y-%m-%dT%H:%M:%SZ")
    # Not before 13:00 IST that day: the 13:00 slot.
    cutoff = publisher.slot_to_utc(base, 12, 59)
    got = publisher._find_next_slot(object(), cutoff, slots, not_before=cutoff)
    assert got == publisher.slot_to_utc(base, 13, 0).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── upload_video uses them ───────────────────────────────────────────────


class _Request:
    def next_chunk(self):
        return None, {"id": "fin123", "kind": "v"}


class _YouTube:
    def __init__(self):
        self.body = None

    def videos(self):
        yt = self

        def insert(part, body, media_body):
            yt.body = body
            return _Request()

        return types.SimpleNamespace(insert=insert)


@pytest.fixture
def youtube(monkeypatch):
    http = types.ModuleType("googleapiclient.http")
    http.MediaFileUpload = lambda *a, **k: "media"
    errors = types.ModuleType("googleapiclient.errors")
    errors.HttpError = type("HttpError", (Exception,), {})
    pkg = types.ModuleType("googleapiclient")
    pkg.http, pkg.errors = http, errors
    monkeypatch.setitem(sys.modules, "googleapiclient", pkg)
    monkeypatch.setitem(sys.modules, "googleapiclient.http", http)
    monkeypatch.setitem(sys.modules, "googleapiclient.errors", errors)
    yt = _YouTube()
    monkeypatch.setattr(publisher, "_get_youtube_client", lambda *a, **k: yt)
    monkeypatch.setattr(publisher, "_fetch_occupied_slots", lambda y: set())
    monkeypatch.setenv("UPLOAD_CAPTIONS", "0")  # captions are another PR's concern
    for name in ("FINANCE_PUBLISH_SLOTS", "FINANCE_PUBLISH_LEAD_HOURS"):
        monkeypatch.delenv(name, raising=False)
    return yt


def _publish_at(yt) -> datetime:
    return datetime.fromisoformat(yt.body["status"]["publishAt"].replace("Z", "+00:00"))


def _ist(at: datetime) -> tuple[int, int]:
    local = at + timedelta(hours=5, minutes=30)
    return local.hour, local.minute


SCRIPT = {"title": "RBI holds the repo rate", "project_name": "rbi"}


# Uploads at 8:30 AM and 8:06 PM IST (CI's scheduled run failed at the second
# when these tests read the real clock): both publish from the next IST day.
UPLOAD_TIMES = [
    datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc),
    datetime(2026, 12, 21, 14, 36, tzinfo=timezone.utc),
]


def _freeze(monkeypatch, now: datetime) -> None:
    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is None else now.astimezone(tz)

    monkeypatch.setattr(publisher, "datetime", _Clock)


@pytest.mark.parametrize("now", UPLOAD_TIMES)
def test_upload_uses_custom_slots(tmp_path, youtube, monkeypatch, now):
    _freeze(monkeypatch, now)
    monkeypatch.setenv("FINANCE_PUBLISH_SLOTS", "09:45,17:15")
    assert publisher.upload_video(tmp_path / "v.mp4", SCRIPT) == "fin123"
    # 09:45 IST on Dec 22, the next day's first custom slot
    assert _publish_at(youtube) == datetime(2026, 12, 22, 4, 15, tzinfo=timezone.utc)


@pytest.mark.parametrize("now", UPLOAD_TIMES)
def test_upload_default_is_unchanged(tmp_path, youtube, monkeypatch, now):
    _freeze(monkeypatch, now)
    assert publisher.upload_video(tmp_path / "v.mp4", SCRIPT) == "fin123"
    # 07:30 IST on Dec 22, the next day's first default slot
    assert _publish_at(youtube) == datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc)


def test_upload_with_short_lead_can_publish_today(tmp_path, youtube, monkeypatch):
    monkeypatch.setenv("FINANCE_PUBLISH_LEAD_HOURS", "1")
    # A slot every hour of the day, so one always falls within the next two hours.
    monkeypatch.setenv("FINANCE_PUBLISH_SLOTS", ",".join(f"{h:02d}:00" for h in range(24)))
    assert publisher.upload_video(tmp_path / "v.mp4", SCRIPT) == "fin123"
    at = _publish_at(youtube)
    now = datetime.now(timezone.utc)
    assert now + timedelta(hours=1) <= at <= now + timedelta(hours=2, minutes=1)
