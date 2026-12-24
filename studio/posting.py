"""Words to post a finished video with (``make_video.py --posting-kit <folder>``).

Writes ``posting.md`` next to the video: titles, a caption and hashtags for each
language, and what to check before it goes up. With ``OPENROUTER_API_KEY`` one
LLM call writes the words from the narration; without it, they are taken from
the script as it stands. Nothing is ever posted.

The model may only use what the script says. A number in its text that the script
never mentions is listed as a thing to check, because that is how a made-up fact
usually shows.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List

from pydantic import BaseModel, Field, ValidationError

from pipeline import http_client
from pipeline.logger import get_logger
from pipeline.youtube_meta import clean_title
from studio.director import OPENROUTER_URL
from studio.media import MediaError
from studio.models import VideoPlan

log = get_logger("studio")

LANGUAGES = {
    "en": "English",
    "hi": "Hindi",
    "hinglish": "Hinglish (Hindi in Latin letters)",
    "es": "Spanish",
    "bn": "Bengali",
    "mr": "Marathi",
    "ta": "Tamil",
    "te": "Telugu",
}
DEFAULT_LANGUAGES = "en,hi"
FILE_NAME = "posting.md"
MAX_HASHTAGS = 5
SHORTS_SECONDS = 180  # longer is an ordinary YouTube video
CLAIM_SECONDS = 60  # over this, YouTube blocks a Short with a copyright claim
DRAWN = {"placeholder", "characters"}  # picture makers that never look like a photo

SYSTEM_PROMPT = """You write the words that go with a short narrated video on Instagram and YouTube.
You receive the title, the narration and a list of languages. Return ONLY a JSON object:
{"posts": [
  {"language": "<code as given>", "titles": ["..."], "caption": "...", "hashtags": ["#..."]}
]}
Rules:
- One entry per language, in the order given, as a native speaker would say it,
  not translated word for word.
- titles: exactly 3, best first, under 70 characters, curious but honest.
- caption: 2 to 4 short lines. The first line must work alone.
  End with one real question to the viewer.
