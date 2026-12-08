"""Kling AI: text-to-image and image-to-video through Kling's official API.

Auth, either:

* ``KLING_API_KEY``: the API key from the Kling developer console (current method), or
* ``KLING_ACCESS_KEY`` + ``KLING_SECRET_KEY``: the older key pair, turned into a
  short-lived HS256 JWT here.

Endpoints follow Kling's current API (``/image-generation/<model>``,
``/image-to-video/<model>``, ``GET /tasks?task_ids=``). Models are chosen with
``KLING_IMAGE_MODEL`` and ``KLING_VIDEO_MODEL`` (default ``kling-3.0`` for both).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List

from pipeline import http_client

DEFAULT_BASE = "https://api-singapore.klingai.com"
DEFAULT_IMAGE_MODEL = "kling-3.0"
DEFAULT_VIDEO_MODEL = "kling-3.0"
# Models whose clips can only be 5 or 10 seconds long; newer ones take 3-15.
FIXED_DURATION_MODELS = ("kling-2.6", "kling-2.5-turbo")
IMAGE_ASPECTS = {"9:16", "16:9", "1:1"}


def configured() -> bool:
    return bool(
        os.getenv("KLING_API_KEY")
        or (os.getenv("KLING_ACCESS_KEY") and os.getenv("KLING_SECRET_KEY"))
    )


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_jwt(access_key: str, secret_key: str, now: float | None = None) -> str:
    now = int(now if now is not None else time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {"iss": access_key, "exp": now + 1800, "nbf": now - 5}
    signing_input = (
        _b64url(json.dumps(header, separators=(",", ":")).encode())
        + "."
        + _b64url(json.dumps(payload, separators=(",", ":")).encode())
    )
    sig = hmac.new(secret_key.encode(), signing_input.encode(), hashlib.sha256).digest()
    return signing_input + "." + _b64url(sig)


def _headers() -> Dict[str, str]:
    token = os.getenv("KLING_API_KEY", "")
    if not token:
        ak, sk = os.getenv("KLING_ACCESS_KEY", ""), os.getenv("KLING_SECRET_KEY", "")
        if not (ak and sk):
            raise RuntimeError("Set KLING_API_KEY (or KLING_ACCESS_KEY and KLING_SECRET_KEY)")
        token = make_jwt(ak, sk)
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _base() -> str:
    return os.getenv("KLING_API_BASE", DEFAULT_BASE).rstrip("/")


def _check(body: Dict[str, Any]) -> Dict[str, Any]:
    code = body.get("code", 0)
    if code not in (0, None):
        raise RuntimeError(f"Kling error {code}: {body.get('message')}")
    return body


def submit(path: str, payload: Dict[str, Any]) -> str:
    resp = http_client.post(f"{_base()}/{path}", headers=_headers(), json=payload, timeout=60)
    resp.raise_for_status()
    data = _check(resp.json()).get("data") or {}
    task_id = data.get("id") or data.get("task_id")
    if not task_id:
        raise RuntimeError(f"Kling returned no task id: {str(data)[:300]}")
    return str(task_id)


def wait(task_id: str, timeout: float = 1200, poll: float = 6.0) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        resp = http_client.get(
            f"{_base()}/tasks", headers=_headers(), params={"task_ids": task_id}, timeout=30
        )
        resp.raise_for_status()
        data = _check(resp.json()).get("data")
        task: Dict[str, Any] = (data[0] if isinstance(data, list) and data else data) or {}
        status = task.get("status") or task.get("task_status")
        if status in ("succeeded", "succeed"):
            return task
        if status == "failed":
            raise RuntimeError(f"Kling task {task_id} failed: {task.get('message')}")
        if time.monotonic() > deadline:
            raise TimeoutError(f"Kling task {task_id} did not finish in {timeout:.0f}s")
        time.sleep(poll)


def output_url(task: Dict[str, Any], kind: str) -> str:
    outputs: List[Dict[str, Any]] = task.get("outputs") or []
    for item in outputs:
        if item.get("type") == kind and item.get("url"):
            return str(item["url"])
    # Older response shape: task_result.videos[] / task_result.images[]
    legacy = (task.get("task_result") or {}).get(f"{kind}s") or []
    if legacy and legacy[0].get("url"):
        return str(legacy[0]["url"])
    raise RuntimeError(f"Kling task has no {kind} output")


def _download(url: str, out: Path) -> None:
    resp = http_client.get(url, timeout=300)
    resp.raise_for_status()
    if len(resp.content) < 1000:
        raise RuntimeError("Kling download was too small to be media")
    out.write_bytes(resp.content)


def generate_image(prompt: str, aspect: str, out: Path) -> None:
    model = os.getenv("KLING_IMAGE_MODEL", DEFAULT_IMAGE_MODEL)
    task_id = submit(
        f"image-generation/{model}",
        {
            "contents": [{"type": "prompt", "text": prompt[:2500]}],
            "settings": {
                "aspect_ratio": aspect if aspect in IMAGE_ASPECTS else "16:9",
                "n": 1,
                "resolution": os.getenv("KLING_IMAGE_RESOLUTION", "2k"),
            },
        },
    )
    _download(output_url(wait(task_id, timeout=600), "image"), out)


def clip_seconds(scene_seconds: float, model: str) -> int:
    if model in FIXED_DURATION_MODELS:
        return 5 if scene_seconds <= 6.5 else 10
    return int(min(max(round(scene_seconds + 0.49), 3), 15))


def image_to_video(image: Path, prompt: str, scene_seconds: float, out: Path) -> None:
    model = os.getenv("KLING_VIDEO_MODEL", DEFAULT_VIDEO_MODEL)
    task_id = submit(
        f"image-to-video/{model}",
        {
            "contents": [
                {"type": "prompt", "text": prompt[:2500]},
                {"type": "first_frame", "url": base64.b64encode(image.read_bytes()).decode()},
            ],
            "settings": {
                "duration": clip_seconds(scene_seconds, model),
                "audio": "off",  # the voiceover comes from ElevenLabs; SFX are added by hand
                "resolution": os.getenv("KLING_VIDEO_RESOLUTION", "1080p"),
            },
        },
    )
    _download(output_url(wait(task_id), "video"), out)
