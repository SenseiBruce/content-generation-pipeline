#!/usr/bin/env python3
"""
run_channel.py — make a video for one of the extra channels.

    python3 run_channel.py --list                         # channels and what's left to cover
    python3 run_channel.py psych                          # pick a topic, write, render
    python3 run_channel.py psych --topic "Anchoring"      # choose the concept yourself
    python3 run_channel.py psych --plan-only              # stop at plan.json to review
    python3 run_channel.py psych --from-video-studio vault/scripts/latest.json
    python3 run_channel.py psych --vault ../video-studio/vault/scripts   # check old scripts
    python3 run_channel.py psych --upload                 # render, then upload to its channel
    python3 run_channel.py psych --publish data/channels/psych/videos/<slug>   # upload one
    python3 run_channel.py psych --queue                  # what's scheduled, what's waiting
    python3 run_channel.py psych --publish-next 3         # upload the 3 oldest waiting videos
    python3 run_channel.py psych --stats                  # views and watch share per upload
    python3 run_channel.py psych --dropoff                # which scene loses viewers
    python3 run_channel.py psych --add-captions           # put captions on older uploads

Uploads use the channel's own YouTube login (python3 auth_youtube.py --channel psych),
never the finance channel's. A video goes up private and publishes at the channel's
next free slot from tomorrow on; upload.json records it so it is never sent twice.
--publish-next N uploads the N oldest rendered videos not yet uploaded (script-bank
batches included), each into its own slot; --queue lists them and what is scheduled.
--stats (and every --upload run, before it picks a topic) reads each upload's results
into performance.json, which steers the next topic toward what does well.
--dropoff maps each upload's audience-retention curve onto its scenes.
Every upload also gets the video's own captions.srt as its YouTube caption track;
--add-captions does the same for uploads made before that.

Outputs land in data/channels/<channel>/videos/<slug>/: the studio's final.mp4 and
friends, plus script.json (what was written) and metadata.json (title,
description, tags and suggested publish times for the upload step).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

sys.path.insert(0, str(Path(__file__).parent))

from pipeline.env import load_env

load_env(Path(__file__).parent / ".env")

from agents import publisher
from channels import (
    CHANNELS,
    analytics,
    dropoff,
    get_channel,
    scriptwriter,
    topics,
    video_studio,
)
from channels.base import Channel
from channels.topics import Topic
from studio import costs, director, voice
from studio.run import Options, render, save_plan

# An upload costs 1,600 of the 10,000 YouTube API units a project gets a day by default.
DAILY_UPLOAD_GUIDE = 5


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
    p.add_argument("--animate", default="kenburns", help="kenburns | layers | kling | fal | auto")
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
    p.add_argument(
        "--upload", action="store_true", help="upload to the channel's YouTube after rendering"
    )
    p.add_argument(
        "--publish", type=Path, metavar="FOLDER", help="upload an already rendered video and stop"
    )
    p.add_argument(
        "--publish-next",
        type=int,
        metavar="N",
        help="upload the N oldest rendered videos that aren't on YouTube yet, and stop",
    )
    p.add_argument(
        "--queue",
        action="store_true",
        help="list scheduled uploads and rendered videos still waiting, and stop",
    )
    p.add_argument(
        "--stats", action="store_true", help="fetch each upload's YouTube results and stop"
    )
    p.add_argument(
        "--dropoff",
        action="store_true",
        help="show where viewers stop watching each upload, scene by scene, and stop",
    )
    p.add_argument(
        "--add-captions",
        action="store_true",
        help="add the video's own captions to every upload that doesn't have them yet, and stop",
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


def login_problem(channel: Channel) -> str:
    """Why this channel can't upload yet, or "" when it can."""
    token = channel.token_file
    if token.resolve() == publisher.TOKEN_FILE.resolve():
        return (
            f"{channel.display_name} is set to use the finance channel's login "
            f"({token.name}); give it its own with {channel.key.upper()}_YOUTUBE_TOKEN."
        )
    if not token.exists():
        return (
            f"{channel.display_name} has no YouTube login yet. Sign in once with: "
            f"python3 auth_youtube.py --channel {channel.key}"
        )
    return ""


