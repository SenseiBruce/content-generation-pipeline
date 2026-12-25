"""Turn a raw script (usually written by ChatGPT) into a ``VideoPlan``.

Accepted shapes, detected automatically:

* JSON: a ``VideoPlan``-like object (``{"title": ..., "scenes": [{"narration": ...}]}``),
  or the older ``{"scenes": [{"voice_over"|"text": ..., "image_prompt"|"imagePrompt": ...}]}``.
* Labeled screenplay text, the way ChatGPT usually formats video scripts::

      Title: Why Gold Keeps Rising
      Scene 1 - Hook
      Visual: A vault door swinging open, gold glowing inside
      Voiceover: "Gold just hit a record high. Here's why."
      SFX: vault door creak

* A markdown table with Visual / Voiceover columns.
* Plain prose: paragraphs are split into scenes of a few sentences each.

The narration is kept word for word. Stage directions in brackets or parentheses
are pulled out of the narration so they are never read aloud. Sound-effect notes
are kept on the scene and exported to the timeline, since SFX are added by hand.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from studio.models import MAX_PAUSE, Scene, VideoPlan

# Target scene length. ~2.5 spoken words per second, so 28 words is ~11s.
TARGET_WORDS = 22
MAX_WORDS = 34
USUAL_PAUSE = 1.5  # seconds, for a pause with no number

NARRATION_LABELS = {
    "voiceover",
    "voice over",
    "voice-over",
    "vo",
    "v.o.",
    "v/o",
    "narrator",
    "narration",
    "voice",
    "host",
    "speaker",
    "audio",
    "script",
    "dialogue",
    "line",
    "says",
}
VISUAL_LABELS = {
    "visual",
    "visuals",
    "image",
    "images",
    "b-roll",
    "broll",
    "b roll",
    "shot",
    "scene description",
    "footage",
    "camera",
    "video",
    "visual cue",
    "visual prompt",
    "image prompt",
    "background",
    "setting",
}
SCORE_LABELS = {"score", "scoreboard"}
CLOCK_LABELS = {"clock", "match clock"}
CONFETTI_LABELS = {"confetti"}
HAZE_LABELS = {"haze"}
SWEEP_LABELS = {"sweep"}
UNDERLINE_LABELS = {"underline"}
PAUSE_LABELS = {"pause", "silence", "silent beat"}
BIG_LABELS = {"big", "big text", "big number", "huge text"}
TEXT_LABELS = {
    "on-screen text",
    "on screen text",
    "onscreen text",
    "text on screen",
    "text overlay",
    "overlay",
    "caption",
    "title card",
    "on-screen",
    "on screen",
    "text",
    "lower third",
}
SFX_LABELS = {"sfx", "sound", "sound effect", "sound effects", "music", "audio cue", "fx", "bgm"}
MOTION_LABELS = {"motion", "camera move", "camera movement", "animation", "transition"}
TITLE_LABELS = {"title", "video title"}
IGNORED_LABELS = {"duration", "length", "time", "timestamp", "runtime", "tone", "cta note"}

SCENE_HEADER = re.compile(
    r"^\s*(?:#{1,6}\s*)?[\[\(*_]*\s*(?:scene|shot|segment|part|beat|section|slide)\s*"
    r"(?:\d+|[ivx]+|one|two|three|four|five|six|seven|eight|nine|ten)?\b",
    re.IGNORECASE,
)
INTRO_OUTRO_HEADER = re.compile(
    r"^\s*(?:#{1,6}\s*)?[\[\(*_]*\s*(?:hook|intro|introduction|outro|conclusion|cta|"
    r"call to action|opening|closing|ending)\b[^:]*[\]\)*_]*\s*$",
    re.IGNORECASE,
)
TIMESTAMP = re.compile(
    r"^\s*[\[\(]?\s*\d{1,2}:\d{2}(?:\s*[-–—to]+\s*\d{1,2}:\d{2})?\s*[\]\)]?\s*[-–—:|]?\s*"
)
SECONDS_RANGE = re.compile(
    r"^\s*[\[\(]?\s*\d+\s*[-–—]\s*\d+\s*s(?:ec(?:onds)?)?\s*[\]\)]?\s*[:\-–—]?\s*"
)
LABEL_LINE = re.compile(
    r"^\s*[-*•]?\s*[*_]*\s*([A-Za-z][A-Za-z ./\-]{0,24}?)\s*[*_]*\s*:\s*[*_]*\s*(.*)$"
)
BRACKETED = re.compile(r"\[([^\]]*)\]|\(([^)]*)\)|\{([^}]*)\}")
# A sentence ends at . ! ? or … plus any closing quotes or bracket, which stay with it.
SENTENCE_END = re.compile(r"([.!?…][\"'”’)]*)\s+(?=[\"'“‘(]?[A-Z0-9])")

SFX_HINT = re.compile(r"^\s*(?:sfx|sound|music|fx|bgm|audio)\b", re.IGNORECASE)
VISUAL_HINT = re.compile(
    r"^\s*(?:visual|show|shows|showing|cut to|close[- ]up|wide shot|b-?roll|on screen|"
    r"camera|zoom|pan|footage|image|scene|transition|graphic|animation|text)\b",
    re.IGNORECASE,
)


@dataclass
class _Draft:
    narration: List[str] = field(default_factory=list)
    visual: List[str] = field(default_factory=list)
    motion: List[str] = field(default_factory=list)
    text: List[str] = field(default_factory=list)
    big: List[str] = field(default_factory=list)
    score: List[str] = field(default_factory=list)
    clock: List[str] = field(default_factory=list)
    pause: float = 0.0
    confetti: str = ""
    haze: str = ""
    sweep: str = ""
    underline: str = ""
    sfx: List[str] = field(default_factory=list)

    def empty(self) -> bool:
        return not (self.narration or self.visual or self.text or self.sfx)


def _clean_markup(line: str) -> str:
    line = re.sub(r"[*_`]{1,3}", "", line)
    line = re.sub(r"^\s*(?:[-•>]|\d+[.)])\s+", "", line)
    return line.strip()


def _strip_quotes(text: str) -> str:
    text = text.strip()
    pairs = [('"', '"'), ("“", "”"), ("'", "'"), ("‘", "’")]
    for left, right in pairs:
        if len(text) >= 2 and text.startswith(left) and text.endswith(right):
            return text[1:-1].strip()
    return text


def _label_kind(label: str) -> Optional[str]:
    key = re.sub(r"\s+", " ", label.strip().lower().rstrip("."))
    key = re.sub(r"\s*\(.*\)$", "", key)
    for kind, labels in (
        ("narration", NARRATION_LABELS),
        ("visual", VISUAL_LABELS),
        ("text", TEXT_LABELS),
        ("big", BIG_LABELS),
        ("score", SCORE_LABELS),
        ("clock", CLOCK_LABELS),
        ("pause", PAUSE_LABELS),
        ("confetti", CONFETTI_LABELS),
        ("haze", HAZE_LABELS),
        ("sweep", SWEEP_LABELS),
        ("underline", UNDERLINE_LABELS),
        ("sfx", SFX_LABELS),
        ("motion", MOTION_LABELS),
        ("title", TITLE_LABELS),
        ("ignore", IGNORED_LABELS),
    ):
        if key in labels:
            return kind
    return None


def _split_directions(text: str, draft: _Draft) -> str:
    """Move [bracketed] / (parenthetical) directions out of spoken text."""

    def repl(match: re.Match[str]) -> str:
        inner = next(g for g in match.groups() if g is not None).strip()
        if not inner:
            return " "
        label = LABEL_LINE.match(inner)
        if label and _label_kind(label.group(1)) not in (None, "narration", "ignore", "title"):
            _route(_label_kind(label.group(1)) or "visual", label.group(2), draft)
        elif SFX_HINT.match(inner):
            draft.sfx.append(inner)
        elif VISUAL_HINT.match(inner):
            draft.visual.append(inner)
        # Anything else (e.g. "(pause)", "(beat)", "(excited)") is a delivery note: drop it.
        return " "

    cleaned = BRACKETED.sub(repl, text)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def pause_seconds(value: str) -> float:
    """``2``, ``1.5s`` or ``2 seconds``; words alone ("a long beat") mean the usual pause."""
    if value.strip().lower() in ("off", "no", "none"):
        return 0.0
    number = re.search(r"\d+(?:\.\d+)?", value)
    return min(float(number[0]), MAX_PAUSE) if number else USUAL_PAUSE


def _route(kind: str, value: str, draft: _Draft) -> None:
    value = value.strip()
    if not value:
        return
    if kind == "narration":
        spoken = _split_directions(_strip_quotes(value), draft)
        if spoken:
            draft.narration.append(_strip_quotes(spoken))
    elif kind == "visual":
        draft.visual.append(_strip_quotes(value))
    elif kind == "text":
        draft.text.append(_strip_quotes(value))
    elif kind == "score":
        draft.score.append(_strip_quotes(value))
    elif kind == "clock":
        draft.clock.append(_strip_quotes(value))
    elif kind == "pause":
        draft.pause = pause_seconds(value)
    elif kind == "confetti":
        draft.confetti = "" if value.lower() in ("off", "no", "none") else _strip_quotes(value)
    elif kind == "haze":
        draft.haze = "" if value.lower() in ("off", "no", "none") else _strip_quotes(value)
    elif kind == "sweep":
        draft.sweep = "" if value.lower() in ("off", "no", "none") else _strip_quotes(value)
    elif kind == "underline":
        draft.underline = "" if value.lower() in ("off", "no", "none") else _strip_quotes(value)
    elif kind == "big":
        draft.big.append(_strip_quotes(value))
    elif kind == "sfx":
        draft.sfx.append(value)
    elif kind == "motion":
        draft.motion.append(value)


def _word_count(text: str) -> int:
    return len(text.split())


def split_sentences(text: str) -> List[str]:
    marked = SENTENCE_END.sub(lambda m: m.group(1) + "\x00", text.strip())
    parts = [p.strip() for p in marked.split("\x00") if p.strip()]
    return parts or [text.strip()]


def chunk_narration(text: str, target: int = TARGET_WORDS, maximum: int = MAX_WORDS) -> List[str]:
    """Group sentences into scene-sized chunks without breaking a sentence."""
    chunks: List[str] = []
    current: List[str] = []
    count = 0
    for sentence in split_sentences(text):
        n = _word_count(sentence)
        if current and (count >= target or count + n > maximum):
            chunks.append(" ".join(current))
            current, count = [], 0
        current.append(sentence)
        count += n
    if current:
        # Fold a very short tail into the previous chunk.
        if chunks and count < 6 and _word_count(chunks[-1]) + count <= maximum + 8:
            chunks[-1] = chunks[-1] + " " + " ".join(current)
        else:
            chunks.append(" ".join(current))
    return chunks


def _drafts_to_scenes(drafts: List[_Draft], split_long: bool) -> List[Scene]:
    scenes: List[Scene] = []
    pending_visual: List[str] = []
    pending_sfx: List[str] = []
    for draft in drafts:
        narration = " ".join(draft.narration).strip()
        if not narration:
            # A block with only visuals/SFX (e.g. a silent title card): carry it forward.
            pending_visual.extend(draft.visual)
            pending_sfx.extend(draft.sfx)
            continue
        visual = " ".join(pending_visual + draft.visual).strip()
        sfx = pending_sfx + draft.sfx
        pending_visual, pending_sfx = [], []
        pieces = (
            chunk_narration(narration)
            if split_long and _word_count(narration) > MAX_WORDS
            else [narration]
        )
        for index, piece in enumerate(pieces):
            scenes.append(
                Scene(
                    id=len(scenes) + 1,
                    narration=piece,
                    visual_prompt=visual if index == 0 else "",
                    motion_prompt=" ".join(draft.motion) if index == 0 else "",
                    on_screen_text=" ".join(draft.text) if index == 0 else "",
                    sfx=sfx if index == 0 else [],
                    big_text=" ".join(draft.big) if index == 0 else "",
                    score=" ".join(draft.score) if index == 0 else "",
                    clock=" ".join(draft.clock) if index == 0 else "",
                    pause=draft.pause if index == 0 else 0.0,
                    confetti=draft.confetti,
                    haze=draft.haze,
                    sweep=draft.sweep if index == 0 else "",
                    underline=draft.underline if index == 0 else "",
                )
            )
    if scenes and (pending_sfx or pending_visual):
        scenes[-1].sfx.extend(pending_sfx)
    return scenes


def _parse_table(lines: List[str]) -> Optional[List[_Draft]]:
    rows = [ln for ln in lines if ln.strip().startswith("|")]
    if len(rows) < 3:
        return None
    header = [_clean_markup(c).lower() for c in rows[0].strip().strip("|").split("|")]
    kinds = [_label_kind(h) for h in header]
    if "narration" not in kinds:
        return None
    drafts: List[_Draft] = []
    for row in rows[1:]:
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) or not c for c in cells):
            continue
        draft = _Draft()
        for kind, cell in zip(kinds, cells):
            if kind and kind not in ("ignore", "title"):
                _route(kind, _clean_markup(cell).replace("<br>", " "), draft)
        if not draft.empty():
            drafts.append(draft)
    return drafts


def _parse_text(raw: str) -> tuple[str, List[Scene]]:
    lines = raw.replace("\r\n", "\n").split("\n")
    title = ""

    table = _parse_table(lines)
    if table:
        for line in lines:
            m = LABEL_LINE.match(_clean_markup(line))
            if m and _label_kind(m.group(1)) == "title":
                title = _strip_quotes(m.group(2))
                break
        return title, _drafts_to_scenes(table, split_long=True)

    has_headers = any(SCENE_HEADER.match(_clean_markup(ln)) for ln in lines)
    has_labels = any(
        (m := LABEL_LINE.match(_clean_markup(ln))) and _label_kind(m.group(1)) == "narration"
        for ln in lines
    )

    drafts: List[_Draft] = []
    current = _Draft()
    last_kind = "narration"

    def flush() -> None:
        nonlocal current
        if not current.empty():
            drafts.append(current)
        current = _Draft()

    for raw_line in lines:
        line = _clean_markup(raw_line)
        if not line:
            if not has_headers and not has_labels:
                flush()  # plain prose: a blank line ends a paragraph
            continue
        if re.fullmatch(r"[-=_*~]{3,}", line):
            flush()
            continue
        if raw_line.lstrip().startswith("#") and not title and not drafts and current.empty():
            heading = line.lstrip("#").strip()
            if not SCENE_HEADER.match(heading):
                title = heading
                continue
        if SCENE_HEADER.match(line) or (has_labels and INTRO_OUTRO_HEADER.match(line)):
            flush()
            rest = re.split(r"[:\-–—]", line, maxsplit=1)
            tail = rest[1].strip(" []()*") if len(rest) > 1 else ""
            label = LABEL_LINE.match(tail)
            if label and _label_kind(label.group(1)):
                kind = _label_kind(label.group(1)) or "narration"
                _route(kind, label.group(2), current)
                last_kind = kind
            continue
        line = TIMESTAMP.sub("", line)
        line = SECONDS_RANGE.sub("", line)
        if not line:
            continue
        label = LABEL_LINE.match(line)
        line_kind = _label_kind(label.group(1)) if label else None
        if label and line_kind:
            kind = line_kind
            if kind == "title":
                title = title or _strip_quotes(label.group(2))
            elif kind != "ignore":
                _route(kind, label.group(2), current)
                last_kind = kind
            continue
        # An unlabeled line: continue the previous labeled field when the script
        # uses labels, otherwise it is narration.
        if has_labels and last_kind in ("visual", "text", "sfx", "motion"):
            _route(last_kind, line, current)
        else:
            _route("narration", line, current)
    flush()
    return title, _drafts_to_scenes(drafts, split_long=True)


def _scene_from_dict(index: int, data: Dict[str, Any]) -> Scene:
    def pick(*keys: str) -> str:
        for key in keys:
            value = data.get(key)
            if isinstance(value, dict):
                value = value.get("text")
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    sfx = data.get("sfx") or []
    if isinstance(sfx, str):
        sfx = [sfx]
    draft = _Draft()
    narration = _split_directions(
        pick("narration", "voice_over", "voiceover", "text", "vo", "script"), draft
    )
    visual = pick("visual_prompt", "image_prompt", "imagePrompt", "visual", "visuals")
    raw_clock = data.get("clock")
    if isinstance(raw_clock, int) and not isinstance(raw_clock, bool):
        clock = str(raw_clock)
    else:
        clock = pick("clock") or " ".join(draft.clock)
    raw_sweep = pick("sweep")
    sweep_val = ("" if raw_sweep.lower() in ("off", "no", "none") else raw_sweep) or draft.sweep
    raw_underline = pick("underline")
    underline_val = (
        "" if raw_underline.lower() in ("off", "no", "none") else raw_underline
    ) or draft.underline
    return Scene(
        id=int(data.get("id") or index + 1),
        narration=narration,
        visual_prompt=visual or " ".join(draft.visual),
        motion_prompt=pick("motion_prompt", "motion"),
        on_screen_text=pick("on_screen_text", "caption"),
        sfx=list(sfx) + draft.sfx,
        big_text=pick("big_text"),
        score=pick("score") or " ".join(draft.score),
        clock=clock,
        confetti=pick("confetti"),
        haze=pick("haze"),
        sweep=sweep_val,
        underline=underline_val,
        pause=pause_seconds(str(data["pause"])) if data.get("pause") else draft.pause,
    )


def _parse_json(data: Any) -> tuple[str, List[Scene], Dict[str, Any]]:
    if isinstance(data, list):
        data = {"scenes": data}
    if not isinstance(data, dict) or not isinstance(data.get("scenes"), list):
        raise ValueError("JSON script needs a 'scenes' list")
    scenes = [_scene_from_dict(i, s) for i, s in enumerate(data["scenes"]) if isinstance(s, dict)]
    for i, scene in enumerate(scenes, start=1):
        scene.id = i
    extra = {k: data[k] for k in ("style", "aspect_ratio") if data.get(k)}
    return str(data.get("title") or data.get("project_name") or ""), scenes, extra


def parse_script(raw: str, title: str = "", aspect_ratio: str = "9:16") -> VideoPlan:
    """Parse any supported script format into a ``VideoPlan``."""
    raw = raw.strip()
    if not raw:
        raise ValueError("script is empty")
    extra: Dict[str, Any] = {}
    parsed_title = ""
    scenes: List[Scene]
    if raw[0] in "[{":
        try:
            parsed_title, scenes, extra = _parse_json(json.loads(raw))
        except json.JSONDecodeError:
            parsed_title, scenes = _parse_text(raw)
    else:
        parsed_title, scenes = _parse_text(raw)
    if not scenes:
        raise ValueError("no spoken narration found in the script")
    final_title = title or parsed_title or _guess_title(scenes)
    return VideoPlan(
        title=final_title,
        aspect_ratio=extra.get("aspect_ratio", aspect_ratio),
        style=extra.get("style", ""),
        scenes=scenes,
    )


def _guess_title(scenes: List[Scene]) -> str:
    first = split_sentences(scenes[0].narration)[0]
    words = first.split()
    return " ".join(words[:8]).rstrip(".,!?") or "Untitled video"
