"""
agents/analyst.py

Autonomous Analyst: pulls the finance channel's YouTube results, ranks the
uploads, and updates analytics_feedback.json so the prioritizer favours topics
like the winners.

Each run reads the latest uploads (up to 50) with one request for their views,
likes and comments and, when the login includes the YouTube Analytics
permission, one request for how much of each video people watched. Videos
younger than two days are recorded but not ranked yet. Every video's numbers go
to data/analytics/videos.json, with a short history per video.

Scoring is shared with the extra channels (channels/analytics.py): views x share
watched, plus 5 per like and 10 per comment.
"""

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from dotenv import load_dotenv

from channels import analytics
from pipeline.logger import get_logger

log = get_logger("analyst")

PROJECT_ROOT = Path(__file__).parent.parent
load_dotenv(PROJECT_ROOT / ".env")

FEEDBACK_FILE = PROJECT_ROOT / "data" / "analytics_feedback.json"
VIDEOS_FILE = PROJECT_ROOT / "data" / "analytics" / "videos.json"
TOKEN_FILE = PROJECT_ROOT / "youtube_token.json"

MAX_VIDEOS = 50
MIN_AGE = timedelta(days=2)  # a newer video hasn't had time to find its audience
HISTORY_LIMIT = 60
STOPWORDS = {
    "this", "that", "with", "your", "what", "will", "from", "have", "just", "into",
    "about", "they", "them", "their", "there", "when", "were", "been", "more", "most",
    "than", "then", "here", "every", "after", "before", "should", "could", "would",
    "shorts", "india", "indian", "news", "today", "explained",
}  # fmt: skip


def _get_youtube_client() -> Tuple[Any, Any]:
    if not TOKEN_FILE.exists():
        log.warning("YouTube token missing; cannot auto-pull analytics.")
        return None, None
    return analytics.clients(TOKEN_FILE)


def _parse_time(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def latest_uploads(youtube: Any, limit: int = MAX_VIDEOS) -> List[Dict[str, Any]]:
    """The channel's most recent uploads: id, title and publish time."""
    ch_resp = youtube.channels().list(part="contentDetails", mine=True).execute()
    items = ch_resp.get("items") or []
    if not items:
        return []
    uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    resp = (
        youtube.playlistItems()
        .list(part="snippet,contentDetails", playlistId=uploads_id, maxResults=limit)
        .execute()
    )
    out = []
    for item in resp.get("items", []):
        details = item.get("contentDetails", {})
        snippet = item.get("snippet", {})
        out.append(
            {
                "video_id": str(details.get("videoId", "")),
                "title": str(snippet.get("title", "")),
                "published_at": str(
                    details.get("videoPublishedAt") or snippet.get("publishedAt") or ""
                ),
            }
        )
    return [v for v in out if v["video_id"]]


def fetch_details(youtube: Any, video_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    """Tags, privacy and any scheduled publish time for each video."""
    out: Dict[str, Dict[str, Any]] = {}
    for i in range(0, len(video_ids), analytics.BATCH):
        batch = video_ids[i : i + analytics.BATCH]
        resp = youtube.videos().list(part="snippet,status", id=",".join(batch)).execute()
        for item in resp.get("items", []):
            status = item.get("status", {}) or {}
            out[str(item.get("id"))] = {
                "tags": [str(t).lower() for t in item.get("snippet", {}).get("tags", [])],
                "privacy": str(status.get("privacyStatus") or "public"),
                "publish_at": str(status.get("publishAt") or ""),
            }
    return out


def _is_public(details: Dict[str, Any], now: datetime) -> bool:
    """False for a private video, including one scheduled to go public later.

    Until a scheduled upload goes public, YouTube reports its upload time as
    the publish time, so its early numbers would rank it unfairly low.
    """
    if details.get("privacy") == "private":
        return False
    when = _parse_time(str(details.get("publish_at") or ""))
    return when is None or when <= now


def collect(
    youtube: Any, analytics_client: Any = None, now: Optional[datetime] = None
) -> Tuple[List[Dict[str, Any]], bool]:
    """Every recent upload with its numbers (ranked ones first, best first) and
    whether watch share was known."""
    now = now or datetime.now(timezone.utc)
    uploads = latest_uploads(youtube)
    ids = [u["video_id"] for u in uploads]
    if not ids:
        return [], False
    counts = analytics.fetch_counts(youtube, ids)
    details = fetch_details(youtube, ids)
    retention: Dict[str, Dict[str, float]] = {}
    if analytics_client is not None:
        try:
            retention = analytics.fetch_retention(
                analytics_client, ids, date(2005, 2, 14), now.date()
            )
        except Exception as e:  # noqa: BLE001 - watch share is a bonus
            log.warning("YouTube Analytics failed (%s); ranking on views and likes", e)

    rows: List[Dict[str, Any]] = []
    for u in uploads:
        c = counts.get(u["video_id"])
        if c is None:
            continue
        d = details.get(u["video_id"], {})
        published = _parse_time(u["published_at"])
        r = retention.get(u["video_id"], {})
        rows.append(
            {
                **u,
                **c,
                "tags": d.get("tags", []),
                "avg_view_percentage": r.get("avg_view_percentage"),
                "avg_view_seconds": r.get("avg_view_seconds"),
                "live": published is not None and now - published >= MIN_AGE and _is_public(d, now),
            }
        )
    ranked = analytics.rank(rows)  # scores the live ones, best first
    return ranked["videos"] + [r for r in rows if not r["live"]], bool(retention)


def keywords(video: Dict[str, Any], from_tags: int, from_title: bool) -> List[str]:
    words = [str(t) for t in video.get("tags", [])[:from_tags]]
    if from_title:
        for word in re.findall(r"[A-Za-z][A-Za-z0-9&-]+", str(video.get("title", ""))):
            words.append(word.lower())
    return [w for w in words if len(w) > 3 and w not in STOPWORDS]


def winners_and_losers(ranked: List[Dict[str, Any]]) -> Tuple[List[str], List[str]]:
    """Keywords from the top five and, with more than ten videos, the bottom five."""
    winners: List[str] = []
    for v in ranked[:5]:
        winners.extend(keywords(v, 3, True))
    losers: List[str] = []
    if len(ranked) > 10:
        for v in ranked[-5:]:
            losers.extend(keywords(v, 2, False))
    losers = list(dict.fromkeys(losers))[:10]
    winners = [w for w in dict.fromkeys(winners) if w not in losers][:10]
    return winners, losers


def save_videos(rows: List[Dict[str, Any]], now: datetime, path: Optional[Path] = None) -> None:
    """Latest numbers per video, with a short history so trends show over time."""
    path = path or VIDEOS_FILE
    old: Any = {}
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            old = {}
    videos: Dict[str, Any] = old.get("videos", {}) if isinstance(old, dict) else {}
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    for r in rows:
        entry = videos.get(r["video_id"])
        history = entry.get("history", []) if isinstance(entry, dict) else []
        snap = {
            "views": r["views"],
            "likes": r["likes"],
            "comments": r["comments"],
            "avg_view_percentage": r.get("avg_view_percentage"),
        }
        videos[r["video_id"]] = {
            "title": r["title"],
            "published_at": r["published_at"],
            "tags": r.get("tags", []),
            **snap,
            "avg_view_seconds": r.get("avg_view_seconds"),
            "score": r.get("score"),
            "history": (history + [{"at": stamp, **snap}])[-HISTORY_LIMIT:],
        }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"updated_at": stamp, "videos": videos}, indent=2), encoding="utf-8")


