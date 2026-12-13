"""What makes a channel different: audience, topics, look, voice and metadata."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Channel:
    key: str
    name: str
    audience: str
    niche: str
    trends_geo: str
    style: str
    script_brief: str
    voices: Dict[str, str] = field(default_factory=dict)
    tags: Tuple[str, ...] = ()
    topics: Tuple[str, ...] = ()
    # Suggested publish times in the audience's time zone, for the upload step.
    timezone: str = "UTC"
    publish_slots: Tuple[str, ...] = ()
    aspect_ratio: str = "9:16"

    @property
    def display_name(self) -> str:
        return os.getenv(f"{self.key.upper()}_CHANNEL_NAME", self.name)

    @property
    def data_dir(self) -> Path:
        return ROOT / "data" / "channels" / self.key

    @property
    def token_file(self) -> Path:
        """This channel's own YouTube login, kept apart from the finance channel's."""
        override = os.getenv(f"{self.key.upper()}_YOUTUBE_TOKEN")
        return Path(override) if override else self.data_dir / "youtube_token.json"

    def voice_for(self, provider: str) -> str:
        return os.getenv(f"{self.key.upper()}_VOICE") or self.voices.get(provider, "")

    def hashtags(self, extra: List[str] | None = None, limit: int = 15) -> List[str]:
        seen: List[str] = []
        for tag in list(extra or []) + list(self.tags):
            clean = tag.strip().lstrip("#").replace(" ", "")
            if clean and clean.lower() not in (t.lower() for t in seen):
                seen.append(clean)
        return seen[:limit]