- hashtags: 3 to 5, specific to the story.
- Use only facts in the narration. Never add a name, number, date, score or quote that is not there.
- No emoji, no "link in bio", no "wait for it"."""


class Post(BaseModel):
    """What to paste for one language."""

    language: str
    titles: List[str] = Field(min_length=1)
    caption: str = ""
    hashtags: List[str] = Field(default_factory=list)


def parse_languages(value: str) -> List[str]:
    codes = list(dict.fromkeys(c.strip().lower() for c in value.split(",") if c.strip()))
    unknown = [c for c in codes if c not in LANGUAGES]
    if unknown or not codes:
        raise ValueError(
            f"unknown language {', '.join(unknown) or '(none given)'}; "
            f"choose from {', '.join(LANGUAGES)}"
        )
    return codes


def make(folder: Path, languages: str = "", use_llm: bool = True) -> Path:
    """Write ``posting.md`` for the finished video in ``folder``."""
    folder = folder.resolve()
    try:
        plan = VideoPlan.model_validate_json((folder / "plan.json").read_text(encoding="utf-8"))
        timeline = json.loads((folder / "timeline.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MediaError(f"there is no finished video in {folder}") from exc
    codes = parse_languages(languages or os.getenv("STUDIO_POST_LANGUAGES") or DEFAULT_LANGUAGES)
    # The words that were spoken, which may differ from a plan edited since.
    spoken = [str(s.get("narration", "")) for s in timeline.get("scenes", [])]
    posts: List[Post] = []
    if use_llm and os.getenv("OPENROUTER_API_KEY"):
        try:
            posts = _written(plan.title, spoken, codes)
        except Exception as exc:  # noqa: BLE001 - the script's own words still do
            log.warning("Posting kit LLM failed (%s); using the script's own words.", exc)
    from_llm = bool(posts)
    if not posts:
        posts = [_from_script(plan.title, spoken)]
    missing = [c for c in codes if c not in {p.language for p in posts}] if from_llm else codes
    out = folder / FILE_NAME
    checks = before_posting(timeline, posts, " ".join([plan.title, *spoken]))
    out.write_text(_page(plan.title, posts, checks, missing, from_llm), encoding="utf-8")
    return out


def _written(title: str, spoken: List[str], codes: List[str]) -> List[Post]:
    model = os.getenv("STUDIO_DIRECTOR_MODEL") or os.getenv("OPENROUTER_MODEL") or "openai/gpt-4o"
    ask = {
        "title": title,
        "narration": spoken,
        "languages": [{"code": c, "name": LANGUAGES[c]} for c in codes],
    }
    resp = http_client.post(
        OPENROUTER_URL,
        headers={
            "Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(ask, ensure_ascii=False)},
            ],
            "temperature": 0.7,
            "response_format": {"type": "json_object"},
        },
        timeout=120,
    )
    resp.raise_for_status()
    match = re.search(r"\{.*\}", resp.json()["choices"][0]["message"]["content"], re.DOTALL)
    if not match:
        raise ValueError("the model returned no JSON")
    found: Dict[str, Post] = {}
    for item in json.loads(match.group(0)).get("posts") or []:
        try:
            post = Post.model_validate(item)
        except ValidationError:
            continue
        code = post.language.strip().lower()
        titles = [clean_title(t) for t in post.titles if t.strip()][:3]
        if code in codes and titles:
            found[code] = Post(
                language=code,
                titles=titles,
                caption=post.caption.strip(),
                hashtags=_hashtags(post.hashtags),
            )
    if not found:
        raise ValueError("the model wrote nothing usable")
    return [found[c] for c in codes if c in found]


def _hashtags(raw: List[str]) -> List[str]:
    tags: Dict[str, str] = {}
    for item in raw:
        # Letters, marks (Hindi vowel signs are marks) and digits; anything else ends a hashtag.
        word = "".join(c for c in item if c == "_" or unicodedata.category(c)[0] in "LMN")
        if word and not word.isdigit():
            tags.setdefault(word.lower(), f"#{word}")
    return list(tags.values())[:MAX_HASHTAGS]


def _from_script(title: str, spoken: List[str]) -> Post:
    """The title as it is, and the opening and closing lines as the caption."""
    lines = list(dict.fromkeys(s for s in (spoken[:1] + spoken[-1:]) if s))
    return Post(language="", titles=[clean_title(title)], caption="\n".join(lines))


def _numbers(text: str) -> List[str]:
    """Numbers as plain digits, so 1,200 and १२०० are both 1200."""
    found = re.findall(r"\d+(?:[.,]\d+)*", text)
    return ["".join(str(unicodedata.digit(c)) for c in n if c.isdigit()) for n in found]


def before_posting(timeline: Dict[str, Any], posts: List[Post], script: str) -> List[str]:
    """What a person should look at first, most important at the top."""
    checks: List[str] = []
    known = set(_numbers(script))
    for post in posts:
        text = " ".join([*post.titles, post.caption])
        new = [n for n in dict.fromkeys(_numbers(text)) if n not in known]
        if new:
            name = LANGUAGES.get(post.language, "The text")
            checks.append(
                f"{name} uses {', '.join(new)}, which the script does not write in digits. "
                "Check it is true."
            )
    stand_ins = timeline.get("stand_ins") or []
    if stand_ins:
        scenes = ", ".join(str(n) for n in sorted({s["scene"] for s in stand_ins}))
        checks.append(f"A fallback made part of scene {scenes}. Watch it before you post.")
    if str((timeline.get("providers") or {}).get("images", "")) not in DRAWN:
        checks.append(
            "The pictures are made with AI. If any looks like a real photo, turn on the AI label "
            "on Instagram and answer yes to the AI question on YouTube."
        )
    seconds = float(timeline.get("duration") or 0)
    if seconds > SHORTS_SECONDS:
        checks.append(
            f"It runs {seconds:.0f} s. Over {SHORTS_SECONDS} s, YouTube shows it as an ordinary "
            "video, not a Short."
        )
    elif seconds > CLAIM_SECONDS:
        checks.append(
            f"It runs {seconds:.0f} s. YouTube blocks a Short over {CLAIM_SECONDS} s that gets a "
            "copyright claim, so do not add a famous song there."
        )
    music = timeline.get("music")
    if music:
        checks.append(f"Music in the video: {music['file']}. Post only if you may use it.")
    return checks


def _page(
    title: str, posts: List[Post], checks: List[str], missing: List[str], from_llm: bool
) -> str:
    out = [f"# Posting kit: {title}", "", "A draft. Nothing has been posted.", ""]
    if checks:
        out += ["## Check first", "", *(f"- [ ] {c}" for c in checks), ""]
    for post in posts:
        out += [f"## {LANGUAGES.get(post.language, 'From the script')}", "", "Titles, best first:"]
        out += ["", *(f"{i}. {t}" for i, t in enumerate(post.titles, 1)), ""]
        words = "\n\n".join(p for p in (post.caption, " ".join(post.hashtags)) if p)
        if words:
            out += ["Caption:", "", "```text", words.replace("```", "'''"), "```", ""]
    if missing:
        names = ", ".join(LANGUAGES[c] for c in missing)
        why = (
            "the model left it out; run the command again"
            if from_llm
            else "written captions need OPENROUTER_API_KEY and a working connection"
        )
        out += [f"Not written: {names} ({why}).", ""]
    return "\n".join(out)
