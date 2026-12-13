"""A quick look at a plan before any money is spent on it.

``review(plan)`` estimates how long the video will run from the word count
(about 2.6 spoken words a second, the pace of the studio's voices) and flags
what tends to cost views on Shorts:

* a vertical video likely to run past 60 seconds, or past 3 minutes, after
  which YouTube no longer counts it as a Short
* a first scene that takes more than about 4 seconds to say, since most
  viewers decide in the first two or three
* a scene that keeps one picture on screen for more than about 12 seconds
* a scene so short it flashes by
* the same narration twice, or a missing or over-long title

It reads the plan only: no network, no keys. ``make_video.py --review`` prints
it and stops; ``--plan-only`` and ``--estimate`` print it too, and a render logs
any warnings before it starts.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import List, Optional

from studio.assemble import GAP as SCENE_GAP
from studio.models import VideoPlan

WORDS_PER_SECOND = float(os.getenv("STUDIO_WORDS_PER_SECOND", "2.6"))
HOOK_SECONDS = 4.0
LONG_SCENE_SECONDS = 12.0
SHORT_SCENE_SECONDS = 1.2
SHORT_TARGET = 60.0
SHORTS_LIMIT = 180.0
TITLE_LIMIT = 100

_WORD = re.compile(r"[\w'’%$₹€£.-]+")


@dataclass
class Finding:
    level: str  # "warn" or "info"
    message: str
    scene: Optional[int] = None

    def __str__(self) -> str:
        where = f"scene {self.scene}: " if self.scene is not None else ""
        return f"[{self.level}] {where}{self.message}"


def words(text: str) -> int:
    return len(_WORD.findall(text))


def speak_seconds(text: str) -> float:
    return words(text) / WORDS_PER_SECOND


def estimate_seconds(plan: VideoPlan) -> float:
    return sum(speak_seconds(s.narration) + SCENE_GAP for s in plan.scenes)


def _norm(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def review(plan: VideoPlan) -> List[Finding]:
    out: List[Finding] = []
    total = estimate_seconds(plan)
    vertical = plan.aspect_ratio == "9:16"
    if vertical and total > SHORTS_LIMIT:
        out.append(
            Finding(
                "warn",
                f"about {total:.0f}s long; past 3 minutes YouTube treats a vertical "
                "video as a regular video, not a Short",
            )
        )
    elif vertical and total > SHORT_TARGET:
        out.append(
            Finding(
                "warn", f"about {total:.0f}s long; Shorts that keep viewers usually stay under 60s"
            )
        )

    hook = plan.scenes[0]
    hook_time = speak_seconds(hook.narration)
    if hook_time > HOOK_SECONDS:
        out.append(
            Finding(
                "warn",
                f"the opening line takes about {hook_time:.0f}s to say "
                f"({words(hook.narration)} words); most viewers decide in the first 2-3s",
                hook.id,
            )
        )

    seen: dict[str, int] = {}
    for s in plan.scenes:
        t = speak_seconds(s.narration) + SCENE_GAP
        if t > LONG_SCENE_SECONDS:
            out.append(
                Finding(
                    "warn",
                    f"one picture stays on screen for about {t:.0f}s; splitting it into "
                    "two scenes keeps the eye moving",
                    s.id,
                )
            )
        elif t < SHORT_SCENE_SECONDS:
            out.append(Finding("info", f"only about {t:.1f}s long; it may flash by", s.id))
        key = _norm(s.narration)
        if key and key in seen:
            out.append(Finding("warn", f"same narration as scene {seen[key]}", s.id))
        seen.setdefault(key, s.id)

    title = plan.title.strip()
    if not title or title == "Untitled video":
        out.append(Finding("warn", "no title; pass --title or add a first-line title"))
    elif len(title) > TITLE_LIMIT:
        out.append(
            Finding("warn", f"title is {len(title)} characters; YouTube allows {TITLE_LIMIT}")
        )
    return out


def format_review(plan: VideoPlan, findings: Optional[List[Finding]] = None) -> str:
    findings = review(plan) if findings is None else findings
    total = estimate_seconds(plan)
    count = sum(words(s.narration) for s in plan.scenes)
    head = f"About {total:.0f}s, {len(plan.scenes)} scenes, {count} words."
    if not findings:
        return head + " Nothing to flag."
    return "\n".join([head] + [f"  {f}" for f in findings])
