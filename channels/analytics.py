"""How a channel's uploads are doing, and which concepts to lean on next.

Every upload leaves an ``upload.json`` in its video folder (see run_channel.py).
``refresh`` reads those, asks YouTube for each video's views, likes and comments
(YouTube Data API, the scopes the upload login already has) and, when the login
also allows it, how much of each video people watched (YouTube Analytics API,
``yt-analytics.readonly``). It writes ``stats.json`` next to each video and a
``performance.json`` for the channel, which ``channels/topics.py`` uses to steer
the next topic toward what works.

Score: views x share of the video watched, plus 5 per like and 10 per comment.
A video without a retention figure uses the channel's average share (or 50%).
Videos not public yet are listed but left out of the ranking.
"""

from __future__ import annotations

import json
import logging
import statistics
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from channels.base import Channel

log = logging.getLogger(__name__)

ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"
PERFORMANCE_FILE = "performance.json"
STATS_FILE = "stats.json"
HISTORY_LIMIT = 60  # snapshots kept per video in stats.json
BATCH = 50  # ids per YouTube request
DEFAULT_RETENTION = 50.0  # percent, when nothing is known
LIKE_WEIGHT, COMMENT_WEIGHT = 5, 10


# ── Finding uploads ──────────────────────────────────────────────────────


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _concept_for(folder: Path, channel: Channel) -> Tuple[str, Optional[str]]:
    """The concept (and trend) a video was about, from its own files or the channel state."""
    meta = _read_json(folder / "metadata.json")
    if meta.get("concept"):
        return str(meta["concept"]), (str(meta["trend"]) if meta.get("trend") else None)
    script = _read_json(folder / "script.json")
    for key in ("nlp_concept", "concept"):
        if script.get(key):
            return str(script[key]), None
    state = _read_json(channel.data_dir / "state.json")
    for used in state.get("used", []) if isinstance(state.get("used"), list) else []:
        video = str(used.get("video") or "")
        if video and Path(video).parent.name == folder.name and used.get("concept"):
            return str(used["concept"]), (str(used["trend"]) if used.get("trend") else None)
    return "", None


def find_uploads(channel: Channel) -> List[Dict[str, Any]]:
    """One entry per uploaded video of this channel, oldest folder name first."""
    rows: List[Dict[str, Any]] = []
    if not channel.data_dir.exists():
        return rows
    for record in sorted(channel.data_dir.rglob("upload.json")):
        data = _read_json(record)
        video_id = str(data.get("video_id") or "").strip()
        if not video_id or (data.get("channel") and data["channel"] != channel.key):
            continue
        folder = record.parent
        concept, trend = _concept_for(folder, channel)
        meta = _read_json(folder / "metadata.json")
        rows.append(
            {
                "video_id": video_id,
                "folder": folder,
                "title": str(meta.get("title") or folder.name),
                "concept": concept,
                "trend": trend,
                "publish_at": str(data.get("publish_at") or ""),
            }
        )
    return rows


# ── Talking to YouTube ───────────────────────────────────────────────────


def clients(token_file: Path) -> Tuple[Any, Any]:
    """(YouTube Data client, YouTube Analytics client or None) for a saved login."""
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    # No scopes argument: use exactly what the login was granted, so a refresh never
    # asks for more than the person agreed to.
    creds = Credentials.from_authorized_user_file(str(token_file))
    youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)
    granted = set(creds.scopes or [])
    analytics = None
    if ANALYTICS_SCOPE in granted:
        analytics = build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)
    return youtube, analytics


