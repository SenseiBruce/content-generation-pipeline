#!/usr/bin/env python3
"""
add_song.py — put a song on any finished video, with its drop on the big moment.

    python3 add_song.py reel.mp4 song.mp3 --hit 44.2     # the drop lands on the goal
    python3 add_song.py reel.mp4 song.mp3                # start on the drop
    python3 add_song.py reel.mp4 song.mp3 --start 1:05   # start where you say

Writes reel_song.mp4 (hear it) and reel_song.txt (how to post it with the song added
inside Instagram or YouTube, where copyright songs are licensed). The video is unchanged.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from pipeline.env import load_env

load_env(Path(__file__).parent / ".env")

from studio import song
from studio.media import MediaError


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Put a song on a finished video.")
    p.add_argument("video", type=Path)
    p.add_argument("song", type=Path)
    p.add_argument("--hit", default="0", help="time in the video the drop lands on (44.2 or 0:44)")
    p.add_argument("--start", help="time in the song to start from, instead of finding the drop")
    p.add_argument(
        "--under",
        type=float,
        default=song.UNDER,
        help="dB the song sits below the voice while someone speaks (default 20)",
    )
    args = p.parse_args(argv)
    try:
        result = song.add(
            args.video,
            args.song,
            hit=song.parse_time(args.hit),
            start=song.parse_time(args.start) if args.start else None,
            under=args.under,
        )
    except (MediaError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"With the song: {result.preview}\n")
    print(result.note.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
