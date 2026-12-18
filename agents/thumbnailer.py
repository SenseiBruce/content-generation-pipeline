"""
agents/thumbnailer.py

Stage 7b: make a YouTube thumbnail for each stitched video.

Uses the studio thumbnail stage (ported from IntelliThumb): Gemini designs the
look when GEMINI_API_KEY is set, otherwise a local design is used. The script's
``thumbnail_text`` (or a short headline from its title) is drawn on the hook
scene's image and saved next to the video as ``<video>_thumbnail.jpg``. Any
failure is logged and returns None, so a missing thumbnail never blocks an upload.
"""

from pathlib import Path
from typing import Dict, Optional

from pipeline.logger import get_logger
from studio import thumbnail

log = get_logger("thumbnailer")


def thumbnail_path_for(video_path: Path) -> Path:
    return video_path.with_name(f"{video_path.stem}_thumbnail.jpg")


def _spoken(script: dict) -> str:
    """Everything the video says or shows as text: narration and captions."""
    parts = []
    for scene in script.get("scenes") or []:
        if isinstance(scene, dict):
            parts.append(str(scene.get("voice_over") or ""))
            caption = scene.get("caption")
            if isinstance(caption, dict):
                parts.append(str(caption.get("text") or ""))
    return " ".join(parts)


def make_for_script(
    script: dict, image_map: Dict[int, Path], video_path: Path, use_ai: bool = True
) -> Optional[Path]:
    """Render the thumbnail for one approved script; returns its path or None."""
    if not image_map:
        log.warning("No scene images for '%s'; skipping thumbnail.", script.get("project_name"))
        return None
    hook_image = image_map[min(image_map)]
    title = str(script.get("title") or "").strip()
    words = thumbnail.script_text(str(script.get("thumbnail_text") or ""), title, _spoken(script))
    if not (title or words):
        log.warning("Script has no title; skipping thumbnail.")
        return None
    try:
        return thumbnail.make_thumbnail(
            Path(hook_image),
            title or words,
            thumbnail_path_for(video_path),
            aspect="9:16",
            use_ai=use_ai,
            text=words,
        )
    except Exception as exc:  # noqa: BLE001 - thumbnail is optional
        log.warning("Thumbnail failed for '%s': %s", script.get("project_name"), exc)
        return None
