"""Script in, video out. Orchestrates parse -> direct -> voice -> visuals -> assemble.

Every stage caches its output in the project folder (``data/videos/<slug>/``),
keyed on its inputs, so a re-run after editing ``plan.json`` only regenerates
the scenes that changed.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from pipeline.logger import get_logger
from studio import assemble, captions, director, thumbnail, visuals, voice
from studio.models import SceneAudio, SceneTiming, VideoPlan
from studio.parser import parse_script

log = get_logger("studio")

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "data" / "videos"


@dataclass
class Options:
    tts: str = "auto"
    voice: str = ""
    images: str = "auto"
    animate: str = "auto"  # kenburns | kling | fal; auto = kling, then fal, else kenburns
    use_llm: bool = True
    captions: bool = True
    transition: float = assemble.TRANSITION
    music: Optional[Path] = None
    music_volume: float = 0.12
    workers: int = 4
    thumbnail: bool = True  # write thumbnail.jpg from the first scene's image
    cta: str = ""  # optional call-to-action badge on the thumbnail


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


def plan_from_script(
    script_text: str,
    title: str = "",
    aspect_ratio: str = "9:16",
    use_llm: bool = True,
) -> VideoPlan:
    plan = parse_script(script_text, title=title, aspect_ratio=aspect_ratio)
    log.info("Parsed script into %d scenes: '%s'", len(plan.scenes), plan.title)
    return director.direct(plan, use_llm=use_llm, log=log)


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


def _make_image(plan: VideoPlan, i: int, assets: Path, provider: str) -> Path:
    prompt = director.image_prompt(plan, i)
    scene = plan.scenes[i]
    try:
        return visuals.generate_image(prompt, scene.id, plan.aspect_ratio, assets, provider)
    except Exception as exc:  # noqa: BLE001
        if provider in ("pollinations", "placeholder"):
            raise
        log.warning("Scene %d: %s failed (%s); trying pollinations.", scene.id, provider, exc)
        return visuals.generate_image(prompt, scene.id, plan.aspect_ratio, assets, "pollinations")


def render(plan: VideoPlan, folder: Path, opts: Options) -> Result:
    started = time.monotonic()
    assets = folder / "assets"
    work = folder / "work"
    assets.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    save_plan(plan, folder)

    tts = voice.pick_provider(opts.tts)
    img = visuals.pick_image_provider(opts.images)
    animator = visuals.pick_animator(opts.animate)
    providers = {"tts": tts, "images": img, "animate": animator}
    log.info("Providers: voice=%s images=%s motion=%s", tts, img, animator)
    n = len(plan.scenes)

    # 1. Voiceover and images run in parallel; both are network-bound.
    with ThreadPoolExecutor(max_workers=max(opts.workers, 1)) as pool:
        audio_jobs = [
            pool.submit(voice.synthesize, s.narration, s.id, assets, tts, opts.voice)
            for s in plan.scenes
        ]
        image_jobs = [pool.submit(_make_image, plan, i, assets, img) for i in range(n)]
        audios: List[SceneAudio] = [j.result() for j in audio_jobs]
        log.info("Voiceover ready for %d scenes", n)
        images: List[Path] = [j.result() for j in image_jobs]
        log.info("Images ready for %d scenes", n)

    # 2. Timing comes from the voice.
    lengths = assemble.scene_lengths([a.duration for a in audios])
    starts = assemble.scene_starts(lengths)
    transition = opts.transition if n > 1 else 0.0
    if transition:
        transition = min(transition, min(lengths) / 2)
    clip_lengths = [lengths[i] + (transition if i > 0 else 0.0) for i in range(n)]

    # 3. Motion: optional image-to-video, falling back to Ken Burns per scene.
    motion: List[Optional[Path]] = [None] * n
    if animator != "kenburns":
        with ThreadPoolExecutor(max_workers=3) as pool:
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
                )
                for i in range(n)
            }
            for i, job in jobs.items():
                try:
                    motion[i] = job.result()
                except Exception as exc:  # noqa: BLE001
                    log.warning("Scene %d animation failed (%s); using Ken Burns.", i + 1, exc)

    size = plan.resolution
    clips: List[Path] = []
    for i in range(n):
        out = work / f"clip_{i:02d}.mp4"
        clip = motion[i]
        if clip is not None:
            clips.append(assemble.render_motion(clip, clip_lengths[i], size, out))
        else:
            clips.append(assemble.render_still(images[i], clip_lengths[i], i, size, out))
    log.info("Rendered %d scene clips", n)

    # 4. Assemble picture, sound and captions.
    silent = assemble.join_clips(clips, starts, work / "video_silent.mp4", transition)
    voiceover = assemble.build_voiceover(
        [Path(a.path) for a in audios], lengths, work, folder / "voiceover.wav"
    )
    clean = assemble.mux(silent, voiceover, folder / "clean.mp4", opts.music, opts.music_volume)

    words = captions.absolute_words(audios, starts)
    titles = [
        (starts[i], starts[i] + lengths[i], s.on_screen_text) for i, s in enumerate(plan.scenes)
    ]
    ass_path, srt_path = folder / "captions.ass", folder / "captions.srt"
    captions.write_captions(words, size, titles, ass_path, srt_path)
    final = folder / "final.mp4"
    if opts.captions:
        assemble.burn_captions(clean, ass_path, final)
    else:
        final.write_bytes(clean.read_bytes())

    total = round(sum(lengths), 3)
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
                "scenes": [
                    SceneTiming(
                        id=s.id,
                        start=starts[i],
                        end=round(starts[i] + lengths[i], 3),
                        narration=s.narration,
                        visual=s.visual_prompt,
                        sfx=s.sfx,
                        visual_path=_rel(motion[i] or images[i], folder),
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
    thumb = _make_thumbnail(plan, images[0], folder, opts) if opts.thumbnail else None
    log.info(
        "Done in %.0fs: %s (%.1fs video, %d scenes)", time.monotonic() - started, final, total, n
    )
    return Result(folder, plan, final, clean, timeline, total, providers, thumb)


def _make_thumbnail(plan: VideoPlan, image: Path, folder: Path, opts: Options) -> Optional[Path]:
    """Thumbnail from the hook scene's still. A failure here never fails the video."""
    try:
        return thumbnail.make_thumbnail(
            image,
            plan.title,
            folder / "thumbnail.jpg",
            aspect=plan.aspect_ratio,
            cta_text=opts.cta,
            use_ai=opts.use_llm,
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
