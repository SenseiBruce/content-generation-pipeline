"""What a video costs: voice, images and motion, priced from ``rates.json``.

Every render writes ``cost.json`` next to ``final.mp4`` and a short ``cost``
block into ``timeline.json``. Two totals are kept apart:

* ``this_run``    what this render paid for. Scenes reused from the cache are free.
* ``full_render`` what the same video costs from scratch, cache or not.

Before rendering, :func:`estimate` prices the plan from scratch, and
:func:`check_budget` stops a render whose estimate is over ``--max-cost``
(or ``STUDIO_MAX_COST``) before any paid call is made.

Prices live in ``studio/rates.json``. Set ``STUDIO_RATES`` to a JSON file in
the same shape to override any entry. Script-writing and prompt LLM calls are
not counted: they are a few cents at most next to images and motion.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from studio.models import Scene, VideoPlan

RATES_FILE = Path(__file__).resolve().parent / "rates.json"
FAL_FPS = 16

# fal.ai bills FLUX by megapixel, rounded up; these are the sizes visuals.py asks for.
FAL_IMAGE_SIZES = {"9:16": (576, 1024), "16:9": (1024, 576), "1:1": (1024, 1024)}


class BudgetExceeded(RuntimeError):
    """The estimate for a render is over the spending limit."""


@dataclass
class Item:
    stage: str  # voice | images | motion
    provider: str  # the rates.json key, e.g. "kling-1080p"
    scene: int
    units: float
    unit: str
    price: Optional[float]  # per unit; None when the price is unknown
    cached: bool = False

    @property
    def cost(self) -> Optional[float]:
        return None if self.price is None else round(self.units * self.price, 6)


# ── Rates ────────────────────────────────────────────────────────────────


def load_rates(path: Optional[Path] = None) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Built-in rates, with ``STUDIO_RATES`` (or ``path``) laid over them entry by entry."""
    rates = json.loads(RATES_FILE.read_text(encoding="utf-8"))
    rates.pop("_about", None)
    override = path or (Path(os.environ["STUDIO_RATES"]) if os.getenv("STUDIO_RATES") else None)
    if override:
        extra = json.loads(Path(override).read_text(encoding="utf-8"))
        for stage, entries in extra.items():
            if stage.startswith("_") or not isinstance(entries, dict):
                continue
            rates.setdefault(stage, {}).update(entries)
    return rates


# The model each built-in price is for: (env var that changes it, default model).
# Another model gets its own key, "<key>@<model>", which is unpriced unless your
# STUDIO_RATES file prices it, so a pricier model is never billed at the default's rate.
PRICED_MODELS: Dict[tuple[str, str], tuple[str, str]] = {
    ("voice", "openai"): ("OPENAI_TTS_MODEL", "gpt-4o-mini-tts"),
    ("images", "runware"): ("STUDIO_RUNWARE_MODEL", "runware:101@1"),
    ("images", "fal"): ("STUDIO_FAL_IMAGE_MODEL", "fal-ai/flux/dev"),
    ("images", "openai"): ("OPENAI_IMAGE_MODEL", "gpt-image-1"),
    ("images", "gemini"): ("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image"),
    ("images", "kling"): ("KLING_IMAGE_MODEL", "kling-3.0"),
    ("motion", "kling"): ("KLING_VIDEO_MODEL", "kling-3.0"),
    ("motion", "fal"): ("STUDIO_FAL_VIDEO_MODEL", "fal-ai/wan/v2.2-a14b/image-to-video"),
}


def rate_key(stage: str, provider: str) -> str:
    """The rates.json key for a provider, including the model or resolution it runs at."""
    key = provider
    if stage == "voice" and provider == "elevenlabs":
        model = os.getenv("ELEVENLABS_MODEL", "eleven_multilingual_v2").lower()
        key = "elevenlabs-flash" if ("flash" in model or "turbo" in model) else "elevenlabs"
    elif stage == "motion" and provider == "kling":
        key = f"kling-{os.getenv('KLING_VIDEO_RESOLUTION', '1080p').lower()}"
    elif stage == "motion" and provider == "fal":
        key = f"fal-{os.getenv('STUDIO_FAL_VIDEO_RESOLUTION', '720p').lower()}"
    env, default = PRICED_MODELS.get((stage, provider), ("", ""))
    model = os.getenv(env, "").strip() if env else ""
    if model and model != default:
        key = f"{key}@{model}"
    return key


def _rate(rates: Dict[str, Any], stage: str, key: str) -> tuple[Optional[float], str]:
    entry = rates.get(stage, {}).get(key)
    if not isinstance(entry, dict):
        return None, "unit"
    price = entry.get("price")
    return (float(price) if price is not None else None), str(entry.get("unit", "unit"))


# ── Billed units ─────────────────────────────────────────────────────────


def fal_frames(seconds: float) -> int:
    """Frames asked of Wan: 17-161 (about 1-10s at 16fps)."""
    return min(161, max(17, int(math.ceil(seconds * FAL_FPS)) + 1))


def motion_seconds(provider: str, scene_seconds: float) -> float:
    """Seconds of generated video a provider bills for one scene."""
    if provider == "kling":
        from studio import kling

        return float(
            kling.clip_seconds(
                scene_seconds, os.getenv("KLING_VIDEO_MODEL", kling.DEFAULT_VIDEO_MODEL)
            )
        )
    if provider == "fal":
        return round(fal_frames(scene_seconds) / FAL_FPS, 3)
    return 0.0


def _megapixels(aspect: str) -> int:
    w, h = FAL_IMAGE_SIZES.get(aspect, (1024, 1024))
    return max(1, math.ceil(w * h / 1_000_000))


