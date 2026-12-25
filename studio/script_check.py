"""A quick look at a plan before any money is spent on it.

``review(plan)`` estimates how long the video will run from the word count
(about 2.6 spoken words a second, the pace of the studio's voices) and flags
what tends to cost views on Shorts:

* a vertical video likely to run past 60 seconds, or past 3 minutes, after
  which YouTube no longer counts it as a Short
* a first scene that takes more than about 4 seconds to say, since most
  viewers decide in the first two or three
* a scene that keeps one picture on screen for more than about 12 seconds
* a scene so short it flashes by, or a silent pause that drags
* the same narration twice, or a missing or over-long title
* a score bar that goes down, jumps by two goals, or disagrees with the big type

``split_long_scenes(plan)`` fixes the long-scene case: it cuts a scene's
narration at sentence breaks (then commas, then the middle) into scenes short
enough to hold one picture each. The first part keeps the scene's prompts and
SFX; the rest get new pictures from the art director.

It reads the plan only: no network, no keys. ``make_video.py --review`` prints
it and stops; ``--plan-only`` and ``--estimate`` print it too, and a render logs
any warnings before it starts.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from studio.assemble import GAP as SCENE_GAP
from studio.models import Scene, VideoPlan
from studio.story import scores

WORDS_PER_SECOND = float(os.getenv("STUDIO_WORDS_PER_SECOND", "2.6"))
HOOK_SECONDS = 4.0
LONG_SCENE_SECONDS = 12.0
SHORT_SCENE_SECONDS = 1.2
LONG_PAUSE = 3.0
SHORT_TARGET = 60.0
SHORTS_LIMIT = 180.0
TITLE_LIMIT = 100

_WORD = re.compile(r"[\w'’%$₹€£.-]+")


@dataclass
class Finding:
    level: str  # "warn" or "info"
    message: str
    scene: Optional[int] = None
    how: str = ""  # what to type in the terminal about it; the page has buttons instead

    def __str__(self) -> str:
        where = f"scene {self.scene}: " if self.scene is not None else ""
        return f"[{self.level}] {where}{self.message}{self.how}"


def words(text: str) -> int:
    return len(_WORD.findall(text))


def speak_seconds(text: str) -> float:
    return words(text) / WORDS_PER_SECOND


def estimate_seconds(plan: VideoPlan) -> float:
    return sum(s.pause + speak_seconds(s.narration) + SCENE_GAP for s in plan.scenes)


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
                f"the opening line takes about {hook_time:.1f}s to say "
                f"({words(hook.narration)} words); most viewers decide in the first 2-3s",
                hook.id,
            )
        )

    seen: dict[str, int] = {}
    for s in plan.scenes:
        t = s.pause + speak_seconds(s.narration) + SCENE_GAP
        if t > LONG_SCENE_SECONDS:
            out.append(
                Finding(
                    "warn",
                    f"one picture stays on screen for about {t:.0f}s; splitting it into "
                    "two scenes keeps the eye moving",
                    s.id,
                    how=" (--split-long does it for you)",
                )
            )
        elif t < SHORT_SCENE_SECONDS:
            out.append(Finding("info", f"only about {t:.1f}s long; it may flash by", s.id))
        if s.pause > LONG_PAUSE:
            out.append(
                Finding("warn", f"{s.pause:g}s with no words; viewers may think it stopped", s.id)
            )
        key = _norm(s.narration)
        if key and key in seen:
            out.append(Finding("warn", f"same narration as scene {seen[key]}", s.id))
        seen.setdefault(key, s.id)
    out += _score_findings(plan)

    title = plan.title.strip()
    if not title or title == "Untitled video":
        out.append(Finding("warn", "no title", how="; pass --title or add a first-line title"))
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


_SENTENCE = re.compile(r"(?<=[.!?…।])\s+")
# What a viewer will correct in the comments: figures, dates, and claims to be the only one.
_CHECKABLE = re.compile(
    r"\d|[“\"]\w"
    r"|\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen"
    r"|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety"
    r"|hundred|thousand|lakh|crore|million|billion|half|twice"
    r"|january|february|april|june|july|august|september|october|november|december"
    r"|first|last|only|never|always|nobody|no one|every|record|most|fewest|oldest|youngest"
    r"|biggest|largest|smallest|fastest|longest|greatest|best|worst)\b",
    re.IGNORECASE,
)


def claims(plan: VideoPlan) -> List[Tuple[int, str]]:
    """The lines most worth a fact check, with their scene. Not every fact there is."""
    found = []
    for scene in plan.scenes:
        spoken = _SENTENCE.split(scene.narration.strip())
        found += [(scene.id, line) for line in spoken if _CHECKABLE.search(line)]
        if _SCORE.match(scene.score.strip()):
            found.append((scene.id, f"Score bar: {scene.score.strip()}"))
    return found


_SCORE = re.compile(r"^(\D*?)\s*(\d{1,3})\s*[-\u2013:]\s*(\d{1,3})\s*(\D*)$")


def _read_score(text: str) -> Optional[Tuple[Tuple[str, str], int, int]]:
    """``Argentina 2-1 England`` as (the two names, 2, 1); None for anything else."""
    found = _SCORE.match(text.strip())
    if not found:
        return None
    return (_norm(found[1]), _norm(found[4])), int(found[2]), int(found[3])


def _score_findings(plan: VideoPlan) -> List[Finding]:
    """A score bar that looks wrong: it drops, jumps two goals, or argues with the big type."""
    out: List[Finding] = []
    showing = [_read_score(line) for line in scores([s.score for s in plan.scenes])]
    for i, scene in enumerate(plan.scenes):
        now, before = showing[i], showing[i - 1] if i else None
        if now and before and now[0] == before[0]:
            step = f"the score goes from {before[1]}-{before[2]} to {now[1]}-{now[2]}"
            up = (now[1] - before[1], now[2] - before[2])
            if min(up) < 0:
                out.append(Finding("warn", f"{step}; is that right?", scene.id))
            elif max(up) > 1 and max(now[1:]) < 10:  # goals, not runs or basketball points
                out.append(Finding("warn", f"{step}; was a goal left out before this?", scene.id))
        big = _read_score(scene.big_text)
        # Big type may give the score from the other side.
        if big and big[0] == ("", "") and now and sorted(big[1:]) != sorted(now[1:]):
            out.append(
                Finding(
                    "warn",
                    f"the big type says {scene.big_text.strip()} while the score bar says "
                    f"{now[1]}-{now[2]}",
                    scene.id,
                )
            )
    return out


def format_claims(plan: VideoPlan) -> str:
    found = claims(plan)
    if not found:
        return ""
    lines = [f"  scene {scene}: {line}" for scene, line in found]
    return "\n".join(["Check these are true (names too, which are not listed):", *lines])


_CLAUSE = re.compile(r"(?<=[,;:—])\s+")


def _pieces(text: str, max_seconds: float) -> List[str]:
    """Sentences, and clauses or halves of any sentence that is still too long."""
    out: List[str] = []
    for sentence in _SENTENCE.split(text.strip()):
        if speak_seconds(sentence) <= max_seconds:
            out.append(sentence)
            continue
        for clause in _CLAUSE.split(sentence):
            out.extend(_halves(clause, max_seconds))
    return [p for p in out if p.strip()]


def _halves(text: str, max_seconds: float) -> List[str]:
    tokens = text.split()
    if len(tokens) < 2 or speak_seconds(text) <= max_seconds:
        return [text]
    half = len(tokens) // 2
    return _halves(" ".join(tokens[:half]), max_seconds) + _halves(
        " ".join(tokens[half:]), max_seconds
    )


def _chunks(text: str, max_seconds: float) -> List[str]:
    """Group pieces into as few chunks as fit, then even them out."""
    pieces = _pieces(text, max_seconds)
    chunks: List[str] = []
    for piece in pieces:
        if chunks and speak_seconds(chunks[-1] + " " + piece) <= max_seconds:
            chunks[-1] = chunks[-1] + " " + piece
        else:
            chunks.append(piece)
    return chunks


def split_long_scenes(
    plan: VideoPlan, max_seconds: float = LONG_SCENE_SECONDS
) -> Tuple[VideoPlan, int]:
    """A copy of ``plan`` with long scenes split; also returns how many were split."""
    limit = max_seconds - SCENE_GAP
    scenes: List[Scene] = []
    split = 0
    for scene in plan.scenes:
        if speak_seconds(scene.narration) <= limit:
            scenes.append(scene.model_copy(deep=True))
            continue
        parts = _chunks(scene.narration, limit)
        if len(parts) < 2:
            scenes.append(scene.model_copy(deep=True))
            continue
        split += 1
        scenes.append(scene.model_copy(update={"narration": parts[0]}, deep=True))
        for part in parts[1:]:
            scenes.append(Scene(id=0, narration=part))
    for i, scene in enumerate(scenes, start=1):
        scene.id = i
    return plan.model_copy(update={"scenes": scenes}, deep=True), split
