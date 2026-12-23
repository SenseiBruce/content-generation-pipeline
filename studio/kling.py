"""Kling AI: text-to-image and image-to-video through Kling's official API.

Auth, either:

* ``KLING_API_KEY``: the API key from the Kling developer console (current method), or
* ``KLING_ACCESS_KEY`` + ``KLING_SECRET_KEY``: the older key pair, turned into a
  short-lived HS256 JWT here.

Endpoints follow Kling's current API (``/image-generation/<model>``,
``/image-to-video/<model>``, ``GET /tasks?task_ids=``). Models are chosen with
``KLING_IMAGE_MODEL`` and ``KLING_VIDEO_MODEL`` (default ``kling-3.0`` for both).

When the account's limit of tasks at once is reached, a new task waits for a free
slot, up to ``KLING_BUSY_WAIT`` seconds (default 600). A task already paid for is
picked up again by the next run of the same plan instead of being started twice.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from pipeline import http_client

DEFAULT_BASE = "https://api-singapore.klingai.com"
DEFAULT_IMAGE_MODEL = "kling-3.0"
DEFAULT_VIDEO_MODEL = "kling-3.0"
# Models whose clips can only be 5 or 10 seconds long; newer ones take 3-15.
FIXED_DURATION_MODELS = ("kling-2.6", "kling-2.5-turbo")
IMAGE_ASPECTS = {"9:16", "16:9", "1:1"}
# "Too many at once" and "down for maintenance": the task was not started, so ask again.
BUSY_CODES = (1302, 1303, 5001)
# Bad key, no credit, no access, bad request, blocked by policy: the same request fails again.
FINAL_CODES = (1000, 1001, 1002, 1003, 1004, 1100, 1101, 1102, 1103, 1200, 1201, 1300, 1301)
MAX_HICCUPS = 10  # failed status checks in a row before giving up on a task

log = logging.getLogger(__name__)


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


class KlingError(RuntimeError):
    """Kling refused a request or a task. ``retry`` is False when asking again can't help."""

    def __init__(self, message: str, code: Optional[int] = None, retry: bool = True):
        super().__init__(message)
        self.code = code
        self.retry = retry


class TaskFailed(KlingError):
    """Kling ran the task and it failed."""


class TaskGone(KlingError):
    """Kling doesn't know this task id (too old, or another account's)."""


def _read(resp: Any) -> Dict[str, Any]:
    """The reply's JSON, or a KlingError carrying Kling's own code and message."""
    status = getattr(resp, "status_code", 200)
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    code = body.get("code")
    if code not in (0, None):
        cls = TaskGone if code == 1203 else KlingError
        raise cls(f"Kling error {code}: {body.get('message')}", code, code not in FINAL_CODES)
    if isinstance(status, int) and status >= 400:
        raise KlingError(f"Kling answered HTTP {status}", retry=status >= 500 or status == 429)
    return body


