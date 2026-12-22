"""Where viewers leave: YouTube's audience-retention curve, mapped onto the script's scenes.

For each public upload, YouTube Analytics gives the audience watch ratio at
100 points through the video (``audienceWatchRatio`` by
``elapsedVideoTimeRatio``): how many times that moment was played, divided by
the video's views. It is close to the share of viewers still watching, but it
goes above 100% where people rewind and watch a part again, so the report
calls it the watch ratio and marks those moments as rewatched. The render's
``timeline.json`` says where each scene starts and ends, so the curve becomes:

* **hook hold**: the watch ratio three seconds in
* per scene: the watch ratio when it starts and when it ends, and the drop
  in between, so the weakest scene is named with its narration
* across the channel: the average hook hold, and the average drop for scene 1,
  scene 2 and so on, which for a channel with a fixed beat structure (the
  psychology channel's four beats) shows which beat loses people

Each video's result goes to ``retention.json`` in its folder, and the channel
summary to ``data/channels/<key>/dropoff.json``. Needs the YouTube Analytics
permission (``python3 auth_youtube.py --channel <key>``) and a video at least a
couple of days old with enough views for YouTube to share a curve.
"""

from __future__ import annotations

import json
import statistics
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from channels import analytics
from channels.base import Channel
from pipeline.logger import get_logger

log = get_logger("dropoff")

RETENTION_FILE = "retention.json"
SUMMARY_FILE = "dropoff.json"
HOOK_SECONDS = 3.0


def fetch_curve(client: Any, video_id: str, start: date, end: date) -> List[Tuple[float, float]]:
    """(fraction of the video elapsed, watch ratio) points, in order. A ratio can pass 1."""
    resp = (
        client.reports()
        .query(
            ids="channel==MINE",
            startDate=start.isoformat(),
            endDate=end.isoformat(),
            metrics="audienceWatchRatio",
            dimensions="elapsedVideoTimeRatio",
            filters=f"video=={video_id}",
        )
        .execute()
    )
    names = [str(h.get("name")) for h in resp.get("columnHeaders", [])]
    points = []
    for row in resp.get("rows", []) or []:
        cells = dict(zip(names, row))
        try:
            points.append(
                (float(cells["elapsedVideoTimeRatio"]), float(cells["audienceWatchRatio"]))
            )
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(points)


def watching_at(curve: List[Tuple[float, float]], ratio: float) -> Optional[float]:
    """Watch ratio at a point in the video, interpolated between YouTube's samples."""
    if not curve:
        return None
    if ratio <= curve[0][0]:
        return curve[0][1]
    for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
        if x0 <= ratio <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (ratio - x0) / (x1 - x0)
    return curve[-1][1]


def _pct(value: Optional[float]) -> Optional[float]:
    return None if value is None else round(value * 100, 1)


def map_scenes(curve: List[Tuple[float, float]], timeline: Dict[str, Any]) -> Dict[str, Any]:
    """Hook hold and per-scene start, end and drop, as watch-ratio percentages."""
    duration = float(timeline.get("duration") or 0)
    scenes = timeline.get("scenes") or []
    if duration <= 0 or not scenes or not curve:
        return {}
    rows: List[Dict[str, Any]] = []
    for i, s in enumerate(scenes):
        start = float(s.get("start", 0)) / duration
        end = float(s.get("end", duration)) / duration
        at_start, at_end = watching_at(curve, start), watching_at(curve, min(end, 1.0))
        rows.append(
            {
                "scene": int(s.get("id", i + 1)),
                "narration": str(s.get("narration", "")),
                "start_seconds": round(float(s.get("start", 0)), 2),
                "watching_at_start": _pct(at_start),
                "watching_at_end": _pct(at_end),
                "drop": _pct(None if at_start is None or at_end is None else at_start - at_end),
                "rewatched": any(y > 1.0 for x, y in curve if start <= x <= min(end, 1.0)),
            }
        )
    weakest = max(rows, key=lambda r: r["drop"] if r["drop"] is not None else -1e9)
    hook = watching_at(curve, min(HOOK_SECONDS / duration, 1.0))
    return {
        "duration": duration,
        "hook_hold": _pct(hook),
        "finished": _pct(watching_at(curve, 1.0)),
        "scenes": rows,
        "weakest_scene": weakest["scene"],
    }


