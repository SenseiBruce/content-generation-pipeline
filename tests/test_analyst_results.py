import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agents import analyst

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


class _Call:
    def __init__(self, result):
        self._result = result

    def execute(self):
        return self._result


class _List:
    def __init__(self, fn):
        self._fn = fn

    def list(self, **kwargs):
        return _Call(self._fn(**kwargs))


def _ts(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


class _FakeYouTube:
    def __init__(self, videos):
        # videos: list of (id, title, days_ago, views, likes, comments, tags)
        self.uploads = videos
        self.status = {}  # video id -> YouTube status block
        self.calls = []

    def channels(self):
        return _List(
            lambda **k: {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]}
        )

    def playlistItems(self):
        def fn(**k):
            assert k["playlistId"] == "UU1"
            return {
                "items": [
                    {
                        "snippet": {"title": t, "publishedAt": _ts(d)},
                        "contentDetails": {"videoId": i, "videoPublishedAt": _ts(d)},
                    }
                    for i, t, d, *_ in self.uploads
                ]
            }

        return _List(fn)

    def videos(self):
        def fn(**k):
            self.calls.append(k)
            wanted = k["id"].split(",")
            items = []
            for i, _t, _d, v, lk, c, tags in self.uploads:
                if i not in wanted:
                    continue
                items.append(
                    {
                        "id": i,
                        "snippet": {"tags": tags},
                        "status": self.status.get(i, {"privacyStatus": "public"}),
                        "statistics": {
                            "viewCount": str(v),
                            "likeCount": str(lk),
                            "commentCount": str(c),
                        },
                    }
                )
            return {"items": items}

        return _List(fn)


class _FakeAnalytics:
    def __init__(self, shares, fail=False):
        self.shares = shares
        self.fail = fail

    def reports(self):
        return self

    def query(self, **k):
        if self.fail:
            raise RuntimeError("analytics down")
        ids = k["filters"].split("==")[1].split(",")
        return _Call(
            {
                "columnHeaders": [
                    {"name": "video"},
                    {"name": "averageViewPercentage"},
                    {"name": "averageViewDuration"},
                ],
                "rows": [[i, self.shares[i], 20] for i in ids if i in self.shares],
            }
        )


VIDEOS = [
    ("a", "Income Tax Slabs Changed", 5, 1000, 50, 10, ["income tax", "budget"]),
    ("b", "Gold Price Rally", 6, 3000, 10, 1, ["gold", "commodities"]),
    ("c", "SIP Mistakes Beginners Make", 7, 500, 5, 0, ["mutual funds", "sip"]),
    ("d", "Brand New Upload", 0.5, 10, 0, 0, ["fresh"]),
]


def test_collect_ranks_live_videos_and_keeps_new_ones_unranked():
    yt = _FakeYouTube(VIDEOS)
    rows, with_retention = analyst.collect(yt, _FakeAnalytics({"a": 90, "b": 20, "c": 50}), NOW)
    assert with_retention is True
    live = [r for r in rows if r["live"]]
    assert [r["video_id"] for r in live] == ["a", "b", "c"]
    assert rows[-1]["video_id"] == "d" and rows[-1]["live"] is False
    assert "score" not in rows[-1] or rows[-1].get("score") is None
    assert live[0]["tags"] == ["income tax", "budget"]


def test_collect_without_analytics_ranks_on_counts():
    rows, with_retention = analyst.collect(_FakeYouTube(VIDEOS), None, NOW)
    assert with_retention is False
    assert [r["video_id"] for r in rows if r["live"]][0] == "b"


def test_collect_survives_analytics_failure():
    rows, with_retention = analyst.collect(_FakeYouTube(VIDEOS), _FakeAnalytics({}, fail=True), NOW)
    assert with_retention is False
    assert len(rows) == 4


def test_keywords_skip_stopwords_and_short_words():
    video = {"title": "Why India Shorts Tax", "tags": ["gold", "rbi", "news"]}
    assert analyst.keywords(video, 3, True) == ["gold"]
    assert analyst.keywords({"title": "Budget 2027 explained", "tags": []}, 0, True) == ["budget"]