def publish_folder(channel: Channel, folder: Path) -> int:
    """Upload one rendered video folder with the channel's own login."""
    final, meta_path, record = (
        folder / "final.mp4",
        folder / "metadata.json",
        folder / "upload.json",
    )
    if not final.exists() or not meta_path.exists():
        print(f"error: {folder} needs final.mp4 and metadata.json", file=sys.stderr)
        return 2
    if record.exists():
        done = json.loads(record.read_text(encoding="utf-8"))
        print(f"Already uploaded: {done.get('url', done.get('video_id'))}; not sending it again.")
        return 0
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if meta.get("channel") and meta["channel"] != channel.key:
        print(f"error: {folder} was made for channel '{meta['channel']}'", file=sys.stderr)
        return 2
    problem = login_problem(channel)
    if problem:
        print(problem, file=sys.stderr)
        return 4
    thumb = folder / "thumbnail.jpg"
    result = publisher.upload_channel_video(
        final, meta, channel.token_file, thumb if thumb.exists() else None
    )
    if not result:
        print("Upload failed; see the log above. Nothing was recorded.", file=sys.stderr)
        return 5
    url = f"https://youtu.be/{result['video_id']}"
    record.write_text(
        json.dumps(
            {
                "channel": channel.key,
                "video_id": result["video_id"],
                "url": url,
                "publish_at": result["publish_at"],
                "uploaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Uploaded {url}, private until {result['publish_at']} (UTC)")
    captions = send_captions(channel, folder, result["video_id"])
    if captions:
        print(CAPTION_LINES[captions])
    return 0


CAPTION_LINES = {
    "added": "Captions added on YouTube (from captions.srt).",
    "exists": "Captions were already on YouTube.",
    "failed": "Captions not added (see the log); add them later with --add-captions.",
}


def send_captions(channel: Channel, folder: Path, video_id: str) -> str:
    """Upload the folder's captions.srt to the video; note the outcome in upload.json.

    Returns "" when the folder has no captions.srt, else what add_caption_track said.
    """
    srt, record = folder / "captions.srt", folder / "upload.json"
    if not srt.exists():
        return ""
    outcome = publisher.add_caption_track(video_id, srt, channel.token_file)
    if record.exists():
        data = json.loads(record.read_text(encoding="utf-8"))
        data["captions"] = outcome
        record.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return outcome


def add_missing_captions(channel: Channel) -> int:
    """Give every upload without a caption track its own captions.srt."""
    uploads = analytics.find_uploads(channel)
    if not uploads:
        print(f"{channel.display_name} has no uploads yet.")
        return 0
    problem = login_problem(channel)
    if problem:
        print(problem, file=sys.stderr)
        return 4
    counts = {"added": 0, "exists": 0, "failed": 0, "no file": 0}
    for row in uploads:
        folder: Path = row["folder"]
        done = json.loads((folder / "upload.json").read_text(encoding="utf-8"))
        if done.get("captions") in ("added", "exists"):
            counts["exists"] += 1
            continue
        outcome = send_captions(channel, folder, row["video_id"]) or "no file"
        counts[outcome] += 1
        print(f"{row['title']}: {outcome}")
    print(
        f"Captions: {counts['added']} added, {counts['exists']} already there, "
        f"{counts['failed']} failed, {counts['no file']} without captions.srt"
    )
    return 5 if counts["failed"] else 0


def show_stats(channel: Channel) -> int:
    """Fetch fresh results for every upload and print the ranking."""
    if not analytics.find_uploads(channel):
        print(f"{channel.display_name} has no uploads yet.")
        return 0
    problem = login_problem(channel)
    if problem:
        print(problem, file=sys.stderr)
        return 4
    try:
        perf = analytics.refresh(channel)
    except Exception as exc:  # noqa: BLE001 - network, auth or API errors
        print(f"Could not read YouTube results: {exc}", file=sys.stderr)
        return 5
    print(analytics.format_report(perf))
    return 0


def show_dropoff(channel: Channel) -> int:
    """Map each public upload's retention curve onto its scenes and print the report."""
    if not analytics.find_uploads(channel):
        print(f"{channel.display_name} has no uploads yet.")
        return 0
    problem = login_problem(channel)
    if problem:
        print(problem, file=sys.stderr)
        return 4
    try:
        report = dropoff.analyze(channel)
    except Exception as exc:  # noqa: BLE001 - network, auth or API errors
        print(f"Could not read YouTube retention: {exc}", file=sys.stderr)
        return 5
    print(dropoff.format_report(report))
    return 0


def refresh_quietly(channel: Channel) -> None:
    """Update results before picking a topic; a failure here never stops the video."""
    if not analytics.find_uploads(channel):
        return
    try:
        perf = analytics.refresh(channel)
        print(f"Results refreshed: {len(perf.get('videos', []))} public videos scored")
    except Exception as exc:  # noqa: BLE001
        print(f"Results not refreshed ({exc}); picking a topic without them", file=sys.stderr)


def waiting_videos(channel: Channel) -> list[Path]:
    """Rendered videos of this channel with no upload.json yet, oldest render first."""
    root = channel.data_dir / "videos"
    if not root.exists():
        return []
    folders = []
    for final in root.rglob("final.mp4"):
        folder = final.parent
        if (folder / "upload.json").exists() or not (folder / "metadata.json").exists():
            continue
        try:
            meta = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if meta.get("channel") and meta["channel"] != channel.key:
            continue
        folders.append(folder)
    return sorted(folders, key=lambda f: ((f / "final.mp4").stat().st_mtime, str(f)))


def scheduled_uploads(channel: Channel) -> list[tuple[datetime, Path, dict]]:
    """Uploads whose publish time is still ahead, soonest first."""
    now = datetime.now(timezone.utc)
    rows = []
    for record in channel.data_dir.rglob("upload.json") if channel.data_dir.exists() else []:
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
            at = datetime.fromisoformat(str(data.get("publish_at", "")).replace("Z", "+00:00"))
        except (OSError, ValueError):
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if at > now:
            rows.append((at, record.parent, data))
    return sorted(rows, key=lambda row: row[0])


def _title(folder: Path) -> str:
    try:
        meta = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return folder.name
    return str(meta.get("title") or folder.name)


def format_queue(channel: Channel) -> str:
    """What goes out when (in the channel's own time zone), then what is waiting."""
    try:
        zone = ZoneInfo(channel.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    lines = [f"{channel.display_name}"]
    scheduled = scheduled_uploads(channel)
    lines.append(f"Scheduled on YouTube: {len(scheduled)}")
    for at, folder, data in scheduled:
        local = at.astimezone(zone).strftime("%a %d %b %H:%M %Z")
        lines.append(f"  {local}  {_title(folder)}  {data.get('url', '')}".rstrip())
    waiting = waiting_videos(channel)
    lines.append(f"Rendered, not uploaded: {len(waiting)}")
    for folder in waiting[:20]:
        lines.append(f"  {_title(folder)}  ({folder})")
    if len(waiting) > 20:
        lines.append(f"  ... and {len(waiting) - 20} more")
    if waiting:
        lines.append(f"Upload the oldest: python3 run_channel.py {channel.key} --publish-next 1")
    return "\n".join(lines)


def publish_next(channel: Channel, count: int) -> int:
    """Upload the ``count`` oldest waiting videos; stop at the first failure."""
    if count < 1:
        print("error: --publish-next needs a number of videos, 1 or more", file=sys.stderr)
        return 2
    waiting = waiting_videos(channel)
    if not waiting:
        print(f"Nothing waiting: every rendered {channel.display_name} video is uploaded.")
        return 0
    problem = login_problem(channel)
    if problem:
        print(problem, file=sys.stderr)
        return 4
    if count > DAILY_UPLOAD_GUIDE:
        print(
            f"Note: YouTube's default API quota allows about {DAILY_UPLOAD_GUIDE} uploads a day; "
            "later ones may be refused until it resets (midnight Pacific time)."
        )
    sent = 0
    for folder in waiting[:count]:
        print(f"\n[{sent + 1}/{min(count, len(waiting))}] {_title(folder)}")
        code = publish_folder(channel, folder)
        if code != 0:
            print(
                f"Stopped after {sent} upload(s); {len(waiting) - sent} still waiting.",
                file=sys.stderr,
            )
            return code
        sent += 1
    print(f"\nUploaded {sent}; {len(waiting) - sent} still waiting.")
    return 0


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

    if args.stats:
        return show_stats(channel)
    if args.dropoff:
        return show_dropoff(channel)
    if args.add_captions:
        return add_missing_captions(channel)
    if args.publish:
        return publish_folder(channel, args.publish)
    if args.queue:
        print(format_queue(channel))
        return 0
    if args.publish_next is not None:
        return publish_next(channel, args.publish_next)
    if args.upload and not args.plan_only:
        problem = login_problem(channel)
        if problem:  # say so before spending anything on a render
            print(problem, file=sys.stderr)
            return 4
        if not (args.topic or args.from_video_studio):
            refresh_quietly(channel)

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
    if not args.from_video_studio:  # what the topic picker chose, for the results later
        meta["concept"] = topic.concept
        if topic.trend:
            meta["trend"] = topic.trend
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
    if args.upload:
        return publish_folder(channel, folder)
    return 0


if __name__ == "__main__":
    sys.exit(main())
