"""Read video-studio scripts and turn them into studio ``VideoPlan``s.

video-studio wrote two script shapes, both handled here:

* **Scene scripts** (``script-gen.js``, ``vault/scripts/latest.json``)::

      {"title", "hook", "script", "call_to_action",
       "scenes": [{"time": "0-10s", "text", "overlayConcepts": [...], "imagePrompt"}]}

* **Timed-prompt scripts** (``script.json``, ``src/script.ts``)::

      {"title", "hook", "script", "call_to_action", "voiceover_tone",
       "visual_prompts": ["0-10s: storm clouds ...", "10-25s: ..."],
       "hashtags": [...], "keywords": [...]}

  The narration is the hook, the body and the call to action; each timed visual
  prompt becomes a scene, and the body's sentences are shared out across the
  middle scenes in proportion to their length.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from channels.base import Channel
from studio import thumbnail
from studio.models import Scene, VideoPlan
from studio.parser import parse_script, split_sentences

TIME_RANGE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*[-–—]\s*(\d+(?:\.\d+)?)\s*s?\s*:?\s*(.*)$", re.S)
OVERLAY = re.compile(r"overlay\s*:\s*['\"“‘]?(.+?)['\"”’]?\s*$", re.IGNORECASE)


def parse_time_range(text: str) -> Tuple[Optional[float], Optional[float], str]:
    """``"10-25s: A light switch"`` -> ``(10.0, 25.0, "A light switch")``."""
    match = TIME_RANGE.match(text or "")
    if not match:
        return None, None, (text or "").strip()
    return float(match.group(1)), float(match.group(2)), match.group(3).strip()


def _str(data: Dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _list(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        return [v.strip() for v in re.split(r"[,\n]", value) if v.strip()]
    return []


def _overlay_text(concepts: List[str]) -> str:
    return " · ".join(c.upper() for c in concepts[:3])


def _scene_script(data: Dict[str, Any]) -> List[Scene]:
    scenes: List[Scene] = []
    for raw in data.get("scenes") or []:
        if not isinstance(raw, dict):
            continue
        narration = _str(raw, "text", "narration", "voice_over", "voiceover")
        if not narration:
            continue
        start, end, _ = parse_time_range(_str(raw, "time"))
        scene = Scene(
            id=len(scenes) + 1,
            narration=narration,
            visual_prompt=_str(raw, "imagePrompt", "image_prompt", "visual_prompt", "visual"),
            on_screen_text=_str(raw, "on_screen_text")
            or _overlay_text(_list(raw.get("overlayConcepts"))),
        )
        if start is not None and end is not None:
            scene.time = [start, end]  # type: ignore[attr-defined]
        scenes.append(scene)
    return scenes


def _share_sentences(sentences: List[str], weights: List[float]) -> List[List[str]]:
    """Split sentences into ``len(weights)`` runs, sized roughly by weight, none empty."""
    slots = len(weights)
    if slots == 0:
        return []
    if len(sentences) <= slots:
        return [[s] for s in sentences] + [[] for _ in range(slots - len(sentences))]
    words = [len(s.split()) for s in sentences]
    total_words = sum(words)
    total_weight = sum(weights) or float(slots)
    targets = []
    running = 0.0
    for w in weights[:-1]:
        running += w / total_weight
        targets.append(running * total_words)
    groups: List[List[str]] = [[] for _ in range(slots)]
    slot, said = 0, 0
    for i, sentence in enumerate(sentences):
        remaining_sentences = len(sentences) - i
        remaining_slots = slots - slot
        if (
            slot < slots - 1
            and groups[slot]
            and (said >= targets[slot] or remaining_sentences <= remaining_slots - 1)
        ):
            slot += 1
        groups[slot].append(sentence)
        said += words[i]
    return groups


def _timed_prompt_script(data: Dict[str, Any]) -> List[Scene]:
    hook = _str(data, "hook")
    body = _str(data, "script", "body")
    cta = _str(data, "call_to_action", "cta")
    prompts = _list(data.get("visual_prompts"))
    if not prompts:
        text = "\n\n".join(p for p in (hook, body, cta) if p)
        return list(parse_script(text).scenes) if text else []

    timed = [parse_time_range(p) for p in prompts]
    visuals, overlays = [], []
    for _, _, desc in timed:
        overlay = OVERLAY.search(desc)
        overlays.append(overlay.group(1).strip() if overlay else "")
        visuals.append(OVERLAY.sub("", desc).strip(" .;-") if overlay else desc)

    n = len(prompts)
    narration: List[List[str]] = [[] for _ in range(n)]
    sentences = split_sentences(body) if body else []
    if n == 1:
        narration[0] = [t for t in [hook, *sentences, cta] if t]
    else:
        first = 1 if hook else 0
        last = n - 1 if cta else n
        middle = list(range(first, last)) or [min(first, n - 1)]
        weights = []
        for i in middle:
            start, end, _ = timed[i]
            weights.append((end - start) if start is not None and end is not None else 1.0)
        for i, group in zip(middle, _share_sentences(sentences, weights)):
            narration[i].extend(group)
        if hook:
            narration[0].insert(0, hook)
        if cta:
            narration[n - 1].append(cta)

    scenes: List[Scene] = []
    for i in range(n):
        text = " ".join(narration[i]).strip()
        if not text:
            # A beat with no words of its own: fold its picture into the previous scene.
            if scenes and visuals[i]:
                scenes[-1].visual_prompt = f"{scenes[-1].visual_prompt}; then {visuals[i]}"
            continue
        scene = Scene(
            id=len(scenes) + 1,
            narration=text,
            visual_prompt=visuals[i] or (visuals[i - 1] if i else ""),
            on_screen_text=overlays[i],
        )
        start, end, _ = timed[i]
        if start is not None and end is not None:
            scene.time = [start, end]  # type: ignore[attr-defined]
        scenes.append(scene)
    return scenes


def to_plan(data: Dict[str, Any], channel: Optional[Channel] = None) -> VideoPlan:
    """Convert one video-studio script into a studio plan for ``channel``."""
    if not isinstance(data, dict):
        raise ValueError("a video-studio script is a JSON object")
    scenes = _scene_script(data) if data.get("scenes") else _timed_prompt_script(data)
    if not scenes:
        raise ValueError("script has no narration (hook, script, scenes[].text)")
    title = _str(data, "title") or "Untitled video"
    plan = VideoPlan(
        title=title,
        style=channel.style if channel else "",
        aspect_ratio=channel.aspect_ratio if channel else "9:16",  # type: ignore[arg-type]
        scenes=scenes,
    )
    tone = _str(data, "voiceover_tone")
    if tone:
        plan.voiceover_tone = tone  # type: ignore[attr-defined]
    # Model-written, so checked against what the video says (no invented numbers).
    narration = " ".join(scene.narration for scene in scenes)
    thumb = thumbnail.script_text(_str(data, "thumbnail_text"), title, narration)
    if thumb:
        plan.thumbnail_text = thumb  # type: ignore[attr-defined]
    return plan


def metadata(data: Dict[str, Any], channel: Channel) -> Dict[str, Any]:
    """Upload metadata (title, description, tags) in the shape the publisher reads."""
    title = _str(data, "title") or "Untitled video"
    tags = channel.hashtags(_list(data.get("hashtags")) + _list(data.get("keywords")))
    hook = _str(data, "hook")
    concept = _str(data, "nlp_concept", "concept")
    lines = [hook] if hook else []
    if concept:
        lines.append(f"Technique: {concept}")
    lines.append("Educational content, not medical or mental-health advice.")
    lines.append(" ".join(f"#{t}" for t in tags[:6]))
    return {
        "channel": channel.key,
        "channel_name": channel.display_name,
        "title": title[:100],
        "description": "\n\n".join(lines),
        "tags": tags,
        "timezone": channel.timezone,
        "publish_slots": list(channel.publish_slots),
        "background_music": _str(data, "background_music"),
        "concept": concept,
    }


def load(path: Path) -> Dict[str, Any]:
    """Load a video-studio script from .json, or from ``src/script.ts``'s object literal."""
    text = path.read_text(encoding="utf-8")
    if path.suffix in (".ts", ".js"):
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end < start:
            raise ValueError(f"no object literal in {path}")
        text = text[start : end + 1]
        text = re.sub(r",\s*([}\]])", r"\1", text)  # trailing commas are fine in TS
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a script object")
    return data


def summarize_vault(folder: Path) -> List[Dict[str, Any]]:
    """One row per JSON script in a vault folder (replaces video-studio's 82 list/count CLIs)."""
    rows: List[Dict[str, Any]] = []
    for path in sorted(folder.glob("*.json")):
        row: Dict[str, Any] = {"file": path.name}
        try:
            data = load(path)
        except (ValueError, json.JSONDecodeError) as exc:
            row.update(valid=False, error=str(exc))
            rows.append(row)
            continue
        scenes = data.get("scenes") or data.get("visual_prompts") or []
        if not isinstance(scenes, list):
            scenes = []
        blank_prompts = sum(
            1
            for s in scenes
            if isinstance(s, dict) and not _str(s, "imagePrompt", "image_prompt", "visual_prompt")
        )
        row.update(
            valid=bool(_str(data, "hook", "script") or data.get("scenes")),
            title=_str(data, "title"),
            scenes=len(scenes),
            has_hook=bool(_str(data, "hook")),
            has_cta=bool(_str(data, "call_to_action")),
            blank_prompts=blank_prompts,
        )
        rows.append(row)
    return rows
