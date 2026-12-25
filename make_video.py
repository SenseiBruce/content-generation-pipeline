#!/usr/bin/env python3
"""
make_video.py — turn one script into a finished AI video.

    python3 make_video.py --ui                             # the same, in your browser
    python3 make_video.py my_script.txt
    python3 make_video.py --check                          # confirm keys, make nothing
    python3 make_video.py my_script.txt --aspect 16:9 --animate kling
    python3 make_video.py my_script.txt --plan-only        # review plan.json first
    python3 make_video.py my_script.txt --review           # length and pacing check, free
    python3 make_video.py --from-plan data/videos/<slug>/plan.json
    python3 make_video.py my_script.txt --fresh            # new prompts for a script made before
    python3 make_video.py my_script.txt --estimate         # price it, make nothing
    python3 make_video.py my_script.txt --max-cost 2       # refuse if over $2
    python3 make_video.py my_script.txt --storyboard       # only the pictures, on one page
    python3 make_video.py my_script.txt --sample 1         # first scene only, cheap test
    python3 make_video.py --from-plan data/videos/<slug>/plan.json --redo 3   # new picture, scene 3
    python3 make_video.py --from-plan data/videos/<slug>/plan.json --picture 3=photo.jpg   # yours
    python3 make_video.py my_script.txt --characters all   # 3D people act it out, free
    python3 make_video.py my_script.txt --song track.mp3 --song-hit 44   # drop on the big moment
    python3 make_video.py --recaption data/videos/<slug> --caption-look boxed   # restyle, free
    python3 make_video.py --phone-copy data/videos/<slug>   # under 6.5 MB, for WhatsApp or Drive
    python3 make_video.py --ready data/videos/<slug>        # is it fit to post?
    python3 make_video.py --export-timeline data/videos/<slug>   # editor files again
    python3 make_video.py --posting-kit data/videos/<slug>   # titles, captions, hashtags

Paste the ChatGPT script into a .txt/.md file (or pipe it on stdin with "-").
Outputs land in data/videos/<slug>/: final.mp4, clean.mp4 (no captions, for
adding sound effects in an editor), voiceover.wav, captions.srt, timeline.json,
timeline.fcpxml / timeline.edl / sfx_markers.edl (open in Resolve, Premiere or
Final Cut with scenes and SFX notes marked), thumbnail.jpg and cost.json (what
the voice, images and motion cost).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from pipeline.env import load_env

load_env(Path(__file__).parent / ".env")

from studio import (
    captions,
    characters,
    costs,
    own_picture,
    redo,
    script_check,
    storyboard,
    visuals,
)
from studio.media import MediaError
from studio.models import VideoPlan
from studio.music import MOODS
from studio.run import (
    DEFAULT_OUT,
    Options,
    PlanError,
    Result,
    estimate_cost,
    fill_prompts,
    plan_for_script,
    plan_from_script,
    render,
    sample_plan,
    save_plan,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Script in, AI video out.")
    p.add_argument("script", nargs="?", help="script file (.txt, .md or .json), or - for stdin")
    p.add_argument("--from-plan", type=Path, help="render an edited plan.json instead of a script")
    p.add_argument(
        "--check", action="store_true", help="check keys and providers; generates nothing"
    )
    p.add_argument(
        "--ui", action="store_true", help="open the studio in your browser instead of commands"
    )
    p.add_argument("--port", type=int, default=8765, help="port for --ui")
    p.add_argument("--plan-only", action="store_true", help="write plan.json and stop")
    p.add_argument(
        "--split-long",
        action="store_true",
        help="split any scene that would hold one picture for over ~12s into shorter scenes",
    )
    p.add_argument(
        "--review",
        action="store_true",
        help="print the length estimate and anything worth fixing in the script, and stop",
    )
    p.add_argument(
        "--export-timeline",
        type=Path,
        metavar="FOLDER",
        help="write timeline.fcpxml / timeline.edl again for a rendered video folder and stop",
    )
    p.add_argument(
        "--estimate", action="store_true", help="print what the video would cost and stop"
    )
    p.add_argument(
        "--max-cost",
        type=float,
        default=None,
        help="USD limit; stop before rendering if the estimate is higher (env STUDIO_MAX_COST)",
    )
    p.add_argument(
        "--sample",
        type=int,
        metavar="N",
        help="render only the first N scenes into <folder>/sample; the full video reuses them",
    )
    p.add_argument(
        "--redo",
        metavar="SCENES",
        help="with --from-plan: make these scenes again, e.g. 3 or 2,5; the rest is reused",
    )
    p.add_argument(
        "--redo-part",
        default="picture",
        choices=sorted(redo.PARTS),
        help="what --redo makes again: picture (and its clip, the default), motion, voice or all",
    )
    p.add_argument(
        "--picture",
        action="append",
        default=[],
        metavar="SCENE=FILE",
        help="use your own picture for a scene, free, e.g. 3=photo.jpg (repeat for more scenes)",
    )
    p.add_argument(
        "--remove-picture",
        default="",
        metavar="SCENES",
        help="go back to the AI picture for these scenes, e.g. 3 or 2,5",
    )
    p.add_argument(
        "--characters",
        default="",
        metavar="SCENES",
        help="free 3D characters instead of pictures: all, scene numbers such as 2,5, or off",
    )
    p.add_argument(
        "--fresh",
        action="store_true",
        help="write a new plan even if this script already has one (new prompts, new pictures)",
    )
    p.add_argument(
        "--storyboard",
        action="store_true",
        help="make only the pictures and a page showing them; the render reuses them",
    )
    p.add_argument("--title", default="", help="video title (default: from the script)")
    p.add_argument(
        "--aspect", default=os.getenv("STUDIO_ASPECT", "9:16"), choices=["9:16", "16:9", "1:1"]
    )
    p.add_argument(
        "--tts",
        default=os.getenv("STUDIO_TTS", "auto"),
        choices=["auto", "edge", "elevenlabs", "openai", "gemini", "kokoro", "voicebox", "silent"],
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
        choices=["auto", *visuals.ANIMATORS],
        help="auto = kling if keyed, else fal, else kenburns (local zoom/pan on stills); "
        "layers = free, the front of the picture moves apart from the back",
    )
    p.add_argument("--no-llm", action="store_true", help="skip the LLM art director")
    p.add_argument(
        "--finish",
        default="",
        choices=["painted", "none"],
        help="painted = vignette and film grain on every scene (default: the video's own)",
    )
    p.add_argument(
        "--caption-look",
        default="",
        choices=list(captions.LOOKS),
        help="style of the burned-in captions (default: the video's own, else classic)",
    )
    p.add_argument(
        "--recaption",
        type=Path,
        metavar="FOLDER",
        help="burn the captions of a finished video again, e.g. with --caption-look, and stop",
    )
    p.add_argument(
        "--phone-copy",
        type=Path,
        metavar="VIDEO",
        help="write a small copy of any video, or a finished video's folder, for sending; and stop",
    )
    p.add_argument("--phone-mb", type=float, default=6.5, help="size limit for --phone-copy")
    p.add_argument(
        "--phone-codec",
        default="hevc",
        choices=["hevc", "h264"],
        help="hevc is sharper; h264 plays on older phones and apps",
    )
    p.add_argument(
        "--ready",
        type=Path,
        nargs="+",
        metavar="VIDEO",
        help="check finished videos before posting: black, frozen, silent, too quiet, wrong shape",
    )
    p.add_argument("--no-captions", action="store_true", help="do not burn captions into final.mp4")
    p.add_argument("--no-thumbnail", action="store_true", help="do not write thumbnail.jpg")
    p.add_argument("--cta", default="", help='call-to-action badge on the thumbnail, e.g. "New"')
    p.add_argument(
        "--thumb-text",
        default="",
        help="words on the thumbnail (default: a short headline from the title)",
    )
    p.add_argument(
        "--covers",
        type=Path,
        metavar="FOLDER",
        help="draw three covers for a video from its own pictures, and stop (free)",
    )
    p.add_argument(
        "--use-cover",
        type=int,
        choices=(1, 2, 3),
        help="with --covers: use this one as the video's thumbnail.jpg",
    )
    p.add_argument(
        "--posting-kit",
        type=Path,
        metavar="FOLDER",
        help="write titles, captions and hashtags for a finished video, and stop",
    )
    p.add_argument(
        "--languages",
        default="",
        help="languages for --posting-kit, e.g. en,hi (the default) or en,hinglish",
    )
    p.add_argument(
        "--transition", type=float, default=None, help="crossfade seconds (0 = hard cuts)"
    )
    p.add_argument("--music", type=Path, help="music file, or a folder of mood folders")
    p.add_argument("--mood", choices=MOODS, default="", help="mood for a --music folder")
    p.add_argument(
        "--sfx", type=Path, help="folder of sounds for the SFX lines, or 'made' for built-in ones"
    )
    p.add_argument("--music-volume", type=float, default=0.12)
    p.add_argument(
        "--song", type=Path, help="also write a version with this song on it, and how to post it"
    )
    p.add_argument(
        "--song-hit", default="0", help="time in the video the song's drop lands on (44.2 or 0:44)"
    )
    p.add_argument("--song-start", help="time in the song to start from, instead of its drop")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output root folder")
    return p.parse_args(argv)


def ui_sound(args: argparse.Namespace) -> list[str]:
    """The sound flags the --ui page passes on to each video it renders."""
    flags = []
    for name, path in (("--music", args.music), ("--sfx", args.sfx)):
        if path:  # the page runs its commands from the repo, so make paths absolute
            flags += [name, str(path.resolve())]
    if args.music:
        flags += ["--music-volume", str(args.music_volume)]
    if args.mood:
        flags += ["--mood", args.mood]
    return flags


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.song:
        from studio import song

        if args.ui or args.music:
            other = "--ui" if args.ui else "--music"
            print(
                f"error: --song doesn't go with {other}; run add_song.py on the finished video",
                file=sys.stderr,
            )
            return 2
        try:
            song_hit = song.parse_time(args.song_hit)
            song_start = song.parse_time(args.song_start) if args.song_start else None
            song.check(args.song, song_hit, song_start)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    if args.ui:
        from studio import ui

        return ui.serve(args.out, args.port, sound=ui_sound(args))
    if args.sample is not None and args.sample < 1:
        print("error: --sample needs a number of scenes, 1 or more", file=sys.stderr)
        return 2
    if args.redo and not args.from_plan:
        print("error: --redo needs --from-plan <folder>/plan.json", file=sys.stderr)
        return 2
    opts = Options(
        tts=args.tts,
        voice=args.voice,
        images=args.images,
        animate=args.animate,
        use_llm=not args.no_llm,
        captions=not args.no_captions,
        music=args.music,
        music_volume=args.music_volume,
        mood=args.mood,
        sfx=args.sfx,
        thumbnail=not args.no_thumbnail,
        cta=args.cta,
        thumb_text=args.thumb_text,
        max_cost=args.max_cost,
    )
    if args.transition is not None:
        opts.transition = max(args.transition, 0.0)

    if args.posting_kit:
        from studio import posting

        try:
            page = posting.make(args.posting_kit, args.languages, use_llm=opts.use_llm)
        except (MediaError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(page.read_text(encoding="utf-8"))
        print(f"Saved in {page}")
        return 0

    if args.export_timeline:
        from studio import export

        try:
            written = export.write_all(args.export_timeline)
        except export.ExportError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        for path in written.values():
            print(path)
        return 0

    if args.recaption:
        from studio import recaption

        try:
            films = recaption.recaption(args.recaption, args.caption_look)
        except (MediaError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        for film in films:
            print(f"New captions: {film}")
        return 0

    if args.ready:
        from studio import ready

        good = True
        for path in args.ready:
            try:
                report = ready.check(path)
            except MediaError as exc:
                print(f"error: {exc}", file=sys.stderr)
                good = False
                continue
            print(ready.text(report))
            good = good and report.ok
        return 0 if good else 1

    if args.covers:
        from studio import covers

        try:
            if args.use_cover:
                print(f"Thumbnail: {covers.use(args.covers, args.use_cover)}")
                return 0
            for path in covers.make(args.covers, args.thumb_text):
                print(path)
        except (MediaError, OSError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"Use one: python3 make_video.py --covers {args.covers} --use-cover 2")
        return 0

    if args.phone_copy:
        from studio import phone_copy

        try:
            copy = phone_copy.make(args.phone_copy, args.phone_mb, args.phone_codec)
        except MediaError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"Phone copy: {copy} ({copy.stat().st_size / 1_000_000:.1f} MB)")
        return 0

    if args.check:
        from studio import doctor

        checks = doctor.run_checks(args.tts, args.images, args.animate)
        print(doctor.report(checks))
        return 0 if all(c.ok for c in checks) else 1

    if args.from_plan:
        plan = VideoPlan.model_validate(json.loads(args.from_plan.read_text(encoding="utf-8")))
        if args.split_long:
            plan, split = script_check.split_long_scenes(plan)
            if split:
                print(f"Split {split} long scene(s); now {len(plan.scenes)} scenes")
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
        if args.review:
            # Only reads the narration and title, so it never asks the LLM art
            # director (which can be a paid call).
            plan = plan_from_script(
                text,
                title=args.title,
                aspect_ratio=args.aspect,
                use_llm=False,
                split_long=args.split_long,
            )
        else:
            try:
                plan, reused = plan_for_script(
                    text,
                    args.out,
                    title=args.title,
                    aspect_ratio=args.aspect,
                    use_llm=opts.use_llm,
                    split_long=args.split_long,
                    fresh=args.fresh,
                )
            except PlanError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            if reused:
                print(
                    f"Same script as before: using the saved plan in {args.out / plan.slug} "
                    "(finished scenes are free; --fresh writes new prompts)"
                )
        folder = args.out / plan.slug

    if args.caption_look:
        plan.caption_look = args.caption_look
    if args.finish:
        plan.finish = "" if args.finish == "none" else args.finish

    if args.review:
        print(script_check.format_review(plan))
        facts = script_check.format_claims(plan)
        if facts:
            print(facts)
        return 0

    if args.picture or args.remove_picture:
        try:
            plan = own_picture.apply(
                plan,
                args.picture,
                args.remove_picture,
                None if args.estimate else folder / "assets",
            )
        except own_picture.PictureError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    if args.characters:
        try:
            plan = characters.apply(plan, args.characters)
        except characters.StageError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    # Prompts emptied in plan.json are written again; the others are kept.
    plan = fill_prompts(plan, use_llm=opts.use_llm)

    if args.plan_only:
        path = save_plan(plan, folder)
        print(script_check.format_review(plan))
        print(f"Plan with {len(plan.scenes)} scenes written to {path}")
        print(f"Edit it if you like, then run: python3 make_video.py --from-plan {path}")
        return 0

    if args.estimate:
        if opts.max_cost is None:
            opts.max_cost = costs.max_cost_from_env()
        est = estimate_cost(plan, opts)
        print(describe_estimate(est, len(plan.scenes)))
        print(script_check.format_review(plan))
        return 0

    out, assets, full = folder, folder / "assets", plan
    if args.sample:
        # The whole plan is saved first, so the full render uses these same prompts.
        save_plan(full, folder)
        plan, out = sample_plan(full, args.sample), folder / "sample"
        opts.thumbnail = False
    again = None
    if args.redo:
        try:
            wanted = redo.parse_scenes(args.redo)
            if args.redo_part == "picture":
                own_picture.refuse_redo(plan, wanted)
            if args.redo_part != "voice":
                characters.refuse_redo(plan, wanted, args.redo_part)
            again = redo.set_aside(out, assets, wanted, args.redo_part)
        except (redo.RedoError, own_picture.PictureError, characters.StageError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    def build() -> Result | storyboard.Storyboard:
        if args.storyboard:
            return storyboard.make(plan, out, opts, assets)
        return render(plan, out, opts, assets_dir=assets)

    try:
        result = build()
        failed = [s for s in result.stand_ins if again and s["scene"] in again.moved]
        if again and failed:
            print(describe_stand_ins(failed, folder / "plan.json"))
            print("Keeping the old take of those scenes.")
            again.put_back({s["scene"] for s in failed})
            result = build()
        if again and again.moved:
            print(f"\nThe old take is kept in {again.old}")
        again = None  # done; nothing left to put back
    except costs.BudgetExceeded as exc:
        print(f"Not rendered: {exc}", file=sys.stderr)
        return 3
    except (MediaError, own_picture.PictureError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        if again:  # the render didn't finish: leave the video as it was
            again.put_back(list(again.moved))
    if isinstance(result, storyboard.Storyboard):
        print(f"\nStoryboard: {result.page} (open it in a browser)")
        print(costs.format_line(result.cost))
        if result.stand_ins:
            print(describe_stand_ins(result.stand_ins, folder / "plan.json", " --storyboard"))
        est = estimate_cost(plan, opts)
        rest = est["full_render"] - est["by_stage"].get("images", 0.0)
        redo_command = f"python3 make_video.py --from-plan {folder / 'plan.json'}"
        print(f"New picture for scene 3: {redo_command} --storyboard --redo 3")
        print(f"Make the video (about ${rest:.2f} more, for voice and motion): {redo_command}")
        return 0
    print(f"\nFinal video:     {result.final}")
    print(f"Without captions: {result.clean}")
    print(f"Timeline + SFX:  {result.timeline}")
    fcp = result.folder / "timeline.fcpxml"
    if fcp.exists():
        print(f"Editor timeline: {fcp} (and timeline.edl)")
    if result.thumbnail:
        print(f"Thumbnail:       {result.thumbnail}")
    print(
        f"Length: {result.duration:.1f}s, {len(result.plan.scenes)} scenes, "
        f"providers {result.providers}"
    )
    if result.cost:
        print(costs.format_line(result.cost))
    if result.stand_ins:
        # A sample's plan holds only its own scenes; the full plan retries them just as well.
        print(describe_stand_ins(result.stand_ins, folder / "plan.json"))
    if args.sample:
        whole = estimate_cost(full, opts)["full_render"]
        print(f"\nThis was a sample: {len(plan.scenes)} of {len(full.scenes)} scenes.")
        print(f"Full video, reusing them: python3 make_video.py --from-plan {folder / 'plan.json'}")
        print(f"Estimated ${whole:.2f} from scratch, less what the sample already paid for.")
        if args.song:
            print("The song goes on the full video, not on a sample.")
    elif args.song:
        try:
            added = song.add(result.final, args.song, song_hit, song_start)
        except (MediaError, ValueError) as exc:
            print(f"error: the video is finished, but the song isn't on it: {exc}", file=sys.stderr)
            return 1
        print(f"\nWith the song:   {added.preview}\n")
        print(added.note.read_text(encoding="utf-8"))
    return 0


def describe_stand_ins(stand_ins: list[dict], plan: Path, flags: str = "") -> str:
    lines = [f"\nNOTE: {len(stand_ins)} item(s) came from a fallback, not the provider you chose:"]
    for s in stand_ins:
        lines.append(
            f"  scene {s['scene']} {s['stage']}: {s['used']} instead of {s['wanted']}"
            f" ({s['reason']})"
        )
    lines.append(f"Retry just these: python3 make_video.py --from-plan {plan}{flags}")
    return "\n".join(lines)


def describe_estimate(est: dict, scenes: int) -> str:
    p = est["providers"]
    lines = [
        f"Estimated cost from scratch: ${est['full_render']:.2f} for {scenes} scenes",
        f"  voice {p['tts']}, images {p['images']}, motion {p['animate']}",
    ]
    for stage, amount in est["by_stage"].items():
        lines.append(f"  {stage}: ${amount:.2f}")
    if est["unpriced"]:
        lines.append(f"  no price for {', '.join(est['unpriced'])} (add it to STUDIO_RATES)")
    if est.get("max_cost") is not None:
        verdict = "within" if est["full_render"] <= est["max_cost"] else "OVER"
        lines.append(f"  {verdict} the ${est['max_cost']:.2f} limit")
    lines.append("Cached scenes cost nothing on a re-render; LLM calls are not counted.")
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nStopped. Finished scenes are kept and reused next time.", file=sys.stderr)
        sys.exit(130)
