"""Channel results: reading uploads, fake YouTube responses, scoring, and steering topics."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import run_channel
from channels import PSYCH, analytics, base, topics

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def tmp_root(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "ROOT", tmp_path)
    monkeypatch.delenv("PSYCH_YOUTUBE_TOKEN", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    return tmp_path


def _upload(
    slug: str, video_id: str, concept: str, publish_at: str = "2026-12-01T17:00:00Z"
) -> Path:
    folder = PSYCH.data_dir / "videos" / slug
    folder.mkdir(parents=True)
    (folder / "metadata.json").write_text(
        json.dumps({"channel": "psych", "title": f"Video {slug}", "concept": concept})
    )
    (folder / "upload.json").write_text(
        json.dumps({"channel": "psych", "video_id": video_id, "publish_at": publish_at})
    )
    return folder


class _Call:
    def __init__(self, response, sink=None, kwargs=None):
        self.response, self.sink, self.kwargs = response, sink, kwargs

    def execute(self):
        if self.sink is not None:
            self.sink.append(self.kwargs)
        return self.response


class _FakeYouTube:
    def __init__(self, stats):
        self.stats, self.calls = stats, []

    def videos(self):
        return self

    def list(self, part, id):
        self.calls.append(id)
        items = [{"id": v, "statistics": self.stats[v]} for v in id.split(",") if v in self.stats]
        return _Call({"items": items})


class _FakeAnalytics:
    def __init__(self, rows, fail=False):
        self.rows, self.fail, self.calls = rows, fail, []

    def reports(self):
        return self

    def query(self, **kwargs):
        if self.fail:
            raise RuntimeError("API not enabled")
        heads = [
            {"name": "video"},
            {"name": "averageViewPercentage"},
            {"name": "averageViewDuration"},
        ]
        return _Call({"columnHeaders": heads, "rows": self.rows}, self.calls, kwargs)


STATS = {
    "aaa": {"viewCount": "1000", "likeCount": "40", "commentCount": "5"},
    "bbb": {"viewCount": "3000", "likeCount": "10", "commentCount": "0"},
    "ccc": {"viewCount": "200", "likeCount": "1"},
    "ddd": {"viewCount": "0"},
}


def _three_uploads():
    _upload("one", "aaa", "The swish pattern")
    _upload("two", "bbb", "Future pacing")
    _upload("three", "ccc", "Meta states")


# ── Finding uploads ──────────────────────────────────────────────────────


def test_find_uploads_reads_concepts_from_files_and_state(tmp_root):
    _upload("one", "aaa", "The swish pattern")
    other = _upload("two", "bbb", "")
    (other / "script.json").write_text(json.dumps({"nlp_concept": "Anchoring"}))
    third = PSYCH.data_dir / "videos" / "three"
    third.mkdir()
    (third / "upload.json").write_text(json.dumps({"video_id": "ccc"}))
    state = {"used": [{"concept": "Meta states", "video": str(third / "final.mp4")}]}
    (PSYCH.data_dir / "state.json").write_text(json.dumps(state))
    (PSYCH.data_dir / "videos" / "junk").mkdir()
    (PSYCH.data_dir / "videos" / "junk" / "upload.json").write_text("not json")

    rows = {r["video_id"]: r["concept"] for r in analytics.find_uploads(PSYCH)}
    assert rows == {"aaa": "The swish pattern", "bbb": "Anchoring", "ccc": "Meta states"}


def test_no_uploads_means_nothing_to_fetch(tmp_root):
    assert analytics.find_uploads(PSYCH) == []
    perf = analytics.refresh(PSYCH, youtube=object(), now=NOW)
    assert perf["videos"] == []


# ── Refresh with fake YouTube ───────────────────────────────────────────


def test_refresh_scores_with_retention_and_writes_files(tmp_root):
    _three_uploads()
    yt = _FakeYouTube(STATS)
    rows = [["aaa", 80.0, 40.2], ["bbb", 20.0, 10.0], ["ccc", 60.0, 30.0]]
    an = _FakeAnalytics(rows)

    perf = analytics.refresh(PSYCH, youtube=yt, analytics=an, now=NOW)

    # 1000*0.8 + 5*40 + 10*5 = 1050; 3000*0.2 + 5*10 = 650; 200*0.6 + 5 = 125
    assert [v["video_id"] for v in perf["videos"]] == ["aaa", "bbb", "ccc"]
    assert [v["score"] for v in perf["videos"]] == [1050.0, 650.0, 125.0]
    assert list(perf["concepts"]) == ["The swish pattern", "Future pacing", "Meta states"]
    assert perf["retention"] is True and perf["note"] == ""
    assert sorted(an.calls[0]["filters"][7:].split(",")) == ["aaa", "bbb", "ccc"]
    assert an.calls[0]["endDate"] == "2026-12-20"

    saved = json.loads((PSYCH.data_dir / "performance.json").read_text())
    assert saved["videos"][0]["url"] == "https://youtu.be/aaa"
    stats = json.loads((PSYCH.data_dir / "videos" / "one" / "stats.json").read_text())
    assert stats["views"] == 1000 and stats["avg_view_percentage"] == 80.0
    assert len(stats["history"]) == 1

    analytics.refresh(PSYCH, youtube=yt, analytics=an, now=NOW)
    stats = json.loads((PSYCH.data_dir / "videos" / "one" / "stats.json").read_text())
    assert len(stats["history"]) == 2  # a time series builds up


def test_without_analytics_login_views_count_at_an_assumed_share(tmp_root):
    _three_uploads()
    perf = analytics.refresh(PSYCH, youtube=_FakeYouTube(STATS), analytics=None, now=NOW)
    assert perf["retention"] is False
    assert "auth_youtube.py --channel psych" in perf["note"]
    assert perf["assumed_retention"] == 50.0
    assert perf["videos"][0]["video_id"] == "bbb"  # 3000*0.5 + 50 = 1550
    assert "Watch share assumed at 50.0%" in analytics.format_report(perf)


def test_analytics_failure_still_scores_on_counts(tmp_root):
    _three_uploads()
    perf = analytics.refresh(
        PSYCH, youtube=_FakeYouTube(STATS), analytics=_FakeAnalytics([], fail=True), now=NOW
    )
    assert perf["retention"] is False and "API not enabled" in perf["note"]
    assert len(perf["videos"]) == 3


def test_missing_retention_uses_the_channel_average(tmp_root):
    _three_uploads()
    rows = [["aaa", 80.0, 40.0], ["bbb", 40.0, 20.0]]  # ccc has no row yet
    perf = analytics.refresh(
        PSYCH, youtube=_FakeYouTube(STATS), analytics=_FakeAnalytics(rows), now=NOW
    )
    assert perf["assumed_retention"] == 60.0
    ccc = next(v for v in perf["videos"] if v["video_id"] == "ccc")
    assert ccc["avg_view_percentage"] is None and ccc["score"] == 200 * 0.6 + 5


def test_scheduled_and_deleted_videos_are_not_ranked(tmp_root):
    _upload("one", "aaa", "The swish pattern")
    _upload("later", "ddd", "Future pacing", publish_at="2026-12-25T17:00:00Z")
    _upload("gone", "zzz", "Meta states")  # YouTube no longer returns it
    perf = analytics.refresh(PSYCH, youtube=_FakeYouTube(STATS), now=NOW)
    assert [v["video_id"] for v in perf["videos"]] == ["aaa"]
    assert [v["video_id"] for v in perf["not_public_yet"]] == ["ddd"]
    assert "1 uploaded but not public yet" in analytics.format_report(perf)


def test_requests_go_in_batches_of_fifty(tmp_root):
    for i in range(120):
        _upload(f"v{i:03}", f"id{i:03}", "Meta states")
    yt = _FakeYouTube({})
    analytics.refresh(PSYCH, youtube=yt, now=NOW)
    assert [len(c.split(",")) for c in yt.calls] == [50, 50, 20]


def test_clients_use_only_the_granted_scopes(tmp_root, monkeypatch):
    import sys
    import types

    built = []

    class _Creds:
        @staticmethod
        def from_authorized_user_file(path, scopes=None):
            assert scopes is None  # never ask a refresh for more than was granted
            data = json.loads(Path(path).read_text())
            return types.SimpleNamespace(scopes=data.get("scopes"))

    def _build(name, version, credentials, cache_discovery):
        built.append(name)
        return name

    monkeypatch.setitem(
        sys.modules, "google.oauth2.credentials", types.SimpleNamespace(Credentials=_Creds)
    )
    monkeypatch.setitem(
        sys.modules, "googleapiclient.discovery", types.SimpleNamespace(build=_build)
    )
    token = tmp_root / "token.json"
    token.write_text(json.dumps({"scopes": ["https://www.googleapis.com/auth/youtube.upload"]}))
    assert analytics.clients(token) == ("youtube", None)
    token.write_text(json.dumps({"scopes": [analytics.ANALYTICS_SCOPE]}))
    assert analytics.clients(token) == ("youtube", "youtubeAnalytics")


# ── Steering the next topic ─────────────────────────────────────────────


def _results(tmp_root):
    _three_uploads()
    rows = [["aaa", 80.0, 40.0], ["bbb", 20.0, 10.0], ["ccc", 60.0, 30.0]]
    return analytics.refresh(
        PSYCH, youtube=_FakeYouTube(STATS), analytics=_FakeAnalytics(rows), now=NOW
    )


def test_best_and_worst_need_enough_results(tmp_root):
    assert analytics.best_and_worst({}) == ([], [])
    perf = _results(tmp_root)
    best, worst = analytics.best_and_worst(perf)
    assert [b["concept"] for b in best] == ["The swish pattern"]
    assert [w["concept"] for w in worst] == ["Meta states"]


def test_picker_is_told_what_works(tmp_root, monkeypatch):
    perf = _results(tmp_root)
    perf["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (PSYCH.data_dir / "performance.json").write_text(json.dumps(perf))
    seen = {}

    def ask_json(system, user, temperature=0.0):
        seen["system"], seen["user"] = system, json.loads(user)
        return {"trend": None, "concept": "Sliding anchors", "angle": "x"}

    monkeypatch.setattr(topics.llm, "available", lambda: True)
    monkeypatch.setattr(topics.llm, "ask_json", ask_json)
    topic = topics.pick(PSYCH, trends=[])
    assert topic.concept == "Sliding anchors"
    assert seen["user"]["best_performers"][0] == {
        "concept": "The swish pattern",
        "videos": 1,
        "views": 1000,
        "watched_percent": 80.0,
    }
    assert seen["user"]["weakest"][0]["concept"] == "Meta states"
    assert "best performers" in seen["system"]


def test_stale_results_are_ignored(tmp_root, monkeypatch):
    _results(tmp_root)  # dated NOW = 2026-12-20; pretend it's months later
    perf = json.loads((PSYCH.data_dir / "performance.json").read_text())
    perf["updated_at"] = "2025-01-01T00:00:00Z"
    (PSYCH.data_dir / "performance.json").write_text(json.dumps(perf))
    assert analytics.load(PSYCH, 30) == {}
    assert analytics.load(PSYCH)["channel"] == "psych"


def test_new_cycle_starts_with_the_best_performers(tmp_root, monkeypatch):
    perf = _results(tmp_root)
    perf["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (PSYCH.data_dir / "performance.json").write_text(json.dumps(perf))
    state = {"used": [{"concept": c} for c in PSYCH.topics]}
    (PSYCH.data_dir / "state.json").write_text(json.dumps(state))
    order = topics.unused_concepts(PSYCH)
    assert order[:3] == ["The swish pattern", "Future pacing", "Meta states"]
    assert sorted(order) == sorted(PSYCH.topics)


# ── Command line ─────────────────────────────────────────────────────────


def test_cli_stats(tmp_root, monkeypatch, capsys):
    assert run_channel.main(["psych", "--stats"]) == 0
    assert "no uploads yet" in capsys.readouterr().out

    _three_uploads()
    assert run_channel.main(["psych", "--stats"]) == 4  # no login yet
    assert "auth_youtube.py --channel psych" in capsys.readouterr().err

    PSYCH.token_file.write_text("{}")
    monkeypatch.setattr(
        analytics, "clients", lambda token: (_FakeYouTube(STATS), _FakeAnalytics([]))
    )
    assert run_channel.main(["psych", "--stats"]) == 0
    out = capsys.readouterr().out
    assert "3000 views" in out and "Future pacing" in out

    def broken(token):
        raise OSError("token unreadable")

    monkeypatch.setattr(analytics, "clients", broken)
    assert run_channel.main(["psych", "--stats"]) == 5


def test_refresh_failure_never_stops_a_video(tmp_root, monkeypatch, capsys):
    _three_uploads()

    def broken(channel):
        raise OSError("offline")

    monkeypatch.setattr(analytics, "refresh", broken)
    run_channel.refresh_quietly(PSYCH)
    assert "picking a topic without them" in capsys.readouterr().err
