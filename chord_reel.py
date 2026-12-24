#!/usr/bin/env python3
"""
chord_reel.py — turn a chord progression into a vertical reel of glowing, gliding lines.

    python3 chord_reel.py "D Em Bm G D D Em Bm G D" -o reel.mp4 --title "Night drive"
    python3 chord_reel.py "Am F C*2 G/B" --bpm 80 --colours ember --handle @mychannel
    python3 chord_reel.py "D Em Bm G" --still 8 -o look.jpg   # one frame, to check the look

Every line is one note of the harmony, and the synth sound plays exactly what is drawn.
Free, and made on this computer. Setup: pip install -r requirements-chords.txt
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from pipeline.env import load_env

load_env(Path(__file__).parent / ".env")

from studio import chords
from studio.media import MediaError


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Turn a chord progression into a reel.")
    p.add_argument("chords", help='"D Em*2 G/B": *2 lasts twice as long, /B puts B in the bass')
    p.add_argument("-o", "--out", type=Path, help="default chord_reel.mp4 (.jpg with --still)")
    p.add_argument("--bpm", type=float, default=65, help="beats a minute (default 65)")
    p.add_argument("--beats", type=float, default=4, help="beats a chord (default 4)")
    p.add_argument("--title", default="", help="words at the top until the first chord lands")
    p.add_argument("--handle", default="", help="your @name, under the chord")
    p.add_argument("--colours", choices=list(chords.PALETTES), default="midnight")
    p.add_argument("--still", type=float, metavar="SECOND", help="only the picture at this moment")
    args = p.parse_args(argv)
    out = args.out or Path("chord_reel.mp4" if args.still is None else "chord_reel.jpg")
    look = {"palette": args.colours, "handle": args.handle, "title": args.title}
    try:
        reel = chords.arrange(chords.parse(args.chords), args.bpm, args.beats)
        for chord, land in zip(reel.chords, reel.lands):
            print(f"{land:6.2f}s  {chord.name:8}", " ".join(n.name for n in chord.notes))
        out.parent.mkdir(parents=True, exist_ok=True)
        if args.still is not None:
            chords.still(reel, args.still, out, **look)
        else:
            chords.make(reel, out, **look)
    except (MediaError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"\n{out}  ({reel.seconds:.1f} s)")
    if reel.seconds > 60:
        print("Over 60 seconds: use fewer chords or a higher --bpm to keep people watching.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
