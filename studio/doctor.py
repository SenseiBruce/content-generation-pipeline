"""``make_video.py --check``: confirm the setup works before spending credits on a video.

For each stage it shows which provider will be used and makes one free call to
confirm the key is accepted. Nothing is generated.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from typing import List

from pipeline import http_client
from studio import kling, visuals, voice


@dataclass
class Check:
    stage: str
    provider: str
    ok: bool
    detail: str


def _elevenlabs() -> Check:
    key = os.getenv("ELEVENLABS_API_KEY", "")
    if not key:
        return Check("voice", "elevenlabs", False, "ELEVENLABS_API_KEY is not set")
    try:
        resp = http_client.get(
            "https://api.elevenlabs.io/v1/voices", headers={"xi-api-key": key}, timeout=30
        )
        if resp.status_code in (401, 403):
            return Check("voice", "elevenlabs", False, "key rejected by ElevenLabs")
        resp.raise_for_status()
        voices = resp.json().get("voices", [])
    except Exception as exc:  # noqa: BLE001
        return Check("voice", "elevenlabs", False, f"could not reach ElevenLabs: {exc}")
    wanted = os.getenv("STUDIO_VOICE") or voice.DEFAULT_VOICES["elevenlabs"]
    names = {v.get("voice_id"): v.get("name") for v in voices}
    sample = ", ".join(f"{n} ({i})" for i, n in list(names.items())[:8])
    if wanted not in names:
        return Check(
            "voice",
            "elevenlabs",
            False,
            f"key works, but voice id {wanted} is not in your account. "
            f"Set STUDIO_VOICE to one of: {sample}",
        )
    return Check("voice", "elevenlabs", True, f"key works; voice '{names[wanted]}' ({wanted})")


def _kling() -> Check:
    if not kling.configured():
        return Check(
            "visuals", "kling", False, "set KLING_API_KEY (or KLING_ACCESS_KEY + KLING_SECRET_KEY)"
        )
    try:
        resp = http_client.get(
            f"{kling._base()}/tasks",
            headers=kling._headers(),
            params={"task_ids": "setup-check"},
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001
        return Check("visuals", "kling", False, f"could not reach Kling: {exc}")
    try:
        code = resp.json().get("code")
    except ValueError:
        code = None
    if resp.status_code in (401, 403) or code in (1000, 1001, 1002, 1003, 1004):
        return Check(
            "visuals", "kling", False, f"key rejected by Kling ({resp.status_code}, code {code})"
        )
    image_model = os.getenv("KLING_IMAGE_MODEL", kling.DEFAULT_IMAGE_MODEL)
    video_model = os.getenv("KLING_VIDEO_MODEL", kling.DEFAULT_VIDEO_MODEL)
    return Check(
        "visuals", "kling", True, f"key accepted; images {image_model}, motion {video_model}"
    )


def _openrouter() -> Check:
    key = os.getenv("OPENROUTER_API_KEY", "")
    if not key:
        return Check(
            "art director", "rules", True, "no OPENROUTER_API_KEY: prompts come from rules"
        )
    try:
        resp = http_client.get(
            "https://openrouter.ai/api/v1/key",
            headers={"Authorization": f"Bearer {key}"},
            timeout=30,
        )
        if resp.status_code in (401, 403):
            return Check("art director", "openrouter", False, "key rejected by OpenRouter")
        resp.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        return Check("art director", "openrouter", False, f"could not reach OpenRouter: {exc}")
    model = os.getenv("STUDIO_DIRECTOR_MODEL") or os.getenv("OPENROUTER_MODEL") or "openai/gpt-4o"
    return Check("art director", "openrouter", True, f"key works; model {model}")


def run_checks(tts: str = "auto", images: str = "auto", animate: str = "auto") -> List[Check]:
    checks: List[Check] = []
    ffmpeg = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
    checks.append(Check("assembly", "ffmpeg", ffmpeg, "found" if ffmpeg else "install FFmpeg"))
    checks.append(_openrouter())

    tts_name = voice.pick_provider(tts)
    if tts_name == "elevenlabs":
        checks.append(_elevenlabs())
    else:
        checks.append(Check("voice", tts_name, True, "no key check for this provider"))

    img = visuals.pick_image_provider(images)
    motion = visuals.pick_animator(animate)
    if "kling" in (img, motion):
        checks.append(_kling())
    checks.append(Check("images", img, True, "selected"))
    checks.append(Check("motion", motion, True, "selected"))
    return checks


def report(checks: List[Check]) -> str:
    lines = [
        f"{'OK ' if c.ok else 'FIX'}  {c.stage:<13} {c.provider:<12} {c.detail}" for c in checks
    ]
    ready = all(c.ok for c in checks)
    lines.append("")
    lines.append(
        "Ready to make videos." if ready else "Fix the lines marked FIX, then run --check again."
    )
    return "\n".join(lines)
