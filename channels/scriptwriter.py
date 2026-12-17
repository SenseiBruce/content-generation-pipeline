"""Write a channel's script in video-studio's scene format.

The four beats are video-studio's: hook (0-10s), context (10-25s),
transformation (25-40s) and call to action (40-50s). Without an LLM key a plain
template script is written, so ``--no-llm`` runs end to end.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict

from channels import llm
from channels.base import Channel
from channels.topics import Topic

log = logging.getLogger(__name__)

BEATS = ("0-10s", "10-25s", "25-40s", "40-50s")

GUARDRAILS = (
    "Teach an everyday thinking or communication technique, not therapy. "
    "Never diagnose, never promise to cure or treat anything, never mention "
    "medication, and never present persuasion as a way to pressure or deceive people. "
    "No made-up statistics or studies."
)


def _system(channel: Channel) -> str:
    return f"""You write 50-second vertical videos for "{channel.name}".
Audience: {channel.audience}. Niche: {channel.niche}.
{channel.script_brief}
{GUARDRAILS}
Return JSON with exactly these keys:
"title" (under 70 characters), "thumbnail_text" (2-5 punchy words for the
thumbnail, no number that isn't in the script), "hook", "nlp_concept", "script", "call_to_action",
"hashtags" (5-8 strings without #), "keywords" (3-6 strings),
"scenes": exactly 4 objects for the times {", ".join(BEATS)}, each with
"time", "text" (what the narrator says, 20-40 words, beats 1 and 4 shorter),
"overlayConcepts" (1-3 short words for on-screen text) and
"imagePrompt" (one vivid, cinematic image with no text in it)."""


def template_script(channel: Channel, topic: Topic) -> Dict[str, Any]:
    """A plain script for offline runs. Good enough to preview the render."""
    c = topic.concept
    lines = [
        f"There's a simple idea called {c}, and once you notice it you'll see it everywhere.",
        f"{c} describes a pattern in how we think, talk and decide, usually without realising it.",
        f"Try this today: catch one moment where {c} shows up, name it, "
        "and choose your next step on purpose.",
        "Follow for one small mind skill every day.",
    ]
    prompts = [
        "A person pausing on a busy city street at dusk, one beam of light on them",
        "Abstract glowing threads connecting thoughts inside a translucent head",
        "A person calmly turning a dial from red to blue, soft cinematic light",
        "A sunrise over a quiet horizon, warm and hopeful",
    ]
    return {
        "title": f"{c}: the mind skill you already use",
        "hook": lines[0],
        "nlp_concept": c,
        "script": " ".join(lines[1:3]),
        "call_to_action": lines[3],
        "hashtags": [c.replace(" ", "")],
        "keywords": [c],
        "scenes": [
            {"time": t, "text": text, "overlayConcepts": [], "imagePrompt": p}
            for t, text, p in zip(BEATS, lines, prompts)
        ],
    }


def write(channel: Channel, topic: Topic, use_llm: bool = True) -> Dict[str, Any]:
    """Write one script for ``topic``. Falls back to the template on any LLM failure."""
    if not (use_llm and llm.available()):
        return template_script(channel, topic)
    brief = {"concept": topic.concept, "trend": topic.trend, "angle": topic.angle}
    try:
        data = llm.ask_json(_system(channel), json.dumps(brief), temperature=0.8)
    except Exception as exc:  # noqa: BLE001 - any LLM failure falls back
        log.warning("Script writer failed (%s); using the template script", exc)
        return template_script(channel, topic)
    scenes = data.get("scenes")
    if not isinstance(scenes, list) or not any(
        isinstance(s, dict) and str(s.get("text", "")).strip() for s in scenes
    ):
        log.warning("Script writer returned no scenes; using the template script")
        return template_script(channel, topic)
    data.setdefault("nlp_concept", topic.concept)
    return data
