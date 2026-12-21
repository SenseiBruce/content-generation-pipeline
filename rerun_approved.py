#!/usr/bin/env python3
"""
rerun_approved.py

A utility to rerun the production (images, voice, stitch) and publishing stages
for a specific approved script. Useful for tweaking stitching parameters
(like Ken Burns) without restarting the whole pipeline.

``--upload-only`` sends a video that is already rendered (a ``--dry-run``, or a run
whose upload failed) to YouTube as it is, without rendering it again.

Usage:
    python3 rerun_approved.py --list
    python3 rerun_approved.py <story_hash_or_filename> [--upload]
    python3 rerun_approved.py <story_hash_or_filename> --upload-only
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).parent.resolve()
APPROVED_DIR = PROJECT_ROOT / "data" / "approved"
ARCHIVE_DIR = PROJECT_ROOT / "data" / "archive"
OUTPUT_DIR = PROJECT_ROOT / "data" / "output"


def _story_hash(filename: str, payload: dict[str, Any]) -> str:
    meta = payload.get("metadata")
    if isinstance(meta, dict) and meta.get("story_hash"):
        return str(meta["story_hash"])
    stem = filename.removeprefix("approved_").removesuffix(".json")
    return stem


def rendered_video(story_hash: str, output_dir: Path | None = None) -> Path | None:
    """The newest ``<story_hash>_<name>_final.mp4`` the stitcher left for this story."""
    directory = output_dir or OUTPUT_DIR
    if not story_hash or not directory.is_dir():
        return None
    videos = [
        p
        for p in directory.glob(f"{story_hash}_*_final.mp4")
        if p.is_file() and p.stat().st_size > 0
    ]
    if not videos:
        return None
    return max(videos, key=lambda p: (p.stat().st_mtime, p.name))


def list_approved(
    approved_dir: Path | None = None, output_dir: Path | None = None
) -> list[dict[str, Any]]:
    """Return a JSON-serializable catalog of approved scripts.

    ``rendered`` names the video already in ``data/output`` for the script (ready
    for ``--upload-only``), or is null when it still has to be rendered.
    """
    directory = approved_dir or APPROVED_DIR
    if not directory.is_dir():
        return []

    entries: list[dict[str, Any]] = []
    for path in sorted(directory.glob("approved_*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        scenes = payload.get("scenes")
        scene_count = len(scenes) if isinstance(scenes, list) else 0
        modified_at = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
        story_hash = _story_hash(path.name, payload)
        video = rendered_video(story_hash, output_dir)
        entries.append(
            {
                "filename": path.name,
                "story_hash": story_hash,
                "title": payload.get("title") or "",
                "project_name": payload.get("project_name") or "",
                "judge_score": payload.get("judge_score"),
                "scene_count": scene_count,
                "modified_at": modified_at,
                "rendered": video.name if video else None,
            }
        )

    entries.sort(key=lambda row: (row["modified_at"], row["filename"]), reverse=True)
    return entries


def rerun(target: str, should_upload: bool = False) -> None:
    # Heavy production imports stay lazy so --list works without agent deps.
    sys.path.insert(0, str(PROJECT_ROOT))
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env")

    from agents.imager import generate_images
    from agents.publisher import upload_video
    from agents.stitcher import stitch_video
    from agents.thumbnailer import make_for_script
    from agents.voicer import synthesize_all
    from pipeline.logger import get_logger
    from pipeline.openlens import apply_openlens

    log = get_logger("rerun-tool")
    approved_dir = PROJECT_ROOT / "data" / "approved"

    script_file = None
    if target.endswith(".json"):
        script_file = approved_dir / target
    else:
        matches = list(approved_dir.glob(f"approved_{target}.json"))
        if matches:
            script_file = matches[0]

    if not script_file or not script_file.exists():
        log.error("Could not find approved script for: %s", target)
        return

    log.info("--- Rerunning Production for: %s ---", script_file.name)
    script = json.loads(script_file.read_text())

    image_map = generate_images(script)
    audio_map = synthesize_all(script)

    log.info("Stage: Stitching...")
    final_video_path = stitch_video(script, image_map, audio_map)

    if final_video_path:
        log.info("✅ Video rendered: %s", final_video_path)
        final_video_path = apply_openlens(final_video_path)
        thumbnail_path = make_for_script(script, image_map, Path(final_video_path))

        if should_upload:
            video_id = upload_video(final_video_path, script, thumbnail_path)
            if video_id:
                log.info("✅ Successfully uploaded: https://youtu.be/%s", video_id)
                archive_dir = PROJECT_ROOT / "data" / "archive"
                archive_dir.mkdir(parents=True, exist_ok=True)
                if script_file.exists():
                    archive_file = archive_dir / script_file.name
                    script_file.rename(archive_file)
                    log.info("Archived script to: %s", archive_file.name)
        else:
            log.info("Skipping upload (use --upload to publish).")
    else:
        log.error("❌ Stitching failed.")


def _find_script(target: str, approved_dir: Path) -> Path | None:
    if target.endswith(".json"):
        path = approved_dir / target
        return path if path.is_file() else None
    matches = sorted(approved_dir.glob(f"approved_{target}.json"))
    return matches[0] if matches else None


def upload_target(video: Path) -> Path:
    """The file a full run would upload: OpenLens's cut when OpenLens is on, else the render."""
    from pipeline.openlens import (
        SUMMARY_NAME,
        apply_openlens,
        is_enabled,
        output_dir_for,
        read_result,
    )

    if not is_enabled():
        return video
    summary = output_dir_for(video) / SUMMARY_NAME
    done = read_result(summary) if summary.is_file() else None
    if done is not None:
        return done.video
    return Path(apply_openlens(video))


