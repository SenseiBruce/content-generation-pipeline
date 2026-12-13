import json
import os
from datetime import datetime, timezone
from pathlib import Path

from scripts import videos_page


def _video(folder: Path, title: str, mtime: float, **extra) -> Path:
    folder.mkdir(parents=True)
    (folder / "final.mp4").write_bytes(b"\0")
    os.utime(folder / "final.mp4", (mtime, mtime))
    timeline = {"title": title, "duration": 42.4, "aspect_ratio": "9:16", "scenes": [{}, {}]}
    timeline.update(extra.pop("timeline", {}))
    (folder / "timeline.json").write_text(json.dumps(timeline))
    for name, data in extra.items():
        (folder / f"{name}.json").write_text(json.dumps(data))
    return folder


def _setup(tmp_path: Path):
    videos = tmp_path / "data" / "videos"
    channels = tmp_path / "data" / "channels"
    _video(
        videos / "rbi-rate",
        "RBI <cuts> rates",
        1_700_000_000,
        cost={"full_render": 1.25},
        timeline={"loudness": {"measured_lufs": -22.4}},
    )
    _video(
        channels / "psych" / "videos" / "anchoring",
        "Anchoring",
        1_700_100_000,
        metadata={"title": "Anchoring, explained", "channel_name": "Psychology Shorts"},
        upload={
            "video_id": "abc",
            "url": "https://youtu.be/abc",
            "publish_at": "2026-12-14T14:00:00Z",
        },
        stats={"views": 1200, "avg_view_percentage": 71.5},
    )
    (videos / "half-made").mkdir()
    (videos / "half-made" / "timeline.json").write_text("{}")  # no MP4: skipped
    return [videos, channels]


def test_collect_reads_each_folder_newest_first(tmp_path: Path):
    rows = videos_page.collect(_setup(tmp_path))
    assert [r["title"] for r in rows] == ["Anchoring, explained", "RBI <cuts> rates"]
    psych, finance = rows
    assert psych["uploaded"] is True and psych["views"] == 1200 and psych["watched_percent"] == 71.5
    assert psych["channel"] == "Psychology Shorts"
    assert finance["uploaded"] is False and finance["cost"] == 1.25
    assert finance["loudness_lufs"] == -22.4 and finance["scenes"] == 2
    assert finance["channel"] == "Finance (make_video)"


def test_page_escapes_and_links_relative(tmp_path: Path):
    roots = _setup(tmp_path)
    page = tmp_path / "data" / "videos.html"
    rows = videos_page.collect(roots)
    text = videos_page.render_page(rows, page, now=datetime(2026, 12, 14, tzinfo=timezone.utc))
    assert "RBI &lt;cuts&gt; rates" in text and "<cuts>" not in text
    assert 'src="videos/rbi-rate/final.mp4"' in text
    assert 'href="https://youtu.be/abc"' in text
    assert "2 videos, 1 not uploaded, $1.25 to make in all" in text
    assert "71% watched" in text or "72% watched" in text


def test_main_writes_page_and_json(tmp_path: Path, capsys):
    roots = _setup(tmp_path)
    out = tmp_path / "page.html"
    args = ["--out", str(out)] + [a for r in roots for a in ("--root", str(r))]
    assert videos_page.main(args) == 0
    assert out.exists() and "2 videos (1 not uploaded)" in capsys.readouterr().out
    assert videos_page.main(["--json", "--root", str(roots[0])]) == 0
    assert json.loads(capsys.readouterr().out)[0]["title"] == "RBI <cuts> rates"


def test_empty(tmp_path: Path):
    text = videos_page.render_page([], tmp_path / "p.html")
    assert "No rendered videos yet." in text
