"""Moving layers: a still picture turned into a shot with depth, on your own computer.

The person or thing in front is cut out, the hole behind it is filled in, and the
two move at different speeds, so the picture looks like a camera gliding through a
scene. Free: no key, nothing sent anywhere.

The cut-out comes from IS-Net (Apache 2.0, about 180 MB, downloaded on first use).
A picture with nothing clearly in front, such as a wide landscape, can't be split;
:class:`NoSubject` says so and the scene gets the usual slow zoom instead.
"""

from __future__ import annotations

import hashlib
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any, List, NamedTuple, Optional, Tuple

from PIL import Image, ImageFilter, ImageOps

from studio import local_models, story
from studio import underline as _underline
from studio.media import run_ffmpeg, short_hash

FPS = 30
VERSION = 1  # part of the cache key; raise it when the look changes
INSTALL_HELP = "moving layers need one install: pip install -r requirements-layers.txt"
# How much of the frame the cut-out may fill. Less is a speck, more is the whole scene.
SMALLEST, LARGEST = 0.03, 0.80
MASK_SIZE = 1024
_cutting = threading.Lock()  # one cut-out at a time: each needs about 1.5 GB


class LayersError(RuntimeError):
    """The layers could not be made."""


class NoSubject(LayersError):
    """Nothing stands out clearly enough to be cut out."""


class Move(NamedTuple):
    """Zoom from and to, for the back and the front, and which way the layers slide.

    ``slide`` is a share of the frame's width; the front goes the other way, further.
    """

    back: Tuple[float, float]
    front: Tuple[float, float]
    slide: float


# Measured from the painted reels: the back barely moves, the front clearly does.
MOVES: List[Move] = [
    Move((1.06, 1.12), (1.06, 1.17), 0.016),
    Move((1.13, 1.06), (1.15, 1.06), -0.018),
    Move((1.08, 1.12), (1.06, 1.14), -0.020),
    Move((1.06, 1.14), (1.04, 1.20), 0.0),
]


def installed() -> bool:
    from importlib.util import find_spec

    return find_spec("onnxruntime") is not None and find_spec("numpy") is not None


def ready() -> None:
    if not installed():
        raise LayersError(INSTALL_HELP)


@lru_cache(maxsize=1)
def _model() -> Any:
    import onnxruntime  # type: ignore[import-not-found,unused-ignore]

    path = local_models.fetch(local_models.CUTOUT_MODEL)
    return onnxruntime.InferenceSession(str(path), providers=["CPUExecutionProvider"])


def cutout(image: Image.Image) -> Image.Image:
    """A greyscale mask of what is in front: white is front, black is behind."""
    import numpy as np

    small = image.convert("RGB").resize((MASK_SIZE, MASK_SIZE), Image.Resampling.BILINEAR)
    # Dark paintings hide their outlines; lifting the shadows finds them.
    lifted = (np.asarray(small, np.float32) / 255) ** 0.6 - 0.5
    with _cutting:
        model = _model()
        name = model.get_inputs()[0].name
        found = model.run(None, {name: lifted.transpose(2, 0, 1)[None]})[0][0, 0]
    low, high = float(found.min()), float(found.max())
    if high - low < 0.2:
        raise NoSubject("nothing stands out in this picture")
    # Half-sure areas (a goalpost, a net) belong to the back; left in, they smear.
    sure = ((found - low) / (high - low) - 0.35) / 0.35
    scaled = (sure * 255).clip(0, 255).astype("uint8")
    return Image.fromarray(scaled).resize(image.size, Image.Resampling.BICUBIC)


def _share(mask: Image.Image) -> float:
    counts = mask.histogram()
    return sum(counts[128:]) / max(sum(counts), 1)


