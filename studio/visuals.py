"""Visuals: one AI image per scene, optionally animated into a video clip.

Image providers (``--images`` or ``STUDIO_IMAGES``; ``auto`` picks the first
one with a key, in this order):

* ``runware``      Runware (FLUX and others). ``RUNWARE_API_KEY``. Used by the news pipeline.
* ``fal``          fal.ai FLUX. ``FAL_KEY``.
* ``openai``       ``gpt-image-1``. ``OPENAI_API_KEY``.
* ``gemini``       Gemini image ("Nano Banana"). ``GEMINI_API_KEY``. Used by video-studio.
* ``pollinations`` Free FLUX endpoint, no key. Slow and rate limited, but works out of the box.
* ``placeholder``  Local gradient frames, for offline tests.

Animation (``--animate``):

* ``kenburns``  Slow zoom and pan on the still, done locally by ffmpeg. Free. Default.
* ``layers``    What is in front is cut out and moves apart from the background, done
                locally. Free. Needs ``requirements-layers.txt``. See ``studio/layers.py``.
* ``fal``       Image-to-video on fal.ai, default model Wan 2.2 (open weights).
                ``FAL_KEY``. Each scene becomes a real moving shot.
"""

from __future__ import annotations

import base64
import os
import random
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Tuple

from pipeline import http_client
from studio import layers
from studio.media import short_hash
from studio.models import RESOLUTIONS

FAL_QUEUE = "https://queue.fal.run"
DEFAULT_FAL_IMAGE_MODEL = "fal-ai/flux/dev"
DEFAULT_FAL_VIDEO_MODEL = "fal-ai/wan/v2.2-a14b/image-to-video"
NEGATIVE = (
    "text, letters, words, watermark, caption, logo, signature, blurry, deformed, extra fingers"
)


def _round64(value: int) -> int:
    return max(64, int(round(value / 64.0)) * 64)


def _gen_size(aspect: str) -> Tuple[int, int]:
    return {"9:16": (768, 1344), "16:9": (1344, 768), "1:1": (1024, 1024)}[aspect]


def _download(url: str, out: Path) -> None:
    resp = http_client.get(url, timeout=180)
    resp.raise_for_status()
    if len(resp.content) < 1000:
        raise RuntimeError(f"download from {url[:60]} was too small to be media")
    out.write_bytes(resp.content)


# ── fal.ai queue (used for both images and image-to-video) ───────────────────


def fal_run(
    model: str, payload: Dict[str, Any], timeout: float = 900, poll: float = 4.0
) -> Dict[str, Any]:
    key = os.getenv("FAL_KEY", "")
    if not key:
        raise RuntimeError("FAL_KEY is not set")
    headers = {"Authorization": f"Key {key}", "Content-Type": "application/json"}
    resp = http_client.post(f"{FAL_QUEUE}/{model}", headers=headers, json=payload, timeout=60)
    resp.raise_for_status()
    job = resp.json()
    status_url = job.get("status_url") or f"{FAL_QUEUE}/{model}/requests/{job['request_id']}/status"
    result_url = job.get("response_url") or f"{FAL_QUEUE}/{model}/requests/{job['request_id']}"
    deadline = time.monotonic() + timeout
    while True:
        status = http_client.get(status_url, headers=headers, timeout=30)
        status.raise_for_status()
        state = status.json().get("status")
        if state == "COMPLETED":
            break
        if state not in ("IN_QUEUE", "IN_PROGRESS"):
            raise RuntimeError(f"fal job ended with status {state}: {status.text[:300]}")
        if time.monotonic() > deadline:
            raise TimeoutError(f"fal job {model} did not finish in {timeout:.0f}s")
        time.sleep(poll)
    result = http_client.get(result_url, headers=headers, timeout=60)
    result.raise_for_status()
    return result.json()


def _data_uri(path: Path) -> str:
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"


# ── Image providers. Each writes ``out`` (PNG/JPEG bytes). ───────────────────


def _runware(prompt: str, aspect: str, out: Path) -> None:
    key = os.getenv("RUNWARE_API_KEY", "")
    if not key:
        raise RuntimeError("RUNWARE_API_KEY is not set")
    from pipeline.schemas import RunwareResponse

    w, h = _gen_size(aspect)
    resp = http_client.post(
        "https://api.runware.ai/v1",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=[
            {
                "taskType": "imageInference",
                "taskUUID": str(uuid.uuid4()),
                "positivePrompt": prompt,
                "negativePrompt": NEGATIVE,
                "model": os.getenv("STUDIO_RUNWARE_MODEL", "runware:101@1"),
                "width": _round64(w),
                "height": _round64(h),
                "numberResults": 1,
                "outputType": "URL",
                "outputFormat": "PNG",
            }
        ],
        timeout=120,
    )
    resp.raise_for_status()
    _download(RunwareResponse.model_validate(resp.json()).first_image_url(), out)


