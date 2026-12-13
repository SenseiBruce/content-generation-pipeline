#!/usr/bin/env python3
"""
make_video.py — turn one script into a finished AI video.

    python3 make_video.py my_script.txt
    python3 make_video.py --check                          # confirm keys, make nothing
    python3 make_video.py my_script.txt --aspect 16:9 --animate kling
    python3 make_video.py my_script.txt --plan-only        # review plan.json first
    python3 make_video.py --from-plan data/videos/<slug>/plan.json

Paste the ChatGPT script into a .txt/.md file (or pipe it on stdin with "-").
Outputs land in data/videos/<slug>/: final.mp4, clean.mp4 (no captions, for
adding sound effects in an editor), voiceover.wav, captions.srt, timeline.json
and thumbnail.jpg.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from studio import director
from studio.models import VideoPlan
from studio.run import DEFAULT_OUT, Options, plan_from_script, render, save_plan


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Script in, AI video out.")
    p.add_argument("script", nargs="?", help="script file (.txt, .md or .json), or - for stdin")
    p.add_argument("--from-plan", type=Path, help="render an edited plan.json instead of a script")
    p.add_argument(
        "--check", action="store_true", help="check keys and providers; generates nothing"
    )
    p.add_argument("--plan-only", action="store_true", help="write plan.json and stop")
    p.add_argument("--title", default="", help="video title (default: from the script)")
    p.add_argument(
        "--aspect", default=os.getenv("STUDIO_ASPECT", "9:16"), choices=["9:16", "16:9", "1:1"]
    )
    p.add_argument(
        "--tts",
        default=os.getenv("STUDIO_TTS", "auto"),
        choices=["auto", "edge", "elevenlabs", "openai", "voicebox", "silent"],
    )
    p.add_argument(
        "--voice", default=os.getenv("STUDIO_VOICE", ""), help="voice name/id for the TTS provider"
    )
    p.add_argument(
        "--images",
        default=os.getenv("STUDIO_IMAGES", "auto"),
        choices=[
            "auto",
            "kling",
            "runware",
            "fal",
            "openai",
            "gemini",
            "pollinations",
            "placeholder",
        ],
    )
    p.add_argument(
        "--animate",
        default=os.getenv("STUDIO_ANIMATE", "auto"),
        choices=["auto", "kenburns", "kling", "fal"],
        help="auto = kling if keyed, else fal, else kenburns (local zoom/pan on stills)",
    )
    p.add_argument("--no-llm", action="store_true", help="skip the LLM art director")
    p.add_argument("--no-captions", action="store_true", help="do not burn captions into final.mp4")
    p.add_argument("--no-thumbnail", action="store_true", help="do not write thumbnail.jpg")
    p.add_argument("--cta", default="", help='call-to-action badge on the thumbnail, e.g. "New"')
    p.add_argument(
        "--transition", type=float, default=None, help="crossfade seconds (0 = hard cuts)"
    )
    p.add_argument("--music", type=Path, help="optional background music file")
    p.add_argument("--music-volume", type=float, default=0.12)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output root folder")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    opts = Options(
        tts=args.tts,
        voice=args.voice,
        images=args.images,
        animate=args.animate,
        use_llm=not args.no_llm,
        captions=not args.no_captions,
        music=args.music,
        music_volume=args.music_volume,
        thumbnail=not args.no_thumbnail,
        cta=args.cta,
    )
    if args.transition is not None:
        opts.transition = max(args.transition, 0.0)

    if args.check:
        from studio import doctor

        checks = doctor.run_checks(args.tts, args.images, args.animate)
        print(doctor.report(checks))
        return 0 if all(c.ok for c in checks) else 1

    if args.from_plan:
        plan = VideoPlan.model_validate(json.loads(args.from_plan.read_text(encoding="utf-8")))
        if any(not s.visual_prompt or not s.motion_prompt for s in plan.scenes):
            plan = director.direct(plan, use_llm=opts.use_llm)
        folder = args.from_plan.resolve().parent
    else:
        if not args.script:
            print("error: give a script file, '-' for stdin, or --from-plan", file=sys.stderr)
            return 2
        text = (
            sys.stdin.read()
            if args.script == "-"
            else Path(args.script).read_text(encoding="utf-8")
        )
        plan = plan_from_script(
            text, title=args.title, aspect_ratio=args.aspect, use_llm=opts.use_llm
        )
        folder = args.out / plan.slug

    if args.plan_only:
        path = save_plan(plan, folder)
        print(f"Plan with {len(plan.scenes)} scenes written to {path}")
        print(f"Edit it if you like, then run: python3 make_video.py --from-plan {path}")
        return 0

    result = render(plan, folder, opts)
    print(f"\nFinal video:     {result.final}")
    print(f"Without captions: {result.clean}")
    print(f"Timeline + SFX:  {result.timeline}")
    if result.thumbnail:
        print(f"Thumbnail:       {result.thumbnail}")
    print(
        f"Length: {result.duration:.1f}s, {len(result.plan.scenes)} scenes, "
        f"providers {result.providers}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