def _number(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def submit(path: str, payload: Dict[str, Any]) -> str:
    """Start a task and return its id, waiting for a free slot when Kling is busy.

    Only replies that say "not started" are tried again. After a timeout the task
    may be running, and sending it twice would be paid for twice.
    """
    deadline = time.monotonic() + _number("KLING_BUSY_WAIT", 600)
    delay = 10.0
    while True:
        resp = http_client.post(f"{_base()}/{path}", headers=_headers(), json=payload, timeout=60)
        try:
            data = _read(resp).get("data") or {}
            break
        except KlingError as exc:
            if exc.code not in BUSY_CODES or time.monotonic() + delay > deadline:
                raise
            log.info("Kling is busy (%s); trying again in %.0fs", exc, delay)
            time.sleep(delay)
            delay = min(delay * 1.5, 60.0)
    task_id = data.get("id") or data.get("task_id")
    if not task_id:
        raise KlingError(f"Kling returned no task id: {str(data)[:300]}")
    return str(task_id)


def wait(task_id: str, timeout: float = 1200, poll: float = 6.0) -> Dict[str, Any]:
    """Poll until the task is done. Network hiccups while polling don't lose the task."""
    deadline = time.monotonic() + timeout
    hiccups = 0
    while True:
        task: Dict[str, Any] = {}
        try:
            resp = http_client.get(
                f"{_base()}/tasks", headers=_headers(), params={"task_ids": task_id}, timeout=30
            )
            data = _read(resp).get("data")
            task = (data[0] if isinstance(data, list) and data else data) or {}
            if not task:
                raise TaskGone(f"Kling has no task {task_id}")
            hiccups = 0
        except (KlingError, http_client.RequestException) as exc:
            hiccups += 1
            if not getattr(exc, "retry", True) or hiccups > MAX_HICCUPS:
                raise
            log.info("Kling status check failed (%s); asking again", exc)
        status = task.get("status") or task.get("task_status")
        if status in ("succeeded", "succeed"):
            return task
        if status == "failed":
            raise TaskFailed(f"Kling task {task_id} failed: {task.get('message')}")
        if time.monotonic() > deadline:
            raise KlingError(f"Kling task {task_id} did not finish in {timeout:.0f}s", retry=False)
        time.sleep(poll)


def _generate(path: str, payload: Dict[str, Any], kind: str, out: Path, timeout: float) -> None:
    """Run one task and save its result, picking up a task an earlier run already paid for.

    The task id is kept in ``<out>.task`` until the file is saved, so a crash, a
    timeout or Ctrl-C never means paying for the same scene again.
    """
    note = out.with_name(out.name + ".task")
    task: Optional[Dict[str, Any]] = None
    if note.exists():
        task_id = note.read_text(encoding="utf-8").strip()
        log.info("Picking up Kling task %s for %s", task_id, out.name)
        try:
            task = wait(task_id, timeout)
        except (TaskGone, TaskFailed) as exc:
            log.info("%s; starting a new one", exc)
            note.unlink(missing_ok=True)
    if task is None:
        task_id = submit(path, payload)
        note.write_text(task_id, encoding="utf-8")
        try:
            task = wait(task_id, timeout)
        except TaskFailed:
            note.unlink(missing_ok=True)
            raise
    _download(output_url(task, kind), out)
    note.unlink(missing_ok=True)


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


def _download(url: str, out: Path, attempts: int = 4) -> None:
    for attempt in range(1, attempts + 1):
        try:
            resp = http_client.get(url, timeout=300)
            resp.raise_for_status()
            if len(resp.content) < 1000:
                raise KlingError("Kling download was too small to be media")
            out.write_bytes(resp.content)
            return
        except (KlingError, http_client.RequestException):
            if attempt == attempts:
                raise
            time.sleep(2.0**attempt)


def generate_image(prompt: str, aspect: str, out: Path) -> None:
    model = os.getenv("KLING_IMAGE_MODEL", DEFAULT_IMAGE_MODEL)
    _generate(
        f"image-generation/{model}",
        {
            "contents": [{"type": "prompt", "text": prompt[:2500]}],
            "settings": {
                "aspect_ratio": aspect if aspect in IMAGE_ASPECTS else "16:9",
                "n": 1,
                "resolution": os.getenv("KLING_IMAGE_RESOLUTION", "2k"),
            },
        },
        "image",
        out,
        timeout=600,
    )


def clip_seconds(scene_seconds: float, model: str) -> int:
    if model in FIXED_DURATION_MODELS:
        return 5 if scene_seconds <= 6.5 else 10
    return int(min(max(round(scene_seconds + 0.49), 3), 15))


def image_to_video(image: Path, prompt: str, scene_seconds: float, out: Path) -> None:
    model = os.getenv("KLING_VIDEO_MODEL", DEFAULT_VIDEO_MODEL)
    _generate(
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
        "video",
        out,
        timeout=1200,
    )