def _fal_image(prompt: str, aspect: str, out: Path) -> None:
    size = {"9:16": "portrait_16_9", "16:9": "landscape_16_9", "1:1": "square_hd"}[aspect]
    data = fal_run(
        os.getenv("STUDIO_FAL_IMAGE_MODEL", DEFAULT_FAL_IMAGE_MODEL),
        {"prompt": prompt, "image_size": size, "num_images": 1, "enable_safety_checker": True},
        timeout=300,
    )
    _download(data["images"][0]["url"], out)


def _openai_image(prompt: str, aspect: str, out: Path) -> None:
    key = os.getenv("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set")
    size = {"9:16": "1024x1536", "16:9": "1536x1024", "1:1": "1024x1024"}[aspect]
    resp = http_client.post(
        "https://api.openai.com/v1/images/generations",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={
            "model": os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-1"),
            "prompt": prompt,
            "size": size,
            "n": 1,
        },
        timeout=300,
    )
    resp.raise_for_status()
    item = resp.json()["data"][0]
    if item.get("b64_json"):
        out.write_bytes(base64.b64decode(item["b64_json"]))
    else:
        _download(item["url"], out)


def _gemini_image(prompt: str, aspect: str, out: Path) -> None:
    key = os.getenv("GEMINI_API_KEY", "")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    model = os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image")
    resp = http_client.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseModalities": ["IMAGE"],
                "imageConfig": {"aspectRatio": aspect},
            },
        },
        timeout=180,
    )
    resp.raise_for_status()
    for part in resp.json()["candidates"][0]["content"]["parts"]:
        inline = part.get("inlineData") or part.get("inline_data")
        if inline and inline.get("data"):
            out.write_bytes(base64.b64decode(inline["data"]))
            return
    raise RuntimeError("Gemini returned no image")


def _pollinations(prompt: str, aspect: str, out: Path) -> None:
    w, h = _gen_size(aspect)
    seed = random.randint(1, 10_000_000)
    url = (
        "https://image.pollinations.ai/prompt/"
        + urllib.parse.quote(prompt[:1500])
        + f"?width={w}&height={h}&nologo=true&model=flux&seed={seed}"
    )
    _download(url, out)
    if out.read_bytes()[:15].lower().startswith((b"<!doctype", b"<html")):
        raise RuntimeError("Pollinations returned HTML instead of an image")


