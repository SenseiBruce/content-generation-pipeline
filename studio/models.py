"""Data models for the script-to-video studio.

A ``VideoPlan`` is the editable middle step between a raw script and a video:
the parser writes it to ``plan.json`` and every later stage reads from it, so a
person can tweak narration, prompts or motion before rendering.
"""

from __future__ import annotations

import re
from typing import Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator

from studio.characters import Stage

AspectRatio = Literal["9:16", "16:9", "1:1"]

RESOLUTIONS: dict[str, Tuple[int, int]] = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
}


def slugify(value: str, max_len: int = 48) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value).strip("-").lower()
    return (slug or "video")[:max_len].rstrip("-") or "video"


MAX_PAUSE = 8.0


class Scene(BaseModel):
    """One visual beat of the video: what is said and what is shown."""

    model_config = ConfigDict(extra="allow")

    id: int
    narration: str
    visual_prompt: str = ""
    motion_prompt: str = ""
    on_screen_text: str = ""
    sfx: List[str] = Field(default_factory=list)
    # Huge type for a year, a score or a count; with --animate layers it sits behind the person.
    big_text: str = ""
    # The score bar from this scene on; "off" takes it down.
    score: str = ""
    # The match clock from this scene on; "off" takes it down.
    clock: str = ""
    # "on", or colours, for confetti falling through this scene.
    confetti: str = ""
    # "on", or colours, for haze drifting over this scene's picture.
    haze: str = ""
    # "on", or a colour, for a light sweep gliding over this scene's picture.
    sweep: str = ""
    # "on", or a colour, for a chalk underline under this scene's big type.
    underline: str = ""
    # Seconds of picture with no voice and no captions before this scene's line.
    pause: float = Field(default=0.0, ge=0, le=MAX_PAUSE)
    # A picture you supplied: its file name in the assets folder. Empty = AI picture.
    own_picture: str = ""
    # 3D characters in this scene (studio/characters.py). None = a picture, as before.
    stage: Optional[Stage] = None

    @field_validator("narration")
    @classmethod
    def narration_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("scene narration is empty")
        return value.strip()


class VideoPlan(BaseModel):
    """The whole video, scene by scene."""

    model_config = ConfigDict(extra="allow")

    title: str = "Untitled video"
    style: str = ""
    aspect_ratio: AspectRatio = "9:16"
    scenes: List[Scene] = Field(min_length=1)
    # Which script and options this plan was made from; lets a second run reuse it.
    script_key: str = ""
    # A name from captions.LOOKS. Empty = STUDIO_CAPTION_LOOK, else today's default.
    caption_look: str = ""
    # "painted" adds a vignette and film grain to every scene. Empty = none.
    finish: str = ""

    @property
    def slug(self) -> str:
        return slugify(self.title)

    @property
    def resolution(self) -> Tuple[int, int]:
        return RESOLUTIONS[self.aspect_ratio]


class WordTiming(BaseModel):
    """A spoken word and where it falls, in seconds from the start of its clip."""

    text: str
    start: float
    end: float


class SceneAudio(BaseModel):
    path: str
    duration: float
    words: List[WordTiming] = Field(default_factory=list)


class SceneTiming(BaseModel):
    """Where a scene sits on the final timeline. Exported for manual SFX work."""

    id: int
    start: float
    end: float
    voice_start: float = 0.0  # later than ``start`` when the scene opens with a pause
    narration: str
    visual: str
    sfx: List[str] = Field(default_factory=list)
    visual_path: Optional[str] = None
    # Names in the assets folder: voice, image and (with AI motion) motion.
    assets: Dict[str, str] = Field(default_factory=dict)
