"""Pick the next topic for a channel: a live trend with a real angle, else the next concept.

video-studio scraped Google Trends (US) and forced every trend into an NLP lesson.
Here the model is asked to *decline* a trend that has no honest psychology angle,
and the channel's own concept list is the fallback, so it never runs dry. Topics
already made are remembered in ``data/channels/<key>/state.json``.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from channels import llm
from channels.base import Channel
from pipeline import http_client

log = logging.getLogger(__name__)

TRENDS_RSS = "https://trends.google.com/trending/rss?geo={geo}"
TRENDS_TIMEOUT = 10  # seconds; a slow feed must not hold up the fallback

PICK_PROMPT = """You choose the next video for a short-form channel.
Channel: {name}. Niche: {niche}. Audience: {audience}.
You get today's trending searches and the channel's own concept list.
Pick ONE trend only if it has a genuine, non-exploitative link to a concept
(no tragedies, deaths, crimes, elections, medical news or real people's private lives).
Otherwise pick the first unused concept and set "trend" to null.
Answer as JSON: {{"trend": string|null, "concept": string, "angle": string}}
where "angle" is one sentence on what the viewer will learn."""


@dataclass
class Topic:
    concept: str
    trend: Optional[str] = None
    angle: str = ""

    @property
    def label(self) -> str:
        return f"{self.concept} ({self.trend})" if self.trend else self.concept


def fetch_trends(geo: str, limit: int = 15) -> List[str]:
    """Today's trending searches for a country. Empty list when offline."""
    try:
        import feedparser
    except ImportError:  # pragma: no cover - listed in requirements
        return []
    try:
        resp = http_client.get(TRENDS_RSS.format(geo=geo), timeout=TRENDS_TIMEOUT)
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)
    except Exception as exc:  # noqa: BLE001 - network or parse errors
        log.warning("Could not read Google Trends: %s", exc)
        return []
    titles = [str(e.get("title", "")).strip() for e in getattr(feed, "entries", [])]
    return [t for t in titles if t][:limit]


def load_state(channel: Channel) -> Dict[str, Any]:
    path = channel.data_dir / "state.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("used", [])
                return data
        except json.JSONDecodeError:
            log.warning("Ignoring unreadable %s", path)
    return {"used": []}


def record_used(channel: Channel, topic: Topic, video: str = "") -> None:
    state = load_state(channel)
    state["used"].append(
        {**asdict(topic), "video": video, "at": datetime.now(timezone.utc).isoformat()}
    )
    channel.data_dir.mkdir(parents=True, exist_ok=True)
    (channel.data_dir / "state.json").write_text(json.dumps(state, indent=2), encoding="utf-8")


def unused_concepts(channel: Channel) -> List[str]:
    used = {str(u.get("concept", "")).lower() for u in load_state(channel)["used"]}
    fresh = [c for c in channel.topics if c.lower() not in used]
    return fresh or list(channel.topics)  # every concept used: start the cycle again


def pick(channel: Channel, use_llm: bool = True, trends: Optional[List[str]] = None) -> Topic:
    """Choose the next topic. Never raises; falls back to the next unused concept."""
    concepts = unused_concepts(channel)
    if not concepts:
        raise ValueError(f"channel {channel.key} has no topics")
    fallback = Topic(concept=concepts[0])
    if not (use_llm and llm.available()):
        return fallback
    if trends is None:
        trends = fetch_trends(channel.trends_geo)
    try:
        answer = llm.ask_json(
            PICK_PROMPT.format(name=channel.name, niche=channel.niche, audience=channel.audience),
            json.dumps({"trends": trends, "unused_concepts": concepts[:40]}),
            temperature=0.4,
        )
    except Exception as exc:  # noqa: BLE001 - any LLM failure falls back
        log.warning("Topic picker failed (%s); using %s", exc, fallback.concept)
        return fallback
    concept = str(answer.get("concept") or "").strip() or fallback.concept
    trend = answer.get("trend")
    trend = str(trend).strip() if trend and str(trend).strip() in trends else None
    return Topic(concept=concept, trend=trend, angle=str(answer.get("angle") or "").strip())
