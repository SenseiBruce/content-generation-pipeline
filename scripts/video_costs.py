#!/usr/bin/env python3
"""What the rendered videos cost: one line per video from its cost.json, then totals.

python3 scripts/video_costs.py              # data/videos and every channel
python3 scripts/video_costs.py --json       # machine-readable
python3 scripts/video_costs.py --root data/channels/psych/videos
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ROOTS = [PROJECT_ROOT / "data" / "videos", PROJECT_ROOT / "data" / "channels"]


def find_cost_files(roots: list[Path]) -> list[Path]:
    found: list[Path] = []
    for root in roots:
        if root.is_dir():
            found.extend(sorted(root.rglob("cost.json")))
    return found


def _number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def summarize_costs(paths: list[Path], base: Path = PROJECT_ROOT) -> dict[str, Any]:
    videos: list[dict[str, Any]] = []
    by_stage: dict[str, float] = {}
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        try:
            name = str(path.parent.relative_to(base))
        except ValueError:
            name = str(path.parent)
        videos.append(
            {
                "video": name,
                "full_render": _number(data.get("full_render")),
                "this_run": _number(data.get("this_run")),
                "unpriced": list(data.get("unpriced") or []),
            }
        )
        stages = data.get("by_stage")
        if isinstance(stages, dict):
            for stage, amount in stages.items():
                by_stage[stage] = by_stage.get(stage, 0.0) + _number(amount)
    total = sum(v["full_render"] for v in videos)
    return {
        "videos": videos,
        "count": len(videos),
        "total": round(total, 4),
        "average": round(total / len(videos), 4) if videos else 0.0,
        "by_stage": {k: round(v, 4) for k, v in sorted(by_stage.items())},
    }


def format_report(summary: dict[str, Any]) -> str:
    if not summary["count"]:
        return "No cost.json files yet. Render a video with make_video.py or run_channel.py."
    lines = []
    for v in sorted(summary["videos"], key=lambda r: -r["full_render"]):
        extra = f" (no price for {', '.join(v['unpriced'])})" if v["unpriced"] else ""
        lines.append(f"${v['full_render']:>7.2f}  {v['video']}{extra}")
    stages = ", ".join(f"{k} ${v:.2f}" for k, v in summary["by_stage"].items())
    lines.append(
        f"{summary['count']} videos, ${summary['total']:.2f} in all, "
        f"${summary['average']:.2f} each on average ({stages}). Estimates; LLM calls not included."
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Summarize what rendered videos cost")
    parser.add_argument("--root", action="append", type=Path, help="folder to search (repeatable)")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)
    summary = summarize_costs(find_cost_files(args.root or DEFAULT_ROOTS))
    print(json.dumps(summary, indent=2) if args.json else format_report(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
