"""Where viewers leave: retention curves mapped onto scenes, with a fake YouTube Analytics."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import run_channel
from channels import PSYCH, base, dropoff

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
TIMELINE = {
    "duration": 40.0,
    "scenes": [
        {"id": 1, "start": 0.0, "end": 10.0, "narration": "Hook line."},
        {"id": 2, "start": 10.0, "end": 20.0, "narration": "The slow middle part."},
        {"id": 3, "start": 20.0, "end": 30.0, "narration": "Example."},
        {"id": 4, "start": 30.0, "end": 40.0, "narration": "Takeaway."},
    ],
}


def _curve(drop_in_scene_2: float = 0.3):
    """100 points: 1.0 at the start, -0.2 over scene 1, a big drop over scene 2, then gentle."""
    rows = []
    for i in range(1, 101):
        x = i / 100
        if x <= 0.25:
            y = 1.0 - 0.2 * (x / 0.25)
        elif x <= 0.5:
            y = 0.8 - drop_in_scene_2 * ((x - 0.25) / 0.25)
        else:
            y = 0.8 - drop_in_scene_2 - 0.1 * ((x - 0.5) / 0.5)
        rows.append([round(x, 2), round(y, 4)])
    return rows


class _Call:
    def __init__(self, response):
        self.response = response

    def execute(self):
        return self.response


class _FakeAnalytics:
    def __init__(self, curves, fail_for=()):
        self.curves, self.fail_for, self.calls = curves, set(fail_for), []

    def reports(self):
        return self

    def query(self, **kwargs):
        self.calls.append(kwargs)
        vid = kwargs["filters"].split("==")[1]
        if vid in self.fail_for:
            raise RuntimeError("quota")
        heads = [{"name": "elapsedVideoTimeRatio"}, {"name": "audienceWatchRatio"}]
        return _Call({"columnHeaders": heads, "rows": self.curves.get(vid, [])})


@pytest.fixture
def tmp_root(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "ROOT", tmp_path)
    monkeypatch.delenv("PSYCH_YOUTUBE_TOKEN", raising=False)
    return tmp_path


def _upload(slug, video_id, publish_at="2026-12-01T17:00:00Z", timeline=True) -> Path:
    folder = PSYCH.data_dir / "videos" / slug
    folder.mkdir(parents=True)
    (folder / "metadata.json").write_text(json.dumps({"channel": "psych", "title": slug}))
    (folder / "upload.json").write_text(
        json.dumps({"channel": "psych", "video_id": video_id, "publish_at": publish_at})
    )
    if timeline:
        (folder / "timeline.json").write_text(json.dumps(TIMELINE))
    return folder


def test_watching_at_interpolates():
    curve = [(0.0, 1.0), (0.5, 0.6), (1.0, 0.4)]
    assert dropoff.watching_at(curve, 0.25) == pytest.approx(0.8)
    assert dropoff.watching_at(curve, 1.5) == 0.4
    assert dropoff.watching_at([], 0.5) is None


def test_map_scenes_names_the_weakest_scene():
    curve = [(x, y) for x, y in _curve()]
    mapped = dropoff.map_scenes(curve, TIMELINE)
    assert mapped["weakest_scene"] == 2
    scene2 = mapped["scenes"][1]
    assert scene2["drop"] == pytest.approx(30.0, abs=1)
    assert mapped["hook_hold"] == pytest.approx(94.0, abs=0.5)  # 3s of 40 is 7.5% in
    assert mapped["finished"] == pytest.approx(40.0, abs=1)
    assert dropoff.map_scenes([], TIMELINE) == {}


def test_summarize_averages_by_scene():
    a = {"hook_hold": 90.0, "scenes": [{"scene": 1, "drop": 10.0}, {"scene": 2, "drop": 30.0}]}
    b = {"hook_hold": 70.0, "scenes": [{"scene": 1, "drop": 20.0}, {"scene": 2, "drop": 10.0}]}
    s = dropoff.summarize([a, b])
    assert s["avg_hook_hold"] == 80.0
    assert s["avg_drop_by_scene"] == {1: 15.0, 2: 20.0}
    assert s["weakest_scene_overall"] == 2


def test_analyze_writes_files_and_skips_what_it_cannot_read(tmp_root):
    a = _upload("aaa", "AAA")
    _upload("bbb", "BBB")  # analytics fails for this one
    _upload("ccc", "CCC", timeline=False)
    _upload("ddd", "DDD", publish_at="2026-12-25T17:00:00Z")  # not public yet: not asked for
    _upload("eee", "EEE")  # no curve from YouTube yet
    client = _FakeAnalytics({"AAA": _curve(), "BBB": _curve()}, fail_for={"BBB"})

    report = dropoff.analyze(PSYCH, client, NOW)

    assert [r["video_id"] for r in report["results"]] == ["AAA"]
    whys = {s["title"]: s["why"] for s in report["skipped"]}
    assert whys["ccc"] == "no timeline.json"
    assert "quota" in whys["bbb"]
    assert whys["eee"] == "YouTube has no curve yet"
    assert "ddd" not in whys
    assert {c["filters"] for c in client.calls} == {"video==AAA", "video==BBB", "video==EEE"}
    saved = json.loads((a / dropoff.RETENTION_FILE).read_text())
    assert saved["weakest_scene"] == 2 and len(saved["curve"]) == 100
    assert (PSYCH.data_dir / dropoff.SUMMARY_FILE).exists()

    text = dropoff.format_report(report)
    assert "Scene 2 loses the most" in text
    assert 'weakest: scene 2 (-30.0) "The slow middle part."' in text
    assert "skipped: ccc (no timeline.json)" in text


def test_analyze_without_analytics_permission(tmp_root, monkeypatch):
    _upload("aaa", "AAA")
    monkeypatch.setattr(dropoff.analytics, "clients", lambda token: (object(), None))
    report = dropoff.analyze(PSYCH, None, NOW)
    assert "Sign in again with: python3 auth_youtube.py --channel psych" in report["note"]
    assert report["results"] == []


def test_cli_dropoff(tmp_root, monkeypatch, capsys):
    assert run_channel.main(["psych", "--dropoff"]) == 0
    assert "has no uploads yet" in capsys.readouterr().out
    _upload("aaa", "AAA")
    monkeypatch.setattr(run_channel, "login_problem", lambda channel: "")
    real = dropoff.analyze
    monkeypatch.setattr(
        run_channel.dropoff,
        "analyze",
        lambda channel: real(channel, _FakeAnalytics({"AAA": _curve()}), NOW),
    )
    assert run_channel.main(["psych", "--dropoff"]) == 0
    assert "Average watch ratio at 3 seconds" in capsys.readouterr().out


def test_rewatched_scenes_are_marked():
    curve = [(0.0, 1.0), (0.25, 1.3), (0.5, 0.9), (1.0, 0.5)]
    timeline = {
        "duration": 40,
        "scenes": [
            {"id": 1, "start": 0, "end": 20, "narration": "Hook"},
            {"id": 2, "start": 20, "end": 40, "narration": "Rest"},
        ],
    }
    mapped = dropoff.map_scenes(curve, timeline)
    assert [s["rewatched"] for s in mapped["scenes"]] == [True, False]
    text = dropoff.format_report(
        {"results": [{**mapped, "title": "T"}], "summary": dropoff.summarize([mapped])}
    )
    assert "rewatched (over 100%): scene 1" in text
    assert "still watching" not in text
