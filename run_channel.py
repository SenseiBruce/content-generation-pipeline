#!/usr/bin/env python3
"""
run_channel.py — make a video for one of the extra channels.

    python3 run_channel.py --list                         # channels and what's left to cover
    python3 run_channel.py psych                          # pick a topic, write, render
    python3 run_channel.py psych --topic "Anchoring"      # choose the concept yourself
    python3 run_channel.py psych --plan-only              # stop at plan.json to review
    python3 run_channel.py psych --from-video-studio vault/scripts/latest.json
    python3 run_channel.py psych --vault ../video-studio/vault/scripts   # check old scripts

Outputs land in data/channels/<channel>/videos/<slug>/: the studio's final.mp4 and
friends, plus script.json (what was written) and metadata.json (title,
description, tags and suggested publish times for the upload step).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from channels import CHANNELS, get_channel, scriptwriter, topics, video_studio
from channels.topics import Topic
from studio import costs, director, voice
from studio.run import Options, render, save_plan


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("channel", nargs="?", help=f"channel key ({', '.join(sorted(CHANNELS))})")
    p.add_argument("--list", action="store_true", help="list channels and stop")
    p.add_argument("--vault", type=Path, help="summarise a folder of video-studio scripts and stop")
    p.add_argument("--topic", default="", help="concept to cover (default: picked for you)")
    p.add_argument("--from-video-studio", type=Path, help="render an existing video-studio script")
    p.add_argument("--plan-only", action="store_true", help="write plan.json and stop")
    p.add_argument("--tts", default="auto", help="voice provider (default: auto)")
    p.add_argument("--images", default="auto", help="image provider (default: auto)")
    p.add_argument("--animate", default="kenburns", help="kenburns | kling | fal | auto")
    p.add_argument(
        "--no-llm", action="store_true", help="no LLM: template script, rule-based prompts"
    )
    p.add_argument("--out", type=Path, help="output root (default: data/channels/<key>/videos)")
    p.add_argument(
        "--max-cost",
        type=float,
        default=None,
        help="USD limit; stop before rendering if the estimate is higher (env STUDIO_MAX_COST)",
    )
    return p.parse_args(argv)


def list_channels() -> str:
    rows = []
    for key in sorted(CHANNELS):
        channel = CHANNELS[key]
        used = len(topics.load_state(channel)["used"])
        rows.append(
            f"{key:8} {channel.display_name} — {channel.niche}; "
            f"{len(channel.topics)} concepts, {used} videos made"
        )
    return "\n".join(rows)


def vault_report(folder: Path) -> str:
    rows = video_studio.summarize_vault(folder)
    if not rows:
        return f"No .json scripts in {folder}"
    lines = []
    for r in rows:
        if not r.get("valid"):
            lines.append(f"✗ {r['file']}: {r.get('error', 'no narration')}")
            continue
        gaps = [
            label
            for label, missing in (
                ("no hook", not r["has_hook"]),
                ("no call to action", not r["has_cta"]),
                (f"{r['blank_prompts']} blank image prompts", r["blank_prompts"]),
            )
            if missing
        ]
        lines.append(
            f"✓ {r['file']}: {r['title'] or '(untitled)'}, {r['scenes']} scenes"
            + (f" ({', '.join(gaps)})" if gaps else "")
        )
    valid = sum(1 for r in rows if r.get("valid"))
    lines.append(f"{valid} of {len(rows)} scripts can be rendered with --from-video-studio")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.list:
        print(list_channels())
        return 0
    if args.vault:
        print(vault_report(args.vault))
        return 0
    if not args.channel:
        print("error: name a channel, or use --list", file=sys.stderr)
        return 2
    try:
        channel = get_channel(args.channel)
    except KeyError as exc:
        print(f"error: {exc.args[0]}", file=sys.stderr)
        return 2
    use_llm = not args.no_llm

    if args.from_video_studio:
        data = video_studio.load(args.from_video_studio)
        topic = Topic(concept=str(data.get("nlp_concept") or data.get("title") or "imported"))
    else:
        topic = Topic(concept=args.topic) if args.topic else topics.pick(channel, use_llm=use_llm)
        print(f"Topic: {topic.label}")
        data = scriptwriter.write(channel, topic, use_llm=use_llm)

    plan = director.direct(video_studio.to_plan(data, channel), use_llm=use_llm)
    folder = (args.out or channel.data_dir / "videos") / plan.slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "script.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    meta = video_studio.metadata(data, channel)
    (folder / "metadata.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    if args.plan_only:
        path = save_plan(plan, folder)
        print(f"Plan with {len(plan.scenes)} scenes written to {path}")
        print(f"Render it with: python3 make_video.py --from-plan {path}")
        return 0

    provider = voice.pick_provider(args.tts)
    opts = Options(
        tts=provider,
        voice=channel.voice_for(provider),
        images=args.images,
        animate=args.animate,
        use_llm=use_llm,
        max_cost=args.max_cost,
    )
    try:
        result = render(plan, folder, opts)
    except costs.BudgetExceeded as exc:
        print(f"Not rendered: {exc}", file=sys.stderr)
        return 3
    topics.record_used(channel, topic, video=str(result.final))
    print(f"\nFinal video: {result.final}")
    print(f"Metadata:    {folder / 'metadata.json'}")
    print(f"Length: {result.duration:.1f}s, {len(result.plan.scenes)} scenes")
    spent = getattr(result, "cost", None)
    if spent:
        print(costs.format_line(spent))
    return 0


if __name__ == "__main__":
    sys.exit(main())
