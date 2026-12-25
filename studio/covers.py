"""Three covers to pick from, made from a video's own pictures.

``thumbnail.py`` makes one cover from the first scene. This makes three different ones,
each a different picture and layout, so there is something to choose:

1. **top**: the opening picture, bold words in the calmer half.
2. **number**: the scene with huge type (a year, a score), that number big and gold,
   the words small under it. Without one, a late scene, with the first line gold.
3. **base**: the picture that stands out most from those two, darkened
   at the foot, words on the left.

Instagram cuts a 9:16 cover to 3:4 on the profile page, so on an upright cover all
words stay inside that middle part. Free: drawn with Pillow, no model is asked.
"""

from __future__ import annotations

import filecmp
import json
import shutil
from pathlib import Path
from typing import Dict, List, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

from studio import own_picture, redo, thumbnail
from studio.media import MediaError
from studio.models import Scene, VideoPlan

LAYOUTS = ("top", "number", "base")
GOLD, WHITE, BLACK = (255, 205, 70), (255, 255, 255), (0, 0, 0)
FOLDER = "covers"
Box = Tuple[int, int, int, int]


def pictures(plan: VideoPlan, folder: Path) -> Dict[int, Path]:
    """Each scene's picture that is really there: your own, else the last one drawn."""
    try:
        used = redo.files_in_use(folder)
    except (OSError, ValueError):
        used = {}
    found = {}
    for scene in plan.scenes:
        drawn = used.get(scene.id, {}).get("image") or ""
        if scene.own_picture:
            name = Path(scene.own_picture).name
        else:
            name = "" if drawn.startswith(own_picture.PREFIX) else Path(drawn).name
        if name and (folder / "assets" / name).is_file():
            found[scene.id] = folder / "assets" / name
    return found


def _small(path: Path) -> Image.Image:
    with Image.open(path) as img:
        return img.convert("RGB").resize((32, 32))


def _stands_out(path: Path, beside: List[Path]) -> float:
    """Colour and contrast, plus how little it looks like the pictures ``beside`` it."""
    picture = _small(path)
    look = ImageStat.Stat(picture.convert("HSV"))
    unlike = [
        sum(ImageStat.Stat(ImageChops.difference(picture, _small(other))).mean) / 3
        for other in beside
    ]
    return (look.mean[1] + look.stddev[2]) / 2 + 2 * min(unlike)


