"""Script in, video out. Orchestrates parse -> direct -> voice -> visuals -> assemble.

Every stage caches its output in the project folder (``data/videos/<slug>/``),
keyed on its inputs, so a re-run after editing ``plan.json`` only regenerates
the scenes that changed.

Each render also writes ``timeline.fcpxml``, ``timeline.edl`` and
``sfx_markers.edl`` (see ``studio/export.py``) so Resolve, Premiere or Final
Cut opens the video with its scenes and SFX notes already marked.

Each render also writes ``cost.json``: what the voice, images and motion cost,
priced from ``studio/rates.json``. With ``max_cost`` set, a render whose
from-scratch estimate is over the limit stops before any paid call.
"""

from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from pipeline.logger import get_logger
from studio import (
    assemble,
    captions,
    characters,
    costs,
    covers,
    director,
    export,
    foley,
    kokoro,
    layers,
    music,
    own_picture,
    script_check,
    sfx,
    story,
    thumbnail,
    visuals,
    voice,
)
from studio.media import NO_CAPTIONS_HELP, MediaError, can_burn_captions, short_hash
from studio.models import SceneAudio, SceneTiming, VideoPlan
from studio.parser import parse_script

log = get_logger("studio")

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "data" / "videos"


class PlanError(ValueError):
    """The saved plan.json is broken."""


@dataclass
class Options:
    tts: str = "auto"
    voice: str = ""
    images: str = "auto"
    animate: str = "auto"  # kenburns | layers | kling | fal; auto = kling, then fal, else kenburns
    use_llm: bool = True
    captions: bool = True
    transition: float = assemble.TRANSITION
    music: Optional[Path] = None
    music_volume: float = 0.12
    mood: str = ""  # for a music folder; empty = read it from the narration
    sfx: Optional[Path] = None  # folder of sound files matched to the script's SFX cues
    workers: int = 4
    thumbnail: bool = True  # write thumbnail.jpg from the first scene's image
    cta: str = ""  # optional call-to-action badge on the thumbnail
    thumb_text: str = ""  # words on the thumbnail (default: the plan's, else from the title)
    max_cost: Optional[float] = None  # USD; stop before rendering if the estimate is higher


@dataclass
class Result:
    folder: Path
    plan: VideoPlan
    final: Path
    clean: Path
    timeline: Path
    duration: float
    providers: Dict[str, str] = field(default_factory=dict)
    thumbnail: Optional[Path] = None
    cost: Dict[str, Any] = field(default_factory=dict)
    # Scenes a fallback made: {"scene", "stage", "wanted", "used", "reason"}
    stand_ins: List[Dict[str, Any]] = field(default_factory=list)


def plan_from_script(
    script_text: str,
    title: str = "",
    aspect_ratio: str = "9:16",
    use_llm: bool = True,
    split_long: bool = False,
) -> VideoPlan:
    plan = parse_script(script_text, title=title, aspect_ratio=aspect_ratio)
    log.info("Parsed script into %d scenes: '%s'", len(plan.scenes), plan.title)
    if split_long:
        plan, n = script_check.split_long_scenes(plan)
        if n:
            log.info("Split %d long scene(s); now %d scenes", n, len(plan.scenes))
    return director.direct(plan, use_llm=use_llm, log=log)


def plan_for_script(
    script_text: str,
    out_root: Path,
    title: str = "",
    aspect_ratio: str = "9:16",
    use_llm: bool = True,
    split_long: bool = False,
    fresh: bool = False,
) -> Tuple[VideoPlan, bool]:
    """The plan for a script, and whether it is the one an earlier run saved.

    The art director words its prompts anew on every call, and a changed prompt
    means a new, paid picture. So the same script with the same options gets its
    saved plan back, edits included, unless ``fresh`` is set.
    """
    directed = use_llm and bool(os.getenv("OPENROUTER_API_KEY"))
    key = short_hash(script_text.strip(), title, aspect_ratio, directed, split_long)
    parsed = parse_script(script_text, title=title, aspect_ratio=aspect_ratio)
    saved = out_root / parsed.slug / "plan.json"
    old: Optional[VideoPlan] = None
    if saved.exists():
        try:
            old = VideoPlan.model_validate_json(saved.read_text(encoding="utf-8"))
        except ValueError as exc:
            if not fresh:
                raise PlanError(
                    f"{saved} can't be read ({str(exc).splitlines()[0]}). "
                    "Fix it, or use --fresh to write a new plan"
                ) from exc
        if old and old.script_key == key and not fresh:
            return old, True
    plan = plan_from_script(script_text, title, aspect_ratio, use_llm, split_long)
    for scene in own_picture.carry_over(old, plan) if old else []:
        log.warning("Your own picture for old scene %d isn't in the new plan; add it again.", scene)
    if old:
        characters.carry_over(old, plan)
    return plan.model_copy(update={"script_key": key}), False


