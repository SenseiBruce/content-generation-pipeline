"""
Turn a TradeMind "Copy Market Pulse" markdown file into a finance story.

The pulse replaces the RSS fetch and ranking stages for one run, and every video
made from it carries an advice disclaimer in its description.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from pathlib import Path

DISCLAIMER = "Educational only, not investment advice."
SOURCE_NAME = "TradeMind Market Pulse"
MAX_CONTEXT_CHARS = 4000


def _headline(markdown: str) -> str:
    """First line that says something: not a heading such as '## Market Pulse'."""
    for line in markdown.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)  # [text](url) -> text
        line = re.sub(r"^([-*+>]|\d+\.)\s+", "", line)
        line = line.replace("**", "").replace("__", "").strip()
        if line:
            return line[:120].rstrip()
    return ""


def load_pulse(path: str | Path) -> dict:
    """Read a pulse file into a story dict. Raises ValueError if it has no text."""
    markdown = Path(path).read_text(encoding="utf-8").strip()
    title = _headline(markdown)
    if not title:
        raise ValueError(f"No Market Pulse text found in {path}")
    link = re.search(r"https?://[^\s)>\]]+", markdown)
    return {
        "hash": hashlib.md5(markdown.encode("utf-8")).hexdigest(),
        "title": title,
        "link": link.group() if link else "",
        "source": SOURCE_NAME,
        "context": markdown[:MAX_CONTEXT_CHARS],
        "priority_score": 100,
        "fetched_at": datetime.now().isoformat(),
    }


def add_disclaimer(script: dict) -> None:
    """Append the advice disclaimer to the upload description, once."""
    description = str(script.get("description") or "#Shorts #Finance #India")
    if DISCLAIMER not in description:
        script["description"] = f"{description}\n\n{DISCLAIMER}"