def _placeholder(prompt: str, aspect: str, out: Path) -> None:
    from PIL import Image, ImageDraw

    w, h = _gen_size(aspect)
    rng = random.Random(prompt)
    top = tuple(rng.randint(10, 120) for _ in range(3))
    bottom = tuple(rng.randint(80, 230) for _ in range(3))
    img = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(h - 1, 1)
        draw.line([(0, y), (w, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    for _ in range(6):
        r = rng.randint(w // 10, w // 3)
        x, y = rng.randint(0, w), rng.randint(0, h)
        draw.ellipse([x - r, y - r, x + r, y + r], outline=(255, 255, 255), width=4)
    img.save(out, "PNG")


def _kling_image(prompt: str, aspect: str, out: Path) -> None:
    from studio import kling

    kling.generate_image(prompt, aspect, out)


IMAGE_PROVIDERS: Dict[str, Callable[[str, str, Path], None]] = {
    "kling": _kling_image,
    "runware": _runware,
    "fal": _fal_image,
    "openai": _openai_image,
    "gemini": _gemini_image,
    "pollinations": _pollinations,
    "placeholder": _placeholder,
}
_KEYS = [
    ("kling", "KLING_API_KEY"),
    ("kling", "KLING_ACCESS_KEY"),
    ("runware", "RUNWARE_API_KEY"),
    ("fal", "FAL_KEY"),
    ("openai", "OPENAI_API_KEY"),
    ("gemini", "GEMINI_API_KEY"),
]


# Env vars that change which model a provider uses; part of the image cache key.
_MODEL_ENV = {
    "kling": "KLING_IMAGE_MODEL",
    "runware": "STUDIO_RUNWARE_MODEL",
    "fal": "STUDIO_FAL_IMAGE_MODEL",
    "openai": "OPENAI_IMAGE_MODEL",
    "gemini": "GEMINI_IMAGE_MODEL",
}


def pick_image_provider(requested: str) -> str:
    if requested and requested != "auto":
        if requested not in IMAGE_PROVIDERS:
            raise ValueError(
                f"unknown image provider '{requested}'; choose {sorted(IMAGE_PROVIDERS)}"
            )
        return requested
    for name, env in _KEYS:
        if os.getenv(env):
            return name
    return "pollinations"


def generate_image(
    prompt: str, scene_id: int, aspect: str, out_dir: Path, provider: str, attempts: int = 3
) -> Path:
    """Generate (or reuse) the still for one scene."""
    model = os.getenv(_MODEL_ENV.get(provider, ""), "") if provider in _MODEL_ENV else ""
    out = out_dir / f"image_{scene_id:02d}_{short_hash(provider, model, prompt, aspect)}.png"
    if out.exists() and out.stat().st_size > 1000:
        return out
    out_dir.mkdir(parents=True, exist_ok=True)
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            IMAGE_PROVIDERS[provider](prompt, aspect, out)
            if out.exists() and out.stat().st_size > 1000:
                return out
            raise RuntimeError("image file is empty")
        except Exception as exc:  # noqa: BLE001 - retried, then re-raised
            last = exc
            out.unlink(missing_ok=True)
            if not getattr(exc, "retry", True):
                break  # bad key, no credit, refused prompt: the same request fails again
            if attempt + 1 < attempts:
                time.sleep(2 ** (attempt + 1))
    raise RuntimeError(f"image generation failed for scene {scene_id}: {last}") from last


ANIMATORS = ("kenburns", "layers", "kling", "fal")


def pick_animator(requested: str) -> str:
    if requested and requested != "auto":
        if requested not in ANIMATORS:
            raise ValueError(f"unknown motion provider '{requested}'; choose {list(ANIMATORS)}")
        return requested
    from studio import kling

    if kling.configured():
        return "kling"
    if os.getenv("FAL_KEY"):
        return "fal"
    return "kenburns"


def animate_image(
    image: Path,
    motion_prompt: str,
    duration: float,
    scene_id: int,
    aspect: str,
    out_dir: Path,
    provider: str = "fal",
    big_text: str = "",
    underline: str = "",
) -> Path:
    """Turn a still into a moving shot: moving layers, or Kling or fal.ai image-to-video."""
    if provider == "layers":
        size = RESOLUTIONS[aspect]
        return layers.animate(image, duration, scene_id, size, out_dir, big_text, underline)
    if provider == "kling":
        from studio import kling

        model = os.getenv("KLING_VIDEO_MODEL", kling.DEFAULT_VIDEO_MODEL)
        seconds = kling.clip_seconds(duration, model)
        key = short_hash("kling", model, image.name, motion_prompt, seconds)
        out = out_dir / f"motion_{scene_id:02d}_{key}.mp4"
        if not (out.exists() and out.stat().st_size > 1000):
            kling.image_to_video(image, motion_prompt, duration, out)
        return out
    return _animate_fal(image, motion_prompt, duration, scene_id, aspect, out_dir)


def _animate_fal(
    image: Path,
    motion_prompt: str,
    duration: float,
    scene_id: int,
    aspect: str,
    out_dir: Path,
) -> Path:
    """fal.ai image-to-video (Wan 2.2 by default)."""
    model = os.getenv("STUDIO_FAL_VIDEO_MODEL", DEFAULT_FAL_VIDEO_MODEL)
    from studio.costs import FAL_FPS, fal_frames

    fps = FAL_FPS
    # Wan accepts 17-161 frames (~1-10s at 16fps). Longer scenes are slowed or held.
    frames = fal_frames(duration)
    out = (
        out_dir
        / f"motion_{scene_id:02d}_{short_hash(model, image.name, motion_prompt, frames)}.mp4"
    )
    if out.exists() and out.stat().st_size > 1000:
        return out
    payload: Dict[str, Any] = {
        "image_url": _data_uri(image),
        "prompt": motion_prompt,
        "aspect_ratio": aspect,
        "resolution": os.getenv("STUDIO_FAL_VIDEO_RESOLUTION", "720p"),
        "num_frames": frames,
        "frames_per_second": fps,
        "negative_prompt": NEGATIVE,
    }
    data = fal_run(model, payload, timeout=1200)
    video = data.get("video") or {}
    if not video.get("url"):
        raise RuntimeError(f"fal returned no video for scene {scene_id}")
    _download(video["url"], out)
    return out
