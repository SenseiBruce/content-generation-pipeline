"""New captions on a finished video (``make_video.py --recaption <folder>``).

``clean.mp4`` is the same cut without captions, and every voice file has its
word timings beside it, so a caption look can be changed by burning captions
onto ``clean.mp4`` again. No voice, picture or motion is made, so it is free.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

from studio import assemble, captions, run
from studio.media import NO_CAPTIONS_HELP, MediaError, can_burn_captions
from studio.models import SceneAudio, VideoPlan


def recaption(folder: Path, look: str = "") -> List[Path]:
    """Burn the captions of a video, and of its sample, again. Returns the films changed.

    ``look`` is remembered in ``plan.json``, so later renders keep it. Without it
    the video's own look is used.
    """
    folder = folder.resolve()
    if folder.name == "sample" and (folder.parent / "plan.json").is_file():
        folder = folder.parent
    films = [
        f
        for f in (folder, folder / "sample")
        if (f / "timeline.json").is_file() and (f / "clean.mp4").is_file()
    ]
    if not films or not (folder / "plan.json").is_file():
        raise MediaError(f"there is no finished video in {folder}")
    if not can_burn_captions():
        raise MediaError(NO_CAPTIONS_HELP)
    plan = VideoPlan.model_validate_json((folder / "plan.json").read_text(encoding="utf-8"))
    plan.caption_look = look or plan.caption_look
    captions.pick_look(plan.caption_look)
    done = [_burn(film, folder / "assets", plan) for film in films]
    run.save_plan(plan, folder)
    return done


def _burn(film: Path, assets: Path, plan: VideoPlan) -> Path:
    timeline = json.loads((film / "timeline.json").read_text(encoding="utf-8"))
    audios, titles = _spoken(timeline, assets, plan)
    words = captions.absolute_words(
        audios, [s.get("voice_start", s["start"]) for s in timeline["scenes"]]
    )
    width, height = timeline["resolution"]
    # Written beside the old files first, so a failure leaves the video as it was.
    new_ass, new_final = film / ".new-captions.ass", film / ".new-final.mp4"
    try:
        new_ass.write_text(
            captions.build_ass(words, (width, height), titles, look=plan.caption_look),
            encoding="utf-8",
        )
        assemble.burn_captions(film / "clean.mp4", new_ass, new_final)
        new_final.replace(film / "final.mp4")
        new_ass.replace(film / "captions.ass")
    finally:
        new_ass.unlink(missing_ok=True)
        new_final.unlink(missing_ok=True)
    return film / "final.mp4"


def _spoken(
    timeline: Dict[str, Any], assets: Path, plan: VideoPlan
) -> Tuple[List[SceneAudio], List[Tuple[float, float, str]]]:
    """Word timings as rendered, and the on-screen text of scenes not rewritten since."""
    on_screen = {(s.id, s.narration): s.on_screen_text for s in plan.scenes}
    audios, titles = [], []
    for scene in timeline["scenes"]:
        voice = (scene.get("assets") or {}).get("voice")
        meta = (assets / voice).with_suffix(".json") if voice else None
        if meta is None or not meta.is_file():
            raise MediaError(
                f"the word timings of scene {scene['id']} are missing. Render the video once more "
                "with --from-plan (finished scenes are reused), then change the captions"
            )
        audios.append(SceneAudio.model_validate_json(meta.read_text(encoding="utf-8")))
        text = on_screen.get((scene["id"], scene["narration"]), "")
        titles.append((scene["start"], scene["end"], text))
    return audios, titles