def insights(ranked: List[Dict[str, Any]], with_retention: bool) -> List[str]:
    out: List[str] = []
    if ranked:
        top = ranked[0]
        share = (
            f", {top['avg_view_percentage']}% watched"
            if top.get("avg_view_percentage") is not None
            else ""
        )
        out.append(f'Best recent video: "{top["title"]}" ({top["views"]} views{share}).')
    if with_retention:
        held = [v for v in ranked if v.get("avg_view_percentage") is not None]
        if len(held) >= 3:
            held.sort(key=lambda v: v["avg_view_percentage"], reverse=True)
            out.append("Viewers stay longest on: " + "; ".join(f'"{v["title"]}"' for v in held[:3]))
    return out


def pull_and_analyze(
    youtube: Any = None, analytics_client: Any = None, now: Optional[datetime] = None
) -> bool:
    """
    1. Read the latest uploads and their numbers (and watch share when allowed).
    2. Rank them; save every video's numbers to data/analytics/videos.json.
    3. Extract winning vs. losing keywords and update analytics_feedback.json.

    ``now`` defaults to the current time; tests pass a fixed clock so a video's
    age doesn't depend on the day the suite runs.
    """
    log.info("=== Analyst: Pulling latest YouTube performance data ===")
    try:
        if youtube is None:
            youtube, analytics_client = _get_youtube_client()
        if not youtube:
            return False
        now = now or datetime.now(timezone.utc)
        rows, with_retention = collect(youtube, analytics_client, now)
        if not rows:
            log.info("No videos found on channel yet.")
            return False
        save_videos(rows, now)
        ranked = [r for r in rows if r.get("live")]
        if not ranked:
            log.info("No video is two days old yet; nothing to rank.")
            return False
        winners, losers = winners_and_losers(ranked)
        update_feedback(winners=winners, losers=losers, insights=insights(ranked, with_retention))
        log.info("Analytics loop complete. Winners: %s", ", ".join(winners))
        return True
    except Exception as e:  # noqa: BLE001 - the feedback loop must never stop a run
        log.error("Autonomous analysis failed: %s", e)
        return False


def update_feedback(
    winners: Optional[list] = None,
    losers: Optional[list] = None,
    insights: Optional[list] = None,
):
    """Update the analytics feedback file."""
    if not FEEDBACK_FILE.exists():
        data: dict[str, Any] = {
            "performance_insights": [],
            "winning_keywords": [],
            "losing_keywords": [],
        }
    else:
        with open(FEEDBACK_FILE, "r") as f:
            data = json.load(f)

    if winners:
        # Use more recent data primarily, but keep a rolling history
        data["winning_keywords"] = winners

    if losers:
        data["losing_keywords"] = losers

    data["last_updated"] = datetime.now().isoformat()
    lines: List[str] = []
    if winners:
        lines.append(
            "Currently, topics related to "
            f"{', '.join(winners[:3])} are driving the highest engagement."
        )
    lines.extend(insights or [])
    if lines:
        data["performance_insights"] = lines

    FEEDBACK_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(FEEDBACK_FILE, "w") as f:
        json.dump(data, f, indent=2)
    return True


if __name__ == "__main__":
    pull_and_analyze()