def _batches(items: List[str], size: int = BATCH) -> Iterable[List[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def fetch_counts(youtube: Any, video_ids: List[str]) -> Dict[str, Dict[str, int]]:
    """Views, likes and comments per video id. A deleted video is simply absent."""
    out: Dict[str, Dict[str, int]] = {}
    for batch in _batches(video_ids):
        resp = youtube.videos().list(part="statistics", id=",".join(batch)).execute()
        for item in resp.get("items", []):
            stats = item.get("statistics", {})
            out[str(item.get("id"))] = {
                "views": _int(stats.get("viewCount")),
                "likes": _int(stats.get("likeCount")),
                "comments": _int(stats.get("commentCount")),
            }
    return out


def fetch_retention(
    analytics: Any, video_ids: List[str], start: date, end: date
) -> Dict[str, Dict[str, float]]:
    """Average share watched (percent) and seconds watched per video, from YouTube Analytics."""
    out: Dict[str, Dict[str, float]] = {}
    for batch in _batches(video_ids):
        resp = (
            analytics.reports()
            .query(
                ids="channel==MINE",
                startDate=start.isoformat(),
                endDate=end.isoformat(),
                metrics="averageViewPercentage,averageViewDuration",
                dimensions="video",
                filters="video==" + ",".join(batch),
            )
            .execute()
        )
        names = [str(h.get("name")) for h in resp.get("columnHeaders", [])]
        for row in resp.get("rows", []) or []:
            cells = dict(zip(names, row))
            vid = str(cells.get("video", ""))
            if not vid:
                continue
            out[vid] = {
                "avg_view_percentage": round(float(cells.get("averageViewPercentage") or 0), 1),
                "avg_view_seconds": round(float(cells.get("averageViewDuration") or 0), 1),
            }
    return out


# ── Scoring ──────────────────────────────────────────────────────────────


def _is_live(publish_at: str, now: datetime) -> bool:
    if not publish_at:
        return True
    try:
        when = datetime.strptime(publish_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    return when <= now


def score(views: int, likes: int, comments: int, retention: float) -> float:
    return round(views * retention / 100 + LIKE_WEIGHT * likes + COMMENT_WEIGHT * comments, 1)


def rank(videos: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Score each live video and roll them up per concept, best first."""
    known = [v["avg_view_percentage"] for v in videos if v.get("avg_view_percentage") is not None]
    fallback = round(statistics.mean(known), 1) if known else DEFAULT_RETENTION
    live = [v for v in videos if v.get("live")]
    for v in live:
        pct = v.get("avg_view_percentage")
        v["score"] = score(
            v["views"], v["likes"], v["comments"], fallback if pct is None else float(pct)
        )
    live.sort(key=lambda v: v["score"], reverse=True)

    concepts: Dict[str, Dict[str, Any]] = {}
    for v in live:
        if not v.get("concept"):
            continue
        c = concepts.setdefault(v["concept"], {"videos": 0, "views": 0, "score": 0.0, "_pcts": []})
        c["videos"] += 1
        c["views"] += v["views"]
        c["score"] += v["score"]
        if v.get("avg_view_percentage") is not None:
            c["_pcts"].append(float(v["avg_view_percentage"]))
    for c in concepts.values():
        pcts = c.pop("_pcts")
        c["score"] = round(c["score"] / c["videos"], 1)  # average per video
        c["avg_view_percentage"] = round(statistics.mean(pcts), 1) if pcts else None
    ordered = dict(sorted(concepts.items(), key=lambda kv: kv[1]["score"], reverse=True))
    return {"assumed_retention": fallback, "videos": live, "concepts": ordered}


# ── Refresh and read back ────────────────────────────────────────────────


def _write_stats(folder: Path, snapshot: Dict[str, Any]) -> None:
    path = folder / STATS_FILE
    old = _read_json(path)
    raw = old.get("history")
    history: List[Any] = raw if isinstance(raw, list) else []
    history = (history + [snapshot])[-HISTORY_LIMIT:]
    path.write_text(json.dumps({**snapshot, "history": history}, indent=2), encoding="utf-8")


def refresh(
    channel: Channel,
    youtube: Any = None,
    analytics: Any = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Fetch fresh numbers for every upload and write stats.json and performance.json.

    Pass the clients in tests; otherwise they are built from the channel's own login.
    """
    now = now or datetime.now(timezone.utc)
    uploads = find_uploads(channel)
    if not uploads:
        return {"updated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "videos": [], "concepts": {}}
    if youtube is None:
        youtube, analytics = clients(channel.token_file)

    ids = [u["video_id"] for u in uploads]
    counts = fetch_counts(youtube, ids)
    retention: Dict[str, Dict[str, float]] = {}
    note = ""
    if analytics is None:
        note = (
            "No retention figures: the channel's login doesn't include YouTube Analytics. "
            f"Sign in again with: python3 auth_youtube.py --channel {channel.key}"
        )
    else:
        try:
            # Data for a day arrives a day or two late; ask for everything since 2005.
            retention = fetch_retention(analytics, ids, date(2005, 2, 14), now.date())
        except Exception as exc:  # noqa: BLE001 - retention is a bonus; counts still count
            log.warning("YouTube Analytics failed (%s); scoring on views alone", exc)
            note = f"YouTube Analytics failed: {exc}"

    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    videos: List[Dict[str, Any]] = []
    pending: List[Dict[str, Any]] = []
    for u in uploads:
        c = counts.get(u["video_id"])
        if c is None:  # deleted, or not visible to this login
            continue
        r = retention.get(u["video_id"], {})
        row = {
            "video_id": u["video_id"],
            "url": f"https://youtu.be/{u['video_id']}",
            "title": u["title"],
            "concept": u["concept"],
            "trend": u["trend"],
            "folder": str(u["folder"].relative_to(channel.data_dir)),
            "publish_at": u["publish_at"],
            "live": _is_live(u["publish_at"], now),
            **c,
            "avg_view_percentage": r.get("avg_view_percentage"),
            "avg_view_seconds": r.get("avg_view_seconds"),
        }
        _write_stats(
            u["folder"], {k: v for k, v in row.items() if k not in ("folder",)} | {"at": stamp}
        )
        (videos if row["live"] else pending).append(row)

    ranked = rank(videos)
    perf = {
        "channel": channel.key,
        "updated_at": stamp,
        "retention": bool(retention),
        "note": note,
        **ranked,
        "not_public_yet": pending,
    }
    channel.data_dir.mkdir(parents=True, exist_ok=True)
    (channel.data_dir / PERFORMANCE_FILE).write_text(json.dumps(perf, indent=2), encoding="utf-8")
    return perf


def load(channel: Channel, max_age_days: Optional[int] = None) -> Dict[str, Any]:
    """The last performance.json, or {} when missing, unreadable or older than max_age_days."""
    perf = _read_json(channel.data_dir / PERFORMANCE_FILE)
    if not perf or max_age_days is None:
        return perf
    try:
        when = datetime.strptime(str(perf.get("updated_at")), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return {}
    age = datetime.now(timezone.utc) - when.replace(tzinfo=timezone.utc)
    return perf if age <= timedelta(days=max_age_days) else {}


def best_and_worst(perf: Dict[str, Any], n: int = 5) -> Tuple[List[Dict[str, Any]], List[Dict]]:
    """Top and bottom concepts as small dicts for a prompt. Needs 3+ scored concepts."""
    items = [{"concept": k, **v} for k, v in (perf.get("concepts") or {}).items()]
    if len(items) < 3:
        return items, []
    keep = max(1, min(n, len(items) // 2))
    return items[:keep], items[-keep:][::-1]


def concept_order(perf: Dict[str, Any], concepts: List[str]) -> List[str]:
    """Concepts with results first (best score first), the rest in their own order."""
    scores = {k.lower(): v.get("score", 0) for k, v in (perf.get("concepts") or {}).items()}
    scored = sorted((c for c in concepts if c.lower() in scores), key=lambda c: -scores[c.lower()])
    return scored + [c for c in concepts if c.lower() not in scores]


def format_report(perf: Dict[str, Any], limit: int = 10) -> str:
    videos = perf.get("videos") or []
    pending = perf.get("not_public_yet") or []
    if not videos and not pending:
        return "No uploads found yet for this channel."
    lines = [f"Results as of {perf.get('updated_at', '?')} (UTC)"]
    if not perf.get("retention"):
        lines.append(f"Watch share assumed at {perf.get('assumed_retention', DEFAULT_RETENTION)}%.")
    for v in videos[:limit]:
        share = (
            f", {v['avg_view_percentage']}% watched"
            if v.get("avg_view_percentage") is not None
            else ""
        )
        lines.append(
            f"{v['score']:>8}  {v['views']} views, {v['likes']} likes{share}: "
            f"{v['title']} [{v.get('concept') or 'no concept'}]"
        )
    if len(videos) > limit:
        lines.append(f"... and {len(videos) - limit} more")
    best, worst = best_and_worst(perf, 3)
    if best and worst:
        lines.append("Leaning toward: " + ", ".join(b["concept"] for b in best))
        lines.append("Leaning away from: " + ", ".join(w["concept"] for w in worst))
    if pending:
        lines.append(f"{len(pending)} uploaded but not public yet.")
    if perf.get("note"):
        lines.append(str(perf["note"]))
    return "\n".join(lines)