def test_winners_and_losers_need_more_than_ten_videos():
    ranked = [{"title": f"Topic{i} words", "tags": [f"tag{i}"]} for i in range(5)]
    winners, losers = analyst.winners_and_losers(ranked)
    assert losers == []
    assert "tag0" in winners

    many = [{"title": f"Title{i}", "tags": [f"tag{i}", "shared"]} for i in range(12)]
    many[0]["tags"].append("shared")
    winners, losers = analyst.winners_and_losers(many)
    assert "tag11" in losers
    assert "shared" in losers and "shared" not in winners
    assert len(winners) <= 10


def test_save_videos_keeps_history(tmp_path: Path):
    path = tmp_path / "videos.json"
    row = {
        "video_id": "a",
        "title": "T",
        "published_at": _ts(3),
        "views": 10,
        "likes": 1,
        "comments": 0,
        "tags": [],
        "score": 5.0,
    }
    analyst.save_videos([row], NOW, path)
    analyst.save_videos([{**row, "views": 20}], NOW + timedelta(days=1), path)
    data = json.loads(path.read_text(encoding="utf-8"))
    entry = data["videos"]["a"]
    assert entry["views"] == 20
    assert [h["views"] for h in entry["history"]] == [10, 20]


def test_insights_name_the_best_video_and_who_holds_viewers():
    ranked = [
        {"title": "A", "views": 100, "avg_view_percentage": 80},
        {"title": "B", "views": 90, "avg_view_percentage": 40},
        {"title": "C", "views": 50, "avg_view_percentage": 95},
    ]
    lines = analyst.insights(ranked, True)
    assert lines[0].startswith('Best recent video: "A"') and "80% watched" in lines[0]
    assert lines[1].index('"C"') < lines[1].index('"A"')
    assert analyst.insights(ranked, False) == lines[:1]


def test_pull_and_analyze_writes_feedback_and_videos(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(analyst, "FEEDBACK_FILE", tmp_path / "feedback.json")
    monkeypatch.setattr(analyst, "VIDEOS_FILE", tmp_path / "analytics" / "videos.json")
    assert analyst.pull_and_analyze(_FakeYouTube(VIDEOS), _FakeAnalytics({"a": 90}), NOW) is True
    data = json.loads((tmp_path / "feedback.json").read_text(encoding="utf-8"))
    assert "income tax" in data["winning_keywords"]
    assert data["performance_insights"][0].startswith("Currently, topics related to")
    assert any("Best recent video" in line for line in data["performance_insights"])
    saved = json.loads((tmp_path / "analytics" / "videos.json").read_text(encoding="utf-8"))
    assert set(saved["videos"]) == {"a", "b", "c", "d"}


def test_pull_and_analyze_with_only_new_videos(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(analyst, "FEEDBACK_FILE", tmp_path / "feedback.json")
    monkeypatch.setattr(analyst, "VIDEOS_FILE", tmp_path / "videos.json")
    yt = _FakeYouTube([VIDEOS[3]])
    assert analyst.pull_and_analyze(yt, None, NOW) is False
    assert not (tmp_path / "feedback.json").exists()
    assert (tmp_path / "videos.json").exists()


def test_pull_and_analyze_without_token(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(analyst, "TOKEN_FILE", tmp_path / "missing.json")
    assert analyst.pull_and_analyze() is False


def test_scheduled_and_private_videos_stay_unranked():
    yt = _FakeYouTube(VIDEOS)
    yt.status = {
        "b": {"privacyStatus": "private", "publishAt": _ts(-2)},  # goes public in 2 days
        "c": {"privacyStatus": "private"},
    }
    rows, _ = analyst.collect(yt, None, NOW)
    live = [r["video_id"] for r in rows if r["live"]]
    assert live == ["a"]
    assert {r["video_id"] for r in rows} == {"a", "b", "c", "d"}
