"""Keep upload metadata inside YouTube's limits, so an upload isn't refused for it.

YouTube rejects the whole upload (``invalidTitle``, ``invalidDescription``,
``invalidTags``) when:

* the title is empty, longer than 100 characters, or contains ``<`` or ``>``
* the description is longer than 5,000 bytes or contains ``<`` or ``>``
* the tags add up to more than 500 characters, counted the way YouTube counts:
  each tag's length, plus 2 for the quotes around a tag with a space in it,
  plus 1 for each comma between tags

``clean_snippet`` fixes all of these before the request goes out and says what
it changed, so a script with a long tag list or an angle bracket in a quote
still uploads. It also warns when the title and description carry more than
15 hashtags, because YouTube then ignores all of them. A title is shortened at
a word boundary, a description at a line or word boundary, and tags are kept in
order until the budget runs out.
"""

from __future__ import annotations

import re
from typing import Iterable, List, Tuple

TITLE_LIMIT = 100
DESCRIPTION_BYTES = 5000
TAGS_BUDGET = 500
TAG_LIMIT = 100  # a single tag longer than this is never useful
HASHTAG_LIMIT = 15  # over this, YouTube ignores every hashtag in the video
_HASHTAG = re.compile(r"(?<!\w)#\w+")

_ANGLES = str.maketrans({"<": "‹", ">": "›"})


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space >= limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,.;:-") + "…"


def clean_title(title: object, fallback: str = "Untitled video") -> str:
    text = " ".join(str(title or "").translate(_ANGLES).split())
    return _shorten(text, TITLE_LIMIT) if text else fallback


def clean_description(description: object) -> str:
    text = str(description or "").translate(_ANGLES).replace("\r\n", "\n").strip()
    if len(text.encode("utf-8")) <= DESCRIPTION_BYTES:
        return text
    budget = DESCRIPTION_BYTES - len("…".encode("utf-8"))
    cut = text.encode("utf-8")[:budget].decode("utf-8", "ignore")
    for sep in ("\n", " "):
        at = cut.rfind(sep)
        if at >= len(cut) // 2:
            cut = cut[:at]
            break
    return cut.rstrip() + "…"


def tag_cost(tag: str) -> int:
    """Characters a tag uses from the 500 budget, before the comma."""
    return len(tag) + (2 if " " in tag else 0)


def clean_tags(tags: Iterable[object]) -> List[str]:
    out: List[str] = []
    seen = set()
    used = 0
    for raw in tags:
        tag = " ".join(str(raw or "").replace("<", "").replace(">", "").replace(",", " ").split())
        if not tag or len(tag) > TAG_LIMIT or tag.lower() in seen:
            continue
        cost = tag_cost(tag) + (1 if out else 0)
        if used + cost > TAGS_BUDGET:
            continue  # a shorter tag later may still fit
        out.append(tag)
        seen.add(tag.lower())
        used += cost
    return out


def tags_length(tags: Iterable[str]) -> int:
    tags = list(tags)
    return sum(tag_cost(t) for t in tags) + max(len(tags) - 1, 0)


def clean_snippet(
    title: object, description: object, tags: Iterable[object], fallback_title: str = ""
) -> Tuple[str, str, List[str], List[str]]:
    """Title, description and tags YouTube will accept, plus a note per change."""
    raw_tags = [t for t in tags if str(t or "").strip()]
    new_title = clean_title(title, fallback_title or "Untitled video")
    new_desc = clean_description(description)
    new_tags = clean_tags(raw_tags)
    notes: List[str] = []
    if new_title != " ".join(str(title or "").split()):
        notes.append(f"title adjusted to {len(new_title)} characters: {new_title!r}")
    if new_desc != str(description or "").replace("\r\n", "\n").strip():
        notes.append(f"description adjusted ({len(new_desc.encode('utf-8'))} bytes)")
    dropped = len(raw_tags) - len(new_tags)
    if dropped:
        notes.append(
            f"{dropped} tag(s) dropped (duplicates, too long, or over the "
            f"{TAGS_BUDGET}-character limit); {len(new_tags)} kept"
        )
    elif new_tags != [" ".join(str(t).split()) for t in raw_tags]:
        notes.append("tags tidied (commas or angle brackets removed)")
    if len(_HASHTAG.findall(f"{new_title} {new_desc}")) > HASHTAG_LIMIT:
        notes.append(
            f"more than {HASHTAG_LIMIT} hashtags in the title and description; "
            "YouTube ignores all of them then"
        )
    return new_title, new_desc, new_tags, notes