def fill_behind(image: Image.Image, mask: Image.Image) -> Image.Image:
    """The picture without its front: colours from around the hole, spread softly into it.

    Only a rim of it is ever seen, as the front slides, so a soft fill is enough.
    """
    import numpy as np

    size = image.size
    grow = max(min(size) // 60, 3) // 2 * 2 + 1
    hole = mask.point(lambda v: 255 if v > 25 else 0)
    # A wide MaxFilter is slow at full size; the hole is soft anyway.
    tiny = (max(size[0] // 4, 1), max(size[1] // 4, 1))
    small_hole = hole.resize(tiny, Image.Resampling.BOX).point(lambda v: 255 if v > 0 else 0)
    small_hole = small_hole.filter(ImageFilter.MaxFilter(max(grow // 4 // 2 * 2 + 1, 3)))
    known = 1 - np.asarray(small_hole, np.float32) / 255
    colours = np.asarray(image.resize(tiny, Image.Resampling.BOX), np.float32) * known[..., None]

    total = np.zeros_like(colours)
    weight = np.zeros_like(known)
    radius, share = 3.0, 1.0
    while radius < max(tiny):  # near colours count far more than distant ones
        total += share * _blur(colours, radius)
        weight += share * _blur(known, radius)
        radius, share = radius * 2, share * 0.02
    average = colours.sum((0, 1)) / max(float(known.sum()), 1.0)
    total += 1e-9 * average
    weight += 1e-9
    filled = Image.fromarray((total / weight[..., None]).clip(0, 255).astype("uint8"))
    soft = small_hole.resize(size, Image.Resampling.BICUBIC)
    soft = soft.filter(ImageFilter.GaussianBlur(grow / 3))
    return Image.composite(filled.resize(size, Image.Resampling.BICUBIC), image, soft)


def _blur(values: Any, radius: float) -> Any:
    """Gaussian blur of a float array (Pillow blurs one float channel at a time)."""
    import numpy as np

    if values.ndim == 3:
        return np.dstack([_blur(values[..., i], radius) for i in range(values.shape[2])])
    # Three box blurs make a Gaussian; running sums keep a wide one as quick as a narrow one.
    r = max(int(round(radius)), 1)
    for axis in (0, 1):
        for _ in range(3):
            pad = [(0, 0), (0, 0)]
            pad[axis] = (r + 1, r)
            sums = np.cumsum(np.pad(values, pad), axis=axis, dtype=np.float64)
            n = values.shape[axis]
            ahead = np.take(sums, range(2 * r + 1, 2 * r + 1 + n), axis=axis)
            behind = np.take(sums, range(0, n), axis=axis)
            values = (ahead - behind) / (2 * r + 1)
    return values


def _mark(image: Path) -> str:
    """The picture's own fingerprint: a second take of a picture keeps the first one's name."""
    return hashlib.sha256(image.read_bytes()).hexdigest()


def split(image: Path, size: Tuple[int, int], out_dir: Path) -> Tuple[Path, Path]:
    """The picture's back and front, each filling the video's frame."""
    key = short_hash(VERSION, _mark(image), *size)
    back = out_dir / f"layer_{key}_back.png"
    front = out_dir / f"layer_{key}_front.png"
    if back.exists() and front.exists():
        return back, front
    with Image.open(image) as opened:
        picture = ImageOps.fit(opened.convert("RGB"), size, Image.Resampling.LANCZOS)
    mask = cutout(picture)
    share = _share(mask)
    if share < SMALLEST:
        raise NoSubject("nothing stands out in front of this picture")
    if share > LARGEST:
        raise NoSubject("the front fills the whole picture, so there is nothing behind it to move")
    # Pulled in a touch, so no rim of the old background comes along.
    edge = mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.2))
    cut = picture.copy()
    cut.putalpha(edge)
    for path, layer in ((back, fill_behind(picture, mask)), (front, cut)):
        part = path.with_suffix(".part")
        layer.save(part, "PNG", compress_level=1)
        part.replace(path)
    return back, front


def _anchor(front: Path) -> Tuple[float, float]:
    """Where the front stands, as shares of the frame: it grows from there, not from thin air."""
    with Image.open(front) as cut:
        box = cut.getchannel("A").point(lambda v: 255 if v > 127 else 0).getbbox()
        width, height = cut.size
    if not box:
        return 0.5, 1.0
    # Kept off the very sides, which would leave no room to slide.
    across = min(max((box[0] + box[2]) / 2 / width, 0.25), 0.75)
    return across, box[3] / height


def _zoompan(
    zoom: Tuple[float, float], at: Tuple[float, float], slide: float, frames: int, size: str
) -> str:
    t = f"(1-cos(PI*on/{max(frames - 1, 1)}))/2"  # eases in and out
    z = f"{zoom[0]}+({zoom[1] - zoom[0]:.4f})*{t}"
    x = f"(iw-iw/zoom)*{at[0]:.4f}+iw*({slide:.4f})*({t}-0.5)/zoom"
    y = f"(ih-ih/zoom)*{at[1]:.4f}"
    return f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s={size}:fps={FPS}"


def _between(line: Optional[Tuple[str, Tuple[int, int], float]] = None) -> str:
    """The big type (and optional underline) laid over the back, before the front goes on."""
    graph = f"[2:v]{story.POP_IN}[t];[b][t]overlay={story.DROP}:format=yuv444[b2];"
    if line is not None:
        text, size, length = line
        graph += (
            f"[3:v]{_underline.reveal(length)}[u];"
            f"[b2][u]overlay={_underline.where(text, size, length)}:format=yuv444[b3];"
        )
    return graph


def film(
    back: Path,
    front: Path,
    length: float,
    index: int,
    size: Tuple[int, int],
    out: Path,
    behind: Optional[Path] = None,
    under: Optional[Path] = None,
    big_text: str = "",
) -> Path:
    """Move the two layers for ``length`` seconds, with ``behind`` (big type) between them."""
    move = MOVES[index % len(MOVES)]
    frames = max(int(round(length * FPS)), 1)
    dims = f"{size[0]}x{size[1]}"
    big = f"scale={size[0] * 2}:{size[1] * 2}"  # zoompan steps by whole pixels; hide that
    line = (big_text, size, length) if (behind and under and big_text) else None
    base = "[b3]" if line else ("[b2]" if behind else "[b]")
    graph = (
        f"[0:v]{big},format=yuv444p,"
        f"{_zoompan(move.back, (0.5, 0.45), move.slide, frames, dims)}[b];"
        f"[1:v]{big},format=yuva444p,"
        f"{_zoompan(move.front, _anchor(front), -move.slide, frames, dims)}[f];"
        + (_between(line) if behind else "")
        + base
        + "[f]overlay=format=yuv444,setsar=1,format=yuv420p[v]"
    )
    still = ["-loop", "1", "-framerate", str(FPS), "-i"]
    part = out.with_name(f".{out.name}")
    extra = [*still, str(behind)] if behind else []
    if line:
        extra += [*still, str(under)]
    try:
        run_ffmpeg(
            [*still, str(back), *still, str(front), *extra, "-filter_complex", graph, "-map", "[v]"]
            + ["-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast", "-crf", "14"]
            + ["-an", str(part)]
        )
        part.replace(out)
    finally:
        part.unlink(missing_ok=True)
    return out


def animate(
    image: Path,
    duration: float,
    scene_id: int,
    size: Tuple[int, int],
    out_dir: Path,
    big_text: str = "",
    underline: str = "",
) -> Path:
    """A clip of ``image`` with depth, reused when nothing about it changed."""
    seconds = round(duration, 2)
    words = [big_text] if big_text else []
    line = underline if (big_text and underline) else ""
    if line:
        words.append(f"underline:{line}")
    key = short_hash("layers", VERSION, _mark(image), seconds, *size, *words)
    out = out_dir / f"motion_{scene_id:02d}_{key}.mp4"
    if not (out.exists() and out.stat().st_size > 1000):
        ready()
        back, front = split(image, size, out_dir)
        behind = story.big_type(big_text, size, out_dir) if big_text else None
        under = _underline.picture(big_text, size, line, out_dir) if line else None
        film(back, front, seconds, scene_id - 1, size, out, behind, under, big_text)
    return out
