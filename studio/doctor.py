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
from studio import kling, kokoro, layers, local_models, media, visuals, voice


@dataclass
class Check:
    stage: str
    provider: str
    ok: bool
    detail: str
    stand_in: bool = False  # works, but a free fallback was picked because a key is missing


def _ffmpeg() -> Check:
    if not (shutil.which(media.ffmpeg_bin()) and shutil.which(media.ffprobe_bin())):
        return Check("assembly", "ffmpeg", False, "not found; on a Mac: brew install ffmpeg-full")
    if not media.can_burn_captions():
        return Check("assembly", "ffmpeg", False, media.NO_CAPTIONS_HELP)
    return Check("assembly", "ffmpeg", True, f"found, burns captions ({media.ffmpeg_bin()})")


def _elevenlabs() -> Check:
    key = os.getenv("ELEVENLABS_API_KEY", "")
    if not key:
        return Check("voice", "elevenlabs", False, "ELEVENLABS_API_KEY is not set")
    try:
        resp = http_client.get(
            "https://api.elevenlabs.io/v1/voices", headers={"xi-api-key": key}, timeout=30
        )
        if resp.status_code in (401, 403):
            detail = "key rejected by ElevenLabs"
            if "missing_permissions" in resp.text:
                detail = "key lacks a permission: allow Text to Speech and Voices (read) on it"
            return Check("voice", "elevenlabs", False, detail)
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


def _kokoro() -> Check:
    name = os.getenv("STUDIO_VOICE") or voice.DEFAULT_VOICES["kokoro"]
    try:
        kokoro.ready(name)
    except kokoro.KokoroError as exc:
        return Check("voice", "kokoro", False, str(exc))
    needed = (local_models.KOKORO_MODEL, local_models.KOKORO_VOICES)
    missing = sum(m.size for m in needed if not local_models.have(m)) // 1_000_000
    detail = f"voice '{name}', free, on this computer"
    if missing:
        detail += f"; the first video downloads {missing} MB"
    return Check("voice", "kokoro", True, detail)


def _layers() -> Check:
    if not layers.installed():
        return Check("motion", "layers", False, layers.INSTALL_HELP)
    detail = "free, on this computer"
    model = local_models.CUTOUT_MODEL
    if not local_models.have(model):
        detail += f"; the first video downloads {model.size // 1_000_000} MB"
    return Check("motion", "layers", True, detail)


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
    if code in (1100, 1101, 1102):
        return Check(
            "visuals",
            "kling",
            False,
            f"key works, but the account has no usable credit (code {code})",
        )
    # The made-up task id may come back as "no such task"; that still proves the key.
    if code not in (0, 1200, 1201, 1203):
        return Check(
            "visuals", "kling", False, f"unexpected Kling reply ({resp.status_code}, code {code})"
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
    checks.append(_ffmpeg())
    checks.append(_openrouter())

    tts_name = voice.pick_provider(tts)
    if tts_name == "elevenlabs":
        checks.append(_elevenlabs())
    elif tts_name == "kokoro":
        checks.append(_kokoro())
    elif tts_name == "gemini":
        found = bool(os.getenv("GEMINI_API_KEY"))
        detail = "key set" if found else "GEMINI_API_KEY is not set"
        checks.append(Check("voice", "gemini", found, detail))
    else:
        free = tts == "auto"
        detail = "free voice; set ELEVENLABS_API_KEY to use ElevenLabs" if free else "selected"
        checks.append(Check("voice", tts_name, True, detail, stand_in=free))

    img = visuals.pick_image_provider(images)
    motion = visuals.pick_animator(animate)
    if "kling" in (img, motion):
        checks.append(_kling())
    for stage, name, asked, free_name in (
        ("images", img, images, "pollinations"),
        ("motion", motion, animate, "kenburns"),
    ):
        if name == "layers":
            checks.append(_layers())
            continue
        free = asked == "auto" and name == free_name
        detail = "free stand-in; set KLING_API_KEY to use Kling" if free else "selected"
        checks.append(Check(stage, name, True, detail, stand_in=free))
    return checks


def report(checks: List[Check]) -> str:
    lines = [
        f"{'OK ' if c.ok else 'FIX'}  {c.stage:<13} {c.provider:<12} {c.detail}" for c in checks
    ]
    ready = all(c.ok for c in checks)
    lines.append("")
    free = ", ".join(c.stage for c in checks if c.stand_in)
    if not ready:
        lines.append("Fix the lines marked FIX, then run --check again.")
    elif free:
        lines.append(f"Ready to make videos, but with free stand-ins for: {free}.")
    else:
        lines.append("Ready to make videos.")
    return "\n".join(lines)
