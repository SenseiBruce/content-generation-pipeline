"""Art direction: give every scene a visual prompt, a motion prompt and a shared style.

With ``OPENROUTER_API_KEY`` set, one LLM call writes a style guide for the whole
video (palette, medium, lighting, recurring characters) and a prompt per scene,
so the images look like one film instead of unrelated stock shots. Prompts the
script already has are kept and only polished. The narration is never changed.

Without a key, prompts are derived from the narration with simple rules.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List

from pipeline import http_client
from studio.models import VideoPlan

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_STYLE = (
    "cinematic, photorealistic, dramatic natural lighting, rich color grade, "
    "shallow depth of field, high detail"
)
NO_TEXT = "no text, no letters, no captions, no watermark, no logos"
DEFAULT_MOTION = "slow cinematic push-in, subtle parallax, gentle ambient movement"

SYSTEM_PROMPT = """You are the art director for an AI-generated narrated video.
You receive the narration of each scene and, for some scenes, a visual note from the scriptwriter.
Return ONLY a JSON object:
{
  "style": "one sentence style guide used for every image: medium, palette, lighting, lens, mood, and a fixed description of any recurring character",
  "scenes": [
    {"id": 1, "visual_prompt": "...", "motion_prompt": "..."}
  ]
}
Rules for visual_prompt (40-70 words): describe one concrete, filmable frame that shows what the narration says at that moment; subject, setting, composition, lighting. Follow the scriptwriter's visual note when one is given. Never ask for text, letters, numbers, logos, charts with labels, or UI in the image. Re-describe recurring characters identically every time.
Rules for motion_prompt (8-20 words): the camera move and subject motion for a 5 second image-to-video shot.
Keep one entry per input scene, same ids, same order."""


def _fallback_visual(narration: str) -> str:
    text = re.sub(r"[\"“”]", "", narration)
    text = re.sub(r"\b(you|your|I|we|our|me|my)\b", "a person", text, flags=re.IGNORECASE)
    return f"A cinematic scene that visually represents: {text}"


def _call_llm(plan: VideoPlan, api_key: str, model: str) -> Dict[str, Any]:
    payload_scenes = [
        {"id": s.id, "narration": s.narration, "visual_note": s.visual_prompt or None}
        for s in plan.scenes
    ]
    user = json.dumps(
        {
            "title": plan.title,
            "aspect_ratio": plan.aspect_ratio,
            "requested_style": plan.style or None,
            "scenes": payload_scenes,
        },
        ensure_ascii=False,
    )
    resp = http_client.post(
        OPENROUTER_URL,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user},
            ],
            "temperature": 0.6,
            "response_format": {"type": "json_object"},
        },
        timeout=120,
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if not match:
        raise ValueError("art director returned no JSON")
    return json.loads(match.group(0))


def direct(plan: VideoPlan, use_llm: bool = True, log: Any = None) -> VideoPlan:
    """Fill in style, visual and motion prompts. Returns a new plan."""
    plan = plan.model_copy(deep=True)
    api_key = os.getenv("OPENROUTER_API_KEY", "")
    model = os.getenv("STUDIO_DIRECTOR_MODEL") or os.getenv("OPENROUTER_MODEL") or "openai/gpt-4o"

    result: Dict[str, Any] = {}
    if use_llm and api_key:
        try:
            result = _call_llm(plan, api_key, model)
        except Exception as exc:  # noqa: BLE001 - any failure falls back to rules
            if log:
                log.warning("Art director LLM failed (%s); using rule-based prompts.", exc)
            result = {}
    elif use_llm and log:
        log.info("OPENROUTER_API_KEY not set; using rule-based visual prompts.")

    by_id: Dict[int, Dict[str, Any]] = {}
    for item in result.get("scenes", []) if isinstance(result.get("scenes"), list) else []:
        if isinstance(item, dict) and "id" in item:
            try:
                by_id[int(item["id"])] = item
            except (TypeError, ValueError):
                continue

    if not plan.style:
        plan.style = str(result.get("style") or DEFAULT_STYLE).strip()

    for scene in plan.scenes:
        item = by_id.get(scene.id, {})
        visual = str(item.get("visual_prompt") or "").strip()
        motion = str(item.get("motion_prompt") or "").strip()
        scene.visual_prompt = visual or scene.visual_prompt or _fallback_visual(scene.narration)
        scene.motion_prompt = scene.motion_prompt or motion or DEFAULT_MOTION
    return plan


def image_prompt(plan: VideoPlan, index: int) -> str:
    """The full prompt sent to the image model for scene ``index``."""
    scene = plan.scenes[index]
    orientation = {
        "9:16": "vertical 9:16 composition, subject centered",
        "16:9": "widescreen 16:9 composition",
        "1:1": "square composition, subject centered",
    }[plan.aspect_ratio]
    parts: List[str] = [
        scene.visual_prompt.rstrip(". "),
        plan.style or DEFAULT_STYLE,
        orientation,
        NO_TEXT,
    ]
    return ", ".join(p for p in parts if p)