def choose_scenes(plan: VideoPlan, found: Dict[int, Path]) -> List[Scene]:
    """The scene behind each layout. One is used twice only when there are too few."""
    scenes = [s for s in plan.scenes if s.id in found]
    if not scenes:
        raise MediaError("no pictures yet; draw them first")
    first, rest = scenes[0], scenes[1:] or scenes
    typed = [s for s in rest if s.big_text.strip()]
    number = typed[-1] if typed else rest[(len(rest) * 3) // 4]
    left = [s for s in rest if s is not number] or rest
    beside = [found[first.id], found[number.id]]
    return [first, number, max(left, key=lambda s: _stands_out(found[s.id], beside))]


def safe_box(size: Tuple[int, int]) -> Box:
    """Where words may go: inside the 3:4 middle of an upright cover, with a margin."""
    width, height = size
    shown = min(height, width * 4 // 3) if height > width else height
    margin = round(width * 0.06)
    top = (height - shown) // 2 + margin
    return margin, top, width - margin, height - top


def _halves(box: Box) -> Tuple[Box, Box]:
    left, top, right, bottom = box
    tall = round((bottom - top) * 0.36)
    return (left, top, right, top + tall), (left, bottom - tall, right, bottom)


def _calmer(canvas: Image.Image, boxes: Tuple[Box, Box]) -> Box:
    edges = canvas.convert("L").filter(ImageFilter.FIND_EDGES)
    return min(boxes, key=lambda b: ImageStat.Stat(edges.crop(b)).mean[0])


def _shade(canvas: Image.Image, box: Box) -> Image.Image:
    """Darken the picture behind ``box``, fading out above it, down to the foot."""
    width, height = canvas.size
    start = max(box[1] - (box[3] - box[1]) // 2, 0)
    ramp = Image.linear_gradient("L").resize((width, max(box[1] - start, 1)))
    mask = Image.new("L", canvas.size, 0)
    mask.paste(ramp, (0, start))
    mask.paste(255, (0, box[1], width, height))
    dark = Image.blend(canvas, Image.new("RGB", canvas.size, BLACK), 0.62)
    return Image.composite(dark, canvas, mask)


def _write(
    canvas: Image.Image,
    words: str,
    box: Box,
    colours: Tuple,
    centre: bool = True,
    low: bool = False,
) -> None:
    """``words`` as large as they fit in ``box``. ``colours``: the first line's, the others'."""
    left, top, right, bottom = box
    # The outline sticks out past the letters, so leave it some room.
    room = round((right - left) * 0.03)
    lines, font = thumbnail.fit_title(words, (right - left - 2 * room, bottom - top - 2 * room))
    size = int(getattr(font, "size", 40))
    step, stroke = round(size * 1.08), max(size // 16, 2)
    spare = bottom - top - step * len(lines)
    y = top + (spare - room if low else spare // 2)
    draw = ImageDraw.Draw(canvas)
    for i, line in enumerate(lines):
        x = (left + right) / 2 if centre else left + room
        draw.text(
            (x, y),
            line,
            font=font,
            fill=colours[min(i, len(colours) - 1)],
            anchor="ma" if centre else "la",
            stroke_width=stroke,
            stroke_fill=BLACK,
        )
        y += step


def _without(words: str, big: str) -> str:
    """``words`` less the number already shown big, if that leaves something to read."""
    rest = " ".join(w for w in words.split() if w.strip(",.:!?") != big)
    return rest if len(rest.split()) >= 2 else words


def draw(picture: Path, layout: str, words: str, big: str, size: Tuple[int, int]) -> Image.Image:
    with Image.open(picture) as src:
        canvas = thumbnail._cover(src.convert("RGB"), size)
    canvas = thumbnail.apply_filters(canvas, ["increase-vibrance", "sharpen-details"])
    upper, lower = _halves(safe_box(size))
    if layout == "top":
        _write(canvas, words, _calmer(canvas, (upper, lower)), (GOLD,))
    elif layout == "number" and big:
        _write(canvas, big, upper, (GOLD,))
        canvas = _shade(canvas, lower)
        _write(canvas, _without(words, big), lower, (WHITE,))
    elif layout == "number":
        _write(canvas, words, _calmer(canvas, (upper, lower)), (GOLD, WHITE))
    else:
        canvas = _shade(canvas, lower)
        _write(canvas, words, lower, (WHITE, GOLD), centre=False, low=True)
    return canvas


def short_words(title: str) -> str:
    """The title's headline, cut at a comma too when it would still be long."""
    words = thumbnail.short_text(title)
    head = words.split(",")[0].strip()
    long = len(words.split()) > thumbnail.MAX_SUGGESTED_WORDS
    return head if long and 2 <= len(head.split()) <= thumbnail.MAX_SUGGESTED_WORDS else words


def make(folder: Path, text: str = "") -> List[Path]:
    """Write ``covers/cover_1.jpg`` to ``cover_3.jpg`` for the video in ``folder``."""
    try:
        plan = VideoPlan.model_validate_json((folder / "plan.json").read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise MediaError(f"{folder} is not a video folder (no readable plan.json)") from exc
    found = pictures(plan, folder)
    scenes = choose_scenes(plan, found)
    size = thumbnail.SIZES.get(plan.aspect_ratio, thumbnail.SIZES["16:9"])
    given = text or str(getattr(plan, "thumbnail_text", "") or "")
    words = given.strip() or short_words(plan.title)
    (folder / FOLDER).mkdir(exist_ok=True)
    made, notes = [], []
    for i, (layout, scene) in enumerate(zip(LAYOUTS, scenes), 1):
        out = folder / FOLDER / f"cover_{i}.jpg"
        big = scene.big_text.strip()
        draw(found[scene.id], layout, words, big, size).save(out, "JPEG", quality=90)
        made.append(out)
        notes.append({"cover": i, "scene": scene.id, "layout": layout, "text": words})
    (folder / FOLDER / "covers.json").write_text(
        json.dumps(notes, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return made


def use(folder: Path, number: int) -> Path:
    """Make cover ``number`` the video's ``thumbnail.jpg``. Rendering again keeps it."""
    source = folder / FOLDER / f"cover_{number}.jpg"
    if not source.is_file():
        raise MediaError(f"there is no cover {number}; make them with --covers first")
    notes = json.loads((folder / FOLDER / "covers.json").read_text(encoding="utf-8"))
    out = folder / "thumbnail.jpg"
    shutil.copyfile(source, out)
    out.with_suffix(".json").write_text(
        json.dumps(notes[number - 1], indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return out


def picked(folder: Path) -> int:
    """Which cover was chosen, or 0 when the thumbnail is the automatic one."""
    try:
        note = json.loads((folder / "thumbnail.json").read_text(encoding="utf-8"))
        return int(note.get("cover", 0)) if (folder / "thumbnail.jpg").is_file() else 0
    except (OSError, ValueError, AttributeError, TypeError):
        return 0


def showing(folder: Path) -> int:
    """The chosen cover's number, or 0 once new covers have been drawn over it."""
    number = picked(folder)
    source = folder / FOLDER / f"cover_{number}.jpg"
    same = source.is_file() and filecmp.cmp(source, folder / "thumbnail.jpg", shallow=False)
    return number if same else 0