def _voice_units(unit: str, chars: int, seconds: float) -> float:
    if unit == "1k_chars":
        return round(chars / 1000.0, 4)
    if unit == "minute":
        return round(seconds / 60.0, 4)
    if unit == "second":
        return round(seconds, 3)
    return 1.0


def voice_item(
    provider: str,
    scene: int,
    chars: int,
    seconds: float,
    rates: Dict[str, Any],
    cached: bool = False,
) -> Item:
    key = rate_key("voice", provider)
    price, unit = _rate(rates, "voice", key)
    return Item("voice", key, scene, _voice_units(unit, chars, seconds), unit, price, cached)


def image_item(
    provider: str, scene: int, aspect: str, rates: Dict[str, Any], cached: bool = False
) -> Item:
    key = rate_key("images", provider)
    price, unit = _rate(rates, "images", key)
    units = float(_megapixels(aspect)) if unit == "megapixel" else 1.0
    return Item("images", key, scene, units, unit, price, cached)


def motion_item(
    provider: str, scene: int, scene_seconds: float, rates: Dict[str, Any], cached: bool = False
) -> Item:
    key = rate_key("motion", provider)
    price, unit = _rate(rates, "motion", key)
    return Item("motion", key, scene, motion_seconds(provider, scene_seconds), unit, price, cached)


# ── Totals ───────────────────────────────────────────────────────────────


def _money(value: float) -> float:
    return round(value, 4)


def summarize(items: Sequence[Item], max_cost: Optional[float] = None) -> Dict[str, Any]:
    """Totals for cost.json. Unknown prices are listed, never counted as zero silently."""
    full = sum(i.cost or 0.0 for i in items)
    paid = sum(i.cost or 0.0 for i in items if not i.cached)
    by_stage: Dict[str, float] = {}
    for item in items:
        by_stage[item.stage] = by_stage.get(item.stage, 0.0) + (item.cost or 0.0)
    unpriced = sorted({f"{i.stage}:{i.provider}" for i in items if i.price is None})
    summary: Dict[str, Any] = {
        "currency": "USD",
        "this_run": _money(paid),
        "full_render": _money(full),
        "by_stage": {k: _money(v) for k, v in sorted(by_stage.items())},
        "cached_items": sum(1 for i in items if i.cached),
        "unpriced": unpriced,
    }
    if max_cost is not None:
        summary["max_cost"] = max_cost
    return summary


def to_json(items: Iterable[Item], summary: Dict[str, Any]) -> Dict[str, Any]:
    rows = []
    for item in items:
        row = asdict(item)
        row["cost"] = item.cost
        rows.append(row)
    return {
        **summary,
        "items": rows,
        "note": "Estimates from studio/rates.json; LLM calls not included.",
    }


def format_line(summary: Dict[str, Any]) -> str:
    """One line for the console, e.g. ``Cost: $0.42 this run ($1.10 from scratch)``."""
    line = f"Cost: ${summary['this_run']:.2f} this run"
    if summary["full_render"] != summary["this_run"]:
        line += f" (${summary['full_render']:.2f} from scratch)"
    if summary.get("unpriced"):
        line += f"; no price for {', '.join(summary['unpriced'])}"
    return line + ", estimated"


# ── Before rendering ─────────────────────────────────────────────────────


def scene_seconds(narration: str, words_per_second: float = 2.6) -> float:
    """Rough spoken length of a scene, before the voice exists."""
    return max(len(narration.split()) / words_per_second, 1.0) + 0.3


def picture_provider(scene: Scene, provider: str) -> str:
    """Who makes a scene's picture: you, the characters' own set, or the provider."""
    if scene.own_picture:
        return "own"
    if scene.stage and scene.stage.set != "picture":
        return "characters"
    return provider


def estimate(
    plan: VideoPlan, providers: Dict[str, str], rates: Optional[Dict[str, Any]] = None
) -> List[Item]:
    """Price a plan from scratch with the providers ``render`` picked."""
    rates = rates or load_rates()
    items: List[Item] = []
    for scene in plan.scenes:
        seconds = scene_seconds(scene.narration)
        on_screen = seconds + scene.pause
        chars = len(scene.narration)
        items.append(voice_item(providers["tts"], scene.id, chars, seconds, rates))
        images = picture_provider(scene, providers["images"])
        items.append(image_item(images, scene.id, plan.aspect_ratio, rates))
        if scene.stage:
            items.append(motion_item("characters", scene.id, on_screen, rates))
        elif providers.get("animate", "kenburns") != "kenburns":
            items.append(motion_item(providers["animate"], scene.id, on_screen, rates))
    return items


def max_cost_from_env() -> Optional[float]:
    raw = os.getenv("STUDIO_MAX_COST", "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"STUDIO_MAX_COST must be a number of dollars, got '{raw}'") from exc


def check_budget(summary: Dict[str, Any], max_cost: Optional[float]) -> None:
    """Stop before any paid call when the from-scratch estimate is over the limit."""
    if max_cost is None:
        return
    if summary["full_render"] > max_cost:
        raise BudgetExceeded(
            f"estimated ${summary['full_render']:.2f} is over the ${max_cost:.2f} limit "
            "(raise --max-cost, or switch to cheaper providers such as --animate kenburns)"
        )
    if summary.get("unpriced"):
        raise BudgetExceeded(
            f"a spending limit is set, but these have no price: {', '.join(summary['unpriced'])}. "
            "Add them to a STUDIO_RATES file so the limit can be checked."
        )