def upload_rendered(target: str) -> int:
    """Upload the already rendered video of an approved script, without rendering again.

    Returns 0 when it went up, 1 when there is no such script or render, or the
    upload failed. On success the script moves to ``data/archive`` as after a run,
    so the same video can't be sent twice from here.
    """
    sys.path.insert(0, str(PROJECT_ROOT))
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env")

    from agents.publisher import upload_video
    from agents.thumbnailer import thumbnail_path_for
    from pipeline.logger import get_logger

    log = get_logger("rerun-tool")
    script_file = _find_script(target, APPROVED_DIR)
    if script_file is None:
        archived = _find_script(target, ARCHIVE_DIR)
        if archived is not None:
            log.error("%s is in data/archive: it has already been uploaded.", archived.name)
        else:
            log.error("Could not find approved script for: %s", target)
        return 1
    try:
        script = json.loads(script_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        log.error("Could not read %s: %s", script_file.name, e)
        return 1
    if not isinstance(script, dict):
        log.error("%s is not a script.", script_file.name)
        return 1

    video = rendered_video(_story_hash(script_file.name, script))
    if video is None:
        log.error(
            "No rendered video in data/output for %s; render it first with: "
            "python3 rerun_approved.py %s --upload",
            script_file.name,
            target,
        )
        return 1

    final = upload_target(video)
    thumbnail = next(
        (p for p in (thumbnail_path_for(final), thumbnail_path_for(video)) if p.is_file()), None
    )
    log.info("--- Uploading the rendered %s (no new render) ---", final.name)
    video_id = upload_video(final, script, thumbnail)
    if not video_id:
        log.error("Upload failed; %s stays in data/approved to try again.", script_file.name)
        return 1
    log.info("✅ Successfully uploaded: https://youtu.be/%s", video_id)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    script_file.rename(ARCHIVE_DIR / script_file.name)
    log.info("Archived script to: %s", script_file.name)
    return 0


USAGE = (
    "Usage: python3 rerun_approved.py [--list] | <story_hash_or_filename> [--upload]"
    " | <story_hash_or_filename> --upload-only"
)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(USAGE)
        return 0 if args else 1
    if "--list" in args or args[0] == "-l":
        print(json.dumps(list_approved(), indent=2, ensure_ascii=False))
        return 0

    target_arg = next((arg for arg in args if not arg.startswith("-")), None)
    if not target_arg:
        print(USAGE)
        return 1
    if "--upload-only" in args:
        return upload_rendered(target_arg)
    rerun(target_arg, should_upload="--upload" in args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
