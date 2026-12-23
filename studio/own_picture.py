"""Your own picture for a scene (``make_video.py --from-plan ... --picture 3=photo.jpg``).

The picture is turned upright, fitted to the video's shape and copied into the
video's ``assets`` folder; ``own_picture`` in ``plan.json`` names the copy. From
there on it is used like any other picture, except that nothing makes it, so it
costs nothing. The file is named after its content, so another picture means a
new motion clip. Your original is only read, and copies are never deleted.
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from studio.models import RESOLUTIONS, Scene, VideoPlan

PREFIX = "own_"
FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "AVIF")
# Fill the frame when at least this much of the picture stays in view; else show it whole.
MIN_KEPT = 0.7


class PictureError(ValueError):
    """The picture, or the scene it is for, can't be used."""


# ── The picture ──────────────────────────────────────────────────────────


def prepare(data: bytes, aspect: str) -> bytes:
    """A photo or drawing as an upright JPEG in the video's shape."""
    if data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"hevc", b"mif1", b"msf1"):
        raise PictureError(
            "that is a HEIC photo, which can't be read here. Open it in Preview and "
            "export it as JPEG first"
        )
    try:
        image = Image.open(io.BytesIO(data), formats=FORMATS)
    except Image.DecompressionBombError as exc:
        raise PictureError("that picture is too large; save a smaller copy first") from exc
    except (OSError, SyntaxError, ValueError) as exc:
        raise PictureError("that file is not a picture (use JPEG, PNG, WebP or GIF)") from exc
    try:
        image.load()
        fitted = _fit(_flat(ImageOps.exif_transpose(image)), RESOLUTIONS[aspect])
    except (OSError, SyntaxError, ValueError) as exc:
        raise PictureError(f"that picture is damaged ({exc})") from exc
    out = io.BytesIO()
    fitted.save(out, "JPEG", quality=93)
    return out.getvalue()


def _flat(image: Image.Image) -> Image.Image:
    """Plain RGB, with see-through parts on white."""
    if image.mode.startswith("I;16"):  # 16-bit greys would be cut off at white
        image = image.convert("I").point(lambda v: v * (1 / 256)).convert("L")
    if not image.has_transparency_data:
        return image.convert("RGB")
    layer = image.convert("RGBA")
    page = Image.new("RGBA", layer.size, "white")
    return Image.alpha_composite(page, layer).convert("RGB")


def _fit(image: Image.Image, size: Tuple[int, int]) -> Image.Image:
    """Fill the frame if little is cut off, else the whole picture over a blurred copy."""
    ratio, frame = image.width / image.height, size[0] / size[1]
    filled = ImageOps.fit(image, size, Image.Resampling.LANCZOS)
    if min(ratio / frame, frame / ratio) >= MIN_KEPT:
        return filled
    small = filled.resize((max(size[0] // 8, 1), max(size[1] // 8, 1)))
    back = small.filter(ImageFilter.GaussianBlur(6)).resize(size, Image.Resampling.BICUBIC)
    back = ImageEnhance.Brightness(back).enhance(0.6)
    scale = min(size[0] / image.width, size[1] / image.height)
    inner = (max(round(image.width * scale), 1), max(round(image.height * scale), 1))
    whole = image.resize(inner, Image.Resampling.LANCZOS)
    back.paste(whole, ((size[0] - inner[0]) // 2, (size[1] - inner[1]) // 2))
    return back


# ── The plan ─────────────────────────────────────────────────────────────


def _scene(plan: VideoPlan, scene_id: int) -> Scene:
    for scene in plan.scenes:
        if scene.id == scene_id:
            return scene
    raise PictureError(f"no scene {scene_id}; this video has scenes {[s.id for s in plan.scenes]}")


def attach(plan: VideoPlan, scene_id: int, data: bytes, assets: Optional[Path]) -> None:
    """Use this picture for a scene. Without ``assets`` nothing is written, only planned."""
    scene = _scene(plan, scene_id)
    ready = prepare(data, plan.aspect_ratio)
    name = f"{PREFIX}{scene_id:02d}_{hashlib.sha256(ready).hexdigest()[:10]}.jpg"
    if assets is not None:
        assets.mkdir(parents=True, exist_ok=True)
        (assets / name).write_bytes(ready)
    scene.own_picture = name


def detach(plan: VideoPlan, scene_id: int) -> None:
    """Back to the AI picture. The copy stays in ``assets``."""
    scene = _scene(plan, scene_id)
    if not scene.own_picture:
        raise PictureError(f"scene {scene_id} has no picture of yours to remove")
    scene.own_picture = ""


def apply(
    plan: VideoPlan, pictures: Sequence[str], remove: str, assets: Optional[Path]
) -> VideoPlan:
    """The plan with ``--picture 3=photo.jpg`` and ``--remove-picture 2,5`` done."""
    plan = plan.model_copy(deep=True)
    if remove:
        try:
            scenes = sorted({int(part) for part in remove.split(",") if part.strip()})
        except ValueError as exc:
            raise PictureError(
                f"--remove-picture takes scene numbers such as 3 or 2,5, got '{remove}'"
            ) from exc
        for scene_id in scenes:
            detach(plan, scene_id)
    for item in pictures:
        number, _, file = item.partition("=")
        if not number.strip().isdecimal() or not file.strip():
            raise PictureError(f"use --picture 3=photo.jpg (scene number, file), got '{item}'")
        path = Path(file.strip()).expanduser()
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise PictureError(f"can't read {path}: {exc.strerror}") from exc
        try:
            attach(plan, int(number), data, assets)
        except PictureError as exc:
            raise PictureError(f"{path.name}: {exc}") from exc
    return plan


def carry_over(old: VideoPlan, new: VideoPlan) -> List[int]:
    """Keep pictures when a script gets a new plan, for scenes whose words are the same.

    Returns the old scenes whose picture has no place in the new plan.
    """
    left = []
    for had in (s for s in old.scenes if s.own_picture):
        same = [s for s in new.scenes if s.narration == had.narration and not s.own_picture]
        if same and old.aspect_ratio == new.aspect_ratio:
            same[0].own_picture = had.own_picture
        else:
            left.append(had.id)
    return left


def path(scene: Scene, assets: Path) -> Path:
    """The scene's picture. The plan may only name a file directly in ``assets``."""
    file = assets / scene.own_picture
    if Path(scene.own_picture).name != scene.own_picture or not file.is_file():
        raise PictureError(
            f"Scene {scene.id}: your own picture is missing ({file}). Add it again with "
            f"--picture {scene.id}=photo.jpg, or use --remove-picture {scene.id}"
        )
    return file


def check(plan: VideoPlan, assets: Path) -> None:
    """Every picture of yours is there. Called before anything is paid for."""
    for scene in plan.scenes:
        if scene.own_picture:
            path(scene, assets)


def refuse_redo(plan: VideoPlan, scenes: Iterable[int]) -> None:
    """There is nothing to draw again in a scene that shows your own picture."""
    for scene in plan.scenes:
        if scene.id in set(scenes) and scene.own_picture:
            raise PictureError(
                f"scene {scene.id} shows your own picture. Use --picture {scene.id}=photo.jpg "
                f"for another one, --remove-picture {scene.id} for an AI picture, or "
                "--redo-part motion or voice"
            )
