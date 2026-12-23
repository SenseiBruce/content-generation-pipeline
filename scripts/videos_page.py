#!/usr/bin/env python3
"""One page to look over every rendered video: thumbnail, length, cost, upload state.

python3 scripts/videos_page.py                 # writes data/videos.html; open it in a browser
python3 scripts/videos_page.py --out ~/Desktop/videos.html
python3 scripts/videos_page.py --json          # the same facts as JSON

Reads only what renders already leave in each folder (timeline.json, cost.json,
metadata.json, upload.json, stats.json, thumbnail.jpg), under data/videos and
every data/channels/<key>/videos, plus the Capital Architects pipeline's flat
renders in data/output (<hash>_<name>_final.mp4, titled from its script in
data/approved or data/archive; a script in data/archive means it went up).
Nothing is fetched or uploaded. Videos play straight from the page, so it is
quick to watch a night's batch and see which ones are still waiting to go up.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ROOTS = [PROJECT_ROOT / "data" / "videos", PROJECT_ROOT / "data" / "channels"]
DEFAULT_OUT = PROJECT_ROOT / "data" / "videos.html"
PIPELINE_OUTPUT = PROJECT_ROOT / "data" / "output"


def _read(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _number(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def find_folders(roots: List[Path]) -> List[Path]:
    """Every folder holding a rendered video (a timeline.json next to an MP4)."""
    found = set()
    for root in roots:
        if not root.is_dir():
            continue
        for timeline in root.rglob("timeline.json"):
            folder = timeline.parent
            if folder.name == "sample":  # make_video.py --sample: a test, not a video
                continue
            if (folder / "final.mp4").exists() or (folder / "clean.mp4").exists():
                found.add(folder)
    return sorted(found)


def _channel(folder: Path, meta: Dict[str, Any]) -> str:
    if meta.get("channel_name") or meta.get("channel"):
        return str(meta.get("channel_name") or meta.get("channel"))
    parts = folder.parts
    if "channels" in parts:
        i = parts.index("channels")
        if i + 1 < len(parts):
            return parts[i + 1]
    return "Finance (make_video)"


def describe(folder: Path) -> Dict[str, Any]:
    timeline = _read(folder / "timeline.json")
    meta = _read(folder / "metadata.json")
    cost = _read(folder / "cost.json")
    upload = _read(folder / "upload.json")
    stats = _read(folder / "stats.json")
    loud = timeline.get("loudness") if isinstance(timeline.get("loudness"), dict) else {}
    video = folder / "final.mp4" if (folder / "final.mp4").exists() else folder / "clean.mp4"
    made = datetime.fromtimestamp(video.stat().st_mtime, timezone.utc)
    return {
        "folder": str(folder),
        "title": str(meta.get("title") or timeline.get("title") or folder.name),
        "channel": _channel(folder, meta),
        "made_at": made.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duration": _number(timeline.get("duration")),
        "scenes": len(timeline.get("scenes") or []),
        "aspect_ratio": timeline.get("aspect_ratio"),
        "cost": _number(cost.get("full_render")),
        "loudness_lufs": _number(loud.get("measured_lufs")) if loud else None,
        "video": str(video),
        "thumbnail": str(folder / "thumbnail.jpg") if (folder / "thumbnail.jpg").exists() else None,
        "uploaded": bool(upload.get("video_id")),
        "url": upload.get("url"),
        "publish_at": upload.get("publish_at"),
        "views": _number(stats.get("views")),
        "watched_percent": _number(stats.get("avg_view_percentage")),
    }


def describe_pipeline_video(video: Path, data_dir: Path) -> Dict[str, Any]:
    """A run_pipeline.py render: a flat MP4 with its script kept elsewhere."""
    story_hash = video.stem.split("_")[0]
    archived = data_dir / "archive" / f"approved_{story_hash}.json"
    approved = data_dir / "approved" / f"approved_{story_hash}.json"
    script = _read(archived) or _read(approved)
    name = video.stem[len(story_hash) + 1 :].removesuffix("_final").replace("_", " ")
    thumb = video.with_name(f"{video.stem}_thumbnail.jpg")
    made = datetime.fromtimestamp(video.stat().st_mtime, timezone.utc)
    scenes = script.get("scenes")
    return {
        "folder": str(video.parent),
        "title": str(script.get("title") or name or video.stem),
        "channel": "Capital Architects (run_pipeline)",
        "made_at": made.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duration": None,
        "scenes": len(scenes) if isinstance(scenes, list) else 0,
        "aspect_ratio": "9:16",
        "cost": None,
        "loudness_lufs": None,
        "video": str(video),
        "thumbnail": str(thumb) if thumb.exists() else None,
        "uploaded": archived.exists(),
        "url": None,
        "publish_at": None,
        "views": None,
        "watched_percent": None,
    }


def collect(roots: List[Path], pipeline_output: Optional[Path] = None) -> List[Dict[str, Any]]:
    rows = [describe(f) for f in find_folders(roots)]
    if pipeline_output is not None and pipeline_output.is_dir():
        for video in sorted(pipeline_output.glob("*_final.mp4")):
            rows.append(describe_pipeline_video(video, pipeline_output.parent))
    return sorted(rows, key=lambda r: r["made_at"], reverse=True)


def _href(target: str, page: Path) -> str:
    rel = os.path.relpath(target, page.parent)
    return html.escape(Path(rel).as_posix(), quote=True)


def _card(row: Dict[str, Any], page: Path) -> str:
    e = html.escape
    poster = f' poster="{_href(row["thumbnail"], page)}"' if row["thumbnail"] else ""
    facts = []
    if row["duration"] is not None:
        facts.append(f"{row['duration']:.0f}s")
    if row["scenes"]:
        facts.append(f"{row['scenes']} scenes")
    if row["cost"] is not None:
        facts.append(f"${row['cost']:.2f}")
    if row["loudness_lufs"] is not None:
        facts.append(f"{row['loudness_lufs']:.0f} LUFS before levelling")
    if row["uploaded"]:
        when = f", public {e(str(row['publish_at']))} UTC" if row["publish_at"] else ""
        link = (
            f'<a href="{e(str(row["url"]), quote=True)}">on YouTube</a>'
            if str(row["url"] or "").startswith("https://")
            else "uploaded"
        )
        state = f'<span class="up">{link}{when}</span>'
    else:
        state = '<span class="wait">not uploaded</span>'
    results = []
    if row["views"] is not None:
        results.append(f"{row['views']:.0f} views")
    if row["watched_percent"] is not None:
        results.append(f"{row['watched_percent']:.0f}% watched")
    search = e((row["title"] + " " + row["channel"]).lower(), quote=True)
    made = e(row["made_at"][:16].replace("T", " "))
    return (
        f'<article data-up="{int(row["uploaded"])}" data-text="{search}">'
        f'<video controls preload="none" src="{_href(row["video"], page)}"{poster}></video>'
        f"<h2>{e(row['title'])}</h2>"
        f'<p class="meta">{e(row["channel"])} · made {made} UTC</p>'
        f"<p>{' · '.join(facts)}</p>"
        f"<p>{state}{(' · ' + ' · '.join(results)) if results else ''}</p>"
        f'<p class="path">{e(row["folder"])}</p>'
        "</article>"
    )


STYLE = """
:root { color-scheme: light dark; --bg:#fff; --fg:#1b1b1f; --muted:#6b6b76; --card:#f4f4f6;
  --ok:#1a7f37; --warn:#9a6700; }
@media (prefers-color-scheme: dark) { :root { --bg:#141418; --fg:#ececf1; --muted:#9a9aa6;
  --card:#202027; --ok:#4ac26b; --warn:#d4a72c; } }
body { margin:0; padding:24px; background:var(--bg); color:var(--fg);
  font:15px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }
header { display:flex; flex-wrap:wrap; gap:12px; align-items:baseline; margin-bottom:20px; }
h1 { font-size:22px; margin:0 12px 0 0; }
header p { margin:0; color:var(--muted); }
input[type=search] { padding:6px 10px; border-radius:8px; border:1px solid var(--muted);
  background:var(--card); color:var(--fg); min-width:220px; }
main { display:grid; grid-template-columns:repeat(auto-fill, minmax(240px, 1fr)); gap:16px; }
article { background:var(--card); border-radius:12px; padding:10px; }
article[hidden] { display:none; }
video { width:100%; max-height:420px; border-radius:8px; background:#000; }
h2 { font-size:15px; margin:8px 0 4px; }
article p { margin:2px 0; font-size:13px; }
.meta, .path { color:var(--muted); }
.path { font-size:11px; word-break:break-all; }
.up { color:var(--ok); } .wait { color:var(--warn); }
a { color:inherit; }
"""

SCRIPT = """
const box = document.getElementById('q'), only = document.getElementById('waiting');
function filter() {
  const q = box.value.trim().toLowerCase();
  for (const a of document.querySelectorAll('article')) {
    a.hidden = (q && !a.dataset.text.includes(q)) || (only.checked && a.dataset.up === '1');
  }
}
box.addEventListener('input', filter); only.addEventListener('change', filter);
"""


def render_page(rows: List[Dict[str, Any]], page: Path, now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    waiting = sum(1 for r in rows if not r["uploaded"])
    costs = [r["cost"] for r in rows if r["cost"] is not None]
    summary = f"{len(rows)} videos, {waiting} not uploaded"
    if costs:
        summary += f", ${sum(costs):.2f} to make in all"
    cards = "\n".join(_card(r, page) for r in rows) or "<p>No rendered videos yet.</p>"
    return (
        "<!DOCTYPE html>\n<html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>Videos</title><style>{STYLE}</style></head><body>"
        f"<header><h1>Videos</h1><p>{html.escape(summary)} · page made "
        f"{now.strftime('%Y-%m-%d %H:%M')} UTC</p>"
        "<input id='q' type='search' placeholder='Search title or channel'>"
        "<label><input id='waiting' type='checkbox'> Only not uploaded</label></header>"
        f"<main>{cards}</main><script>{SCRIPT}</script></body></html>\n"
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Write a page that shows every rendered video")
    parser.add_argument("--root", action="append", type=Path, help="folder to search (repeatable)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="page to write")
    parser.add_argument("--json", action="store_true", help="print the facts as JSON instead")
    args = parser.parse_args(argv)
    rows = collect(args.root or DEFAULT_ROOTS, None if args.root else PIPELINE_OUTPUT)
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    out = args.out.expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_page(rows, out), encoding="utf-8")
    waiting = sum(1 for r in rows if not r["uploaded"])
    print(f"{len(rows)} videos ({waiting} not uploaded). Open {out} in a browser.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