def fill_prompts(plan: VideoPlan, use_llm: bool = True) -> VideoPlan:
    """Write the prompts a plan is missing. Prompts it already has stay word for word,
    because changing one would throw away (and bill again) a finished picture."""
    if all(s.visual_prompt and s.motion_prompt for s in plan.scenes):
        return plan
    filled = director.direct(plan, use_llm=use_llm, log=log)
    for had, now in zip(plan.scenes, filled.scenes):
        now.visual_prompt = had.visual_prompt or now.visual_prompt
        now.motion_prompt = had.motion_prompt or now.motion_prompt
    return filled


def save_plan(plan: VideoPlan, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "plan.json"
    path.write_text(json.dumps(plan.model_dump(), indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def _rel(path: Path, folder: Path) -> str:
    try:
        return str(path.resolve().relative_to(folder.resolve()))
    except ValueError:
        return str(path)


@contextmanager
def worker_pool(workers: int) -> Iterator[ThreadPoolExecutor]:
    """Threads for paid calls. When the render stops, by Ctrl-C or an error, calls in
    progress finish and those still waiting never start (a plain pool would run them all)."""
    pool = ThreadPoolExecutor(max_workers=max(workers, 1))
    try:
        yield pool
    except BaseException:
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    pool.shutdown()


def _reason(exc: BaseException) -> str:
    """Why a provider failed, short enough for one line."""
    return " ".join(str(exc.__cause__ or exc).split())[:200]


def _make_image(
    plan: VideoPlan, i: int, assets: Path, provider: str
) -> Tuple[Path, str, Optional[str]]:
    """The scene's still, the provider that made it, and why it isn't the one asked for."""
    prompt = director.image_prompt(plan, i)
    scene = plan.scenes[i]
    if characters.instead_of_picture(scene):
        return characters.still(scene, plan.resolution, assets), characters.PROVIDER, None
    if scene.own_picture:
        return own_picture.path(scene, assets), "own", None
    try:
        path = visuals.generate_image(prompt, scene.id, plan.aspect_ratio, assets, provider)
        return path, provider, None
    except Exception as exc:  # noqa: BLE001
        if provider in ("pollinations", "placeholder"):
            raise
        log.warning("Scene %d: %s failed (%s); trying pollinations.", scene.id, provider, exc)
        path = visuals.generate_image(prompt, scene.id, plan.aspect_ratio, assets, "pollinations")
        return path, "pollinations", _reason(exc)


def _stamp(path: Path) -> Tuple[int, int]:
    st = path.stat()
    return st.st_mtime_ns, st.st_size


def estimate_cost(plan: VideoPlan, opts: Options) -> Dict[str, Any]:
    """What rendering ``plan`` from scratch would cost with the providers ``opts`` pick."""
    providers = {
        "tts": voice.pick_provider(opts.tts),
        "images": visuals.pick_image_provider(opts.images),
        "animate": visuals.pick_animator(opts.animate),
    }
    return {
        "providers": providers,
        **costs.summarize(costs.estimate(plan, providers), opts.max_cost),
    }


def sample_plan(plan: VideoPlan, scenes: int) -> VideoPlan:
    """The first ``scenes`` scenes of a plan, for a cheap test render."""
    if scenes < 1:
        raise ValueError("a sample needs at least 1 scene")
    return plan.model_copy(update={"scenes": plan.scenes[:scenes]}, deep=True)


def render(
    plan: VideoPlan, folder: Path, opts: Options, assets_dir: Optional[Path] = None
) -> Result:
    """Render ``plan`` into ``folder``.

    ``assets_dir`` (default ``folder/assets``) is where voice, images and clips are
    kept, so a sample can share what it paid for with the full video.
    """
    started = time.monotonic()
    assets = assets_dir or folder / "assets"
    work = folder / "work"
    own_picture.check(plan, assets)
    characters.check(plan)
    assets.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    save_plan(plan, folder)
    # Picked before any paid call, so a wrong path or an empty folder costs nothing.
    words_told = " ".join([plan.title] + [s.narration for s in plan.scenes])
    try:
        track, mood = music.choose(opts.music, words_told, seed=plan.title, mood=opts.mood)
    except ValueError as exc:
        raise MediaError(str(exc)) from exc
    try:
        folder_of_sounds = opts.sfx
        if folder_of_sounds and folder_of_sounds.name == "made" and not folder_of_sounds.is_dir():
            folder_of_sounds = foley.write(assets / "made_sounds")
        sounds = sfx.library(folder_of_sounds) if folder_of_sounds else []
    except ValueError as exc:
        raise MediaError(str(exc)) from exc
    if track and mood:
        log.info("Music: %s (%s)", track.name, mood)

    for finding in script_check.review(plan):
        if finding.level == "warn":
            log.warning("Script check: %s", finding)
    tts = voice.pick_provider(opts.tts)
    img = visuals.pick_image_provider(opts.images)
    animator = visuals.pick_animator(opts.animate)
    providers = {"tts": tts, "images": img, "animate": animator}
    log.info("Providers: voice=%s images=%s motion=%s", tts, img, animator)
    n = len(plan.scenes)
    rates = costs.load_rates()
    max_cost = opts.max_cost if opts.max_cost is not None else costs.max_cost_from_env()
    planned = costs.summarize(costs.estimate(plan, providers, rates), max_cost)
    log.info("Estimated cost from scratch: $%.2f", planned["full_render"])
    costs.check_budget(planned, max_cost)
    # Captions are burned in last; find out now, not after paying for every scene.
    captions.pick_look(plan.caption_look)
    story.check_finish(plan.finish)
    if tts == "kokoro":
        try:
            kokoro.ready(opts.voice or voice.DEFAULT_VOICES[tts])
        except kokoro.KokoroError as exc:
            raise MediaError(str(exc)) from exc
    if animator == "layers":
        try:
            layers.ready()
        except layers.LayersError as exc:
            raise MediaError(str(exc)) from exc
    if opts.captions and not can_burn_captions():
        raise MediaError(NO_CAPTIONS_HELP)
    # A file that is still here, unchanged, afterwards was reused from the cache. One the
    # stage threw away and made again (too small, missing its metadata) has a new mtime.
    before = {p.name: _stamp(p) for p in assets.iterdir() if p.is_file()}

    def reused(path: Path) -> bool:
        return path.name in before and path.exists() and _stamp(path) == before[path.name]

    # 1. Voiceover and images run in parallel; both are network-bound.
    with worker_pool(opts.workers) as pool:
        audio_jobs = [
            pool.submit(
                voice.synthesize,
                s.narration,
                s.id,
                assets,
                tts,
                opts.voice,
                before=plan.scenes[i - 1].narration if i else "",
                after=plan.scenes[i + 1].narration if i + 1 < n else "",
            )
            for i, s in enumerate(plan.scenes)
        ]
        image_jobs = [pool.submit(_make_image, plan, i, assets, img) for i in range(n)]
        audios: List[SceneAudio] = [j.result() for j in audio_jobs]
        log.info("Voiceover ready for %d scenes", n)
        made = [j.result() for j in image_jobs]
        images: List[Path] = [path for path, _, _ in made]
        stand_ins: List[Dict[str, Any]] = [
            {"scene": s.id, "stage": "image", "wanted": img, "used": used, "reason": why}
            for s, (_, used, why) in zip(plan.scenes, made)
            if why is not None
        ]
        log.info("Images ready for %d scenes", n)

    # 2. Timing comes from the voice.
    pauses = [s.pause for s in plan.scenes]
    lengths = assemble.scene_lengths([a.duration for a in audios], pauses=pauses)
    starts = assemble.scene_starts(lengths)
    spoken_at = [round(start + wait, 3) for start, wait in zip(starts, pauses)]
    transition = opts.transition if n > 1 else 0.0
    if transition:
        transition = min(transition, min(lengths) / 2)
    clip_lengths = [lengths[i] + (transition if i > 0 else 0.0) for i in range(n)]

    # 3. Motion: optional image-to-video, falling back to Ken Burns per scene.
    motion: List[Optional[Path]] = [None] * n
    staged = [i for i in range(n) if plan.scenes[i].stage]
    others = [i for i in range(n) if i not in staged]
    if animator != "kenburns" and others:
        with worker_pool(3) as pool:
            jobs = {
                i: pool.submit(
                    visuals.animate_image,
                    images[i],
                    plan.scenes[i].motion_prompt,
                    clip_lengths[i],
                    plan.scenes[i].id,
                    plan.aspect_ratio,
                    assets,
                    animator,
                    **(
                        {
                            "big_text": plan.scenes[i].big_text,
                            **(
                                {"underline": plan.scenes[i].underline}
                                if plan.scenes[i].underline
                                else {}
                            ),
                        }
                        if animator == "layers" and plan.scenes[i].big_text
                        else {}
                    ),
                )
                for i in others
            }
            for i, job in jobs.items():
                try:
                    motion[i] = job.result()
                except Exception as exc:  # noqa: BLE001
                    log.warning("Scene %d animation failed (%s); using Ken Burns.", i + 1, exc)
                    stand_ins.append(
                        {
                            "scene": plan.scenes[i].id,
                            "stage": "motion",
                            "wanted": animator,
                            "used": "kenburns",
                            "reason": _reason(exc),
                        }
                    )

    size = plan.resolution
    scores = story.scores([s.score for s in plan.scenes])
    clocks = story.clocks([s.clock for s in plan.scenes])
    for i in staged:
        log.info("Scene %d: filming its characters", plan.scenes[i].id)
        motion[i] = characters.clip(plan.scenes[i], clip_lengths[i], size, assets, images[i])
    clips: List[Path] = []
    falling = drifting = 0.0
    for i in range(n):
        out = work / f"clip_{i:02d}.mp4"
        clip = motion[i]
        if clip is not None:
            made_clip = assemble.render_motion(clip, clip_lengths[i], size, out)
        else:
            made_clip = assemble.render_still(images[i], clip_lengths[i], i, size, out)
        # Layers put the big type behind the person; anything else gets it on top.
        text = plan.scenes[i].big_text
        if animator == "layers" and clip is not None and i not in staged:
            text = ""
        hit = bool(plan.scenes[i].big_text)
        paper = plan.scenes[i].confetti
        # Scenes in a row share one fall, so it does not start over at the cut.
        falling = falling + lengths[i - 1] if paper and i and plan.scenes[i - 1].confetti else 0.0
        smoke = plan.scenes[i].haze
        drifting = drifting + lengths[i - 1] if smoke and i and plan.scenes[i - 1].haze else 0.0
        dressed = story.dress(
            made_clip,
            text,
            plan.finish,
            size,
            assets,
            hit,
            scores[i],
            paper,
            falling,
            smoke,
            drifting,
            clocks[i],
            plan.scenes[i].sweep,
            plan.scenes[i].underline,
        )
        clips.append(dressed)
    log.info("Rendered %d scene clips", n)

    # 4. Assemble picture, sound and captions.
    silent = assemble.join_clips(clips, starts, work / "video_silent.mp4", transition)
    voiceover = assemble.build_voiceover(
        [Path(a.path) for a in audios], lengths, work, folder / "voiceover.wav", pauses
    )
    loudness: Dict[str, Any] = {}
    effects = sfx.place([s.sfx for s in plan.scenes], starts, sounds)
    if sounds:
        cues = sum(len(s.sfx) for s in plan.scenes)
        log.info("Sound effects: placed %d of %d cues", len(effects), cues)
    clean = assemble.mux(
        silent,
        voiceover,
        folder / "clean.mp4",
        track,
        opts.music_volume,
        report=loudness,
        effects=effects,
    )

    words = captions.absolute_words(audios, spoken_at)
    titles = [
        (starts[i], starts[i] + lengths[i], s.on_screen_text) for i, s in enumerate(plan.scenes)
    ]
    ass_path, srt_path = folder / "captions.ass", folder / "captions.srt"
    captions.write_captions(words, size, titles, ass_path, srt_path, plan.caption_look)
    final = folder / "final.mp4"
    if opts.captions:
        assemble.burn_captions(clean, ass_path, final)
    else:
        final.write_bytes(clean.read_bytes())

    total = round(sum(lengths), 3)
    items: List[costs.Item] = []
    for i, s in enumerate(plan.scenes):
        items.append(
            costs.voice_item(
                tts,
                s.id,
                len(voice.spoken_text(s.narration)),
                audios[i].duration,
                rates,
                cached=reused(Path(audios[i].path)),
            )
        )
        items.append(
            costs.image_item(made[i][1], s.id, plan.aspect_ratio, rates, cached=reused(images[i]))
        )
        clip = motion[i]
        if clip is not None:
            items.append(
                costs.motion_item(
                    characters.PROVIDER if s.stage else animator,
                    s.id,
                    clip_lengths[i],
                    rates,
                    cached=reused(clip),
                )
            )
    spent = costs.summarize(items, max_cost)
    (folder / "cost.json").write_text(
        json.dumps(costs.to_json(items, spent), indent=2), encoding="utf-8"
    )
    timeline = folder / "timeline.json"
    timeline.write_text(
        json.dumps(
            {
                "title": plan.title,
                "aspect_ratio": plan.aspect_ratio,
                "resolution": list(size),
                "fps": assemble.FPS,
                "duration": total,
                "providers": providers,
                "stand_ins": stand_ins,
                "loudness": loudness,
                "music": {"file": track.name, "mood": mood} if track else None,
                "sfx_placed": [
                    {"file": e.path.name, "start": e.start, "cue": e.cue} for e in effects
                ],
                "cost": {k: v for k, v in spent.items() if k != "max_cost"},
                "scenes": [
                    SceneTiming(
                        id=s.id,
                        start=starts[i],
                        voice_start=spoken_at[i],
                        end=round(starts[i] + lengths[i], 3),
                        narration=s.narration,
                        visual=s.visual_prompt,
                        sfx=s.sfx,
                        visual_path=_rel(motion[i] or images[i], folder),
                        assets={
                            kind: Path(path).name
                            for kind, path in (
                                ("voice", audios[i].path),
                                ("image", images[i]),
                                ("motion", motion[i]),
                            )
                            if path is not None
                        },
                    ).model_dump()
                    for i, s in enumerate(plan.scenes)
                ],
                "sfx_cues": [
                    {"scene": s.id, "at": starts[i], "note": note}
                    for i, s in enumerate(plan.scenes)
                    for note in s.sfx
                ],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    try:
        export.write_all(folder)
    except Exception as exc:  # noqa: BLE001 - editor files are a convenience
        log.warning("Editor timeline export failed (%s); timeline.json is still there", exc)
    thumb = _make_thumbnail(plan, images[0], folder, opts) if opts.thumbnail else None
    log.info(
        "Done in %.0fs: %s (%.1fs video, %d scenes). %s",
        time.monotonic() - started,
        final,
        total,
        n,
        costs.format_line(spent),
    )
    return Result(folder, plan, final, clean, timeline, total, providers, thumb, spent, stand_ins)


def _make_thumbnail(plan: VideoPlan, image: Path, folder: Path, opts: Options) -> Optional[Path]:
    """Thumbnail from the hook scene's still. A failure here never fails the video."""
    if covers.picked(folder) and not (opts.cta or opts.thumb_text):
        log.info("Keeping the cover you picked: %s", folder / "thumbnail.jpg")
        return folder / "thumbnail.jpg"
    try:
        return thumbnail.make_thumbnail(
            image,
            plan.title,
            folder / "thumbnail.jpg",
            aspect=plan.aspect_ratio,
            cta_text=opts.cta,
            use_ai=opts.use_llm,
            text=opts.thumb_text or str(getattr(plan, "thumbnail_text", "") or ""),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("Thumbnail failed (%s); the video is unaffected.", exc)
        return None


def make_video(
    script_text: str,
    out_root: Path = DEFAULT_OUT,
    title: str = "",
    aspect_ratio: str = "9:16",
    opts: Optional[Options] = None,
) -> Result:
    opts = opts or Options()
    plan = plan_from_script(script_text, title, aspect_ratio, use_llm=opts.use_llm)
    return render(plan, out_root / plan.slug, opts)