def summarize(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Channel averages: hook hold, and the drop by scene number."""
    hooks = [r["hook_hold"] for r in results if r.get("hook_hold") is not None]
    by_scene: Dict[int, List[float]] = {}
    for r in results:
        for s in r.get("scenes", []):
            if s.get("drop") is not None:
                by_scene.setdefault(int(s["scene"]), []).append(float(s["drop"]))
    drops = {n: round(statistics.mean(v), 1) for n, v in sorted(by_scene.items())}
    return {
        "videos": len(results),
        "avg_hook_hold": round(statistics.mean(hooks), 1) if hooks else None,
        "avg_drop_by_scene": drops,
        "weakest_scene_overall": max(drops, key=lambda n: drops[n]) if drops else None,
    }


def analyze(channel: Channel, client: Any = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Fetch each public upload's curve, write retention.json per folder and the summary."""
    now = now or datetime.now(timezone.utc)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    uploads = [
        u for u in analytics.find_uploads(channel) if analytics._is_live(u["publish_at"], now)
    ]
    out: Dict[str, Any] = {
        "channel": channel.key,
        "updated_at": stamp,
        "results": [],
        "skipped": [],
    }
    if not uploads:
        out["summary"] = summarize([])
        return out
    if client is None:
        _, client = analytics.clients(channel.token_file)
    if client is None:
        out["note"] = (
            "The channel's login doesn't include YouTube Analytics. "
            f"Sign in again with: python3 auth_youtube.py --channel {channel.key}"
        )
        out["summary"] = summarize([])
        return out

    for u in uploads:
        folder: Path = u["folder"]
        timeline_path = folder / "timeline.json"
        if not timeline_path.exists():
            out["skipped"].append({"title": u["title"], "why": "no timeline.json"})
            continue
        try:
            timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
            curve = fetch_curve(client, u["video_id"], date(2005, 2, 14), now.date())
        except Exception as exc:  # noqa: BLE001 - one video's failure shouldn't stop the rest
            log.warning("Retention for %s failed: %s", u["video_id"], exc)
            out["skipped"].append({"title": u["title"], "why": f"YouTube Analytics: {exc}"})
            continue
        mapped = map_scenes(curve, timeline)
        if not mapped:
            out["skipped"].append({"title": u["title"], "why": "YouTube has no curve yet"})
            continue
        result = {
            "video_id": u["video_id"],
            "url": f"https://youtu.be/{u['video_id']}",
            "title": u["title"],
            "updated_at": stamp,
            **mapped,
        }
        (folder / RETENTION_FILE).write_text(
            json.dumps({**result, "curve": curve}, indent=2), encoding="utf-8"
        )
        out["results"].append(result)

    out["summary"] = summarize(out["results"])
    channel.data_dir.mkdir(parents=True, exist_ok=True)
    (channel.data_dir / SUMMARY_FILE).write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


def _short(text: str, limit: int = 70) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def format_report(report: Dict[str, Any]) -> str:
    results = report.get("results", [])
    lines: List[str] = []
    if report.get("note"):
        lines.append(report["note"])
    if not results:
        lines.append("No retention curves yet (videos need a couple of days and some views).")
    summary = report.get("summary", {})
    if results:
        hook = summary.get("avg_hook_hold")
        lines.append(
            f"{summary['videos']} videos. Average watch ratio at "
            f"{HOOK_SECONDS:.0f} seconds: {hook}%."
            if hook is not None
            else f"{summary['videos']} videos."
        )
        drops = summary.get("avg_drop_by_scene") or {}
        if drops:
            parts = ", ".join(f"scene {n} -{d}" for n, d in drops.items())
            lines.append(
                f"Average drop by scene (watch-ratio points): {parts}. "
                f"Scene {summary['weakest_scene_overall']} loses the most."
            )
        lines.append("Watch ratio: plays of that moment per view; over 100% means rewatching.")
        lines.append("")
        for r in sorted(results, key=lambda r: r.get("hook_hold") or 0):
            weak = next(s for s in r["scenes"] if s["scene"] == r["weakest_scene"])
            lines.append(
                f"{r['hook_hold']:>5}% at 3s, {r['finished']}% at the end  {r['title']}\n"
                f"        weakest: scene {weak['scene']} (-{weak['drop']}) "
                f'"{_short(weak["narration"])}"'
            )
            again = [str(sc["scene"]) for sc in r["scenes"] if sc.get("rewatched")]
            if again:
                lines.append(f"        rewatched (over 100%): scene {', '.join(again)}")
    for s in report.get("skipped", []):
        lines.append(f"skipped: {s['title']} ({s['why']})")
    return "\n".join(lines)
