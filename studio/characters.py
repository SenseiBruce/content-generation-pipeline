"""3D characters for scenes: a person who runs, shoots, saves, talks or celebrates.

The people are Quaternius' Universal Base Characters (free, CC0), dressed and moved by
the page in ``studio/stage/``, which this module films in a browser on this computer.
Nothing is sent anywhere and it costs nothing, so a scene with characters needs no
image or motion provider.

A scene has characters when it has a ``stage`` in ``plan.json``:

    "stage": {"set": "pitch", "shot": "auto",
              "cast": [{"move": "kick", "kit": "argentina", "number": 10}]}

``make_video.py --characters all`` writes one for every scene, reading the move, the kit
and the place from the narration; edit it in the plan afterwards. ``studio/stage/
wardrobe.json`` lists every kit, look, move and place. With ``"set": "picture"`` (or when
the scene has your own picture) the scene's picture is the background.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import mimetypes
import os
import re
import subprocess
import threading
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from studio.media import MediaError, ffmpeg_bin, short_hash

HERE = Path(__file__).resolve().parent / "stage"
ORIGIN = "http://stage.invalid"  # never looked up: every request is answered from HERE
FPS = 30
PROVIDER = "characters"
INSTALL = (
    "characters are drawn in a browser on this computer: "
    "pip install -r requirements-characters.txt, and have Google Chrome installed "
    "(or run: playwright install chromium)"
)
# One browser at a time. Each uses every core (or the graphics card) by itself.
_ONE = threading.Lock()


class StageError(ValueError):
    """A scene's characters can't be drawn as written."""


@lru_cache(maxsize=1)
def wardrobe() -> Dict[str, Any]:
    return json.loads((HERE / "wardrobe.json").read_text(encoding="utf-8"))


# ── What a scene says ────────────────────────────────────────────────────


def _one_of(what: str, value: str, allowed: Iterable[str]) -> str:
    if value not in allowed:
        raise ValueError(f"no {what} '{value}'; choose {', '.join(allowed)}")
    return value


class Person(BaseModel):
    """One character. Everything has a default, so ``{"move": "run"}`` is enough."""

    model_config = ConfigDict(extra="forbid")

    move: str = "stand"
    body: str = "man"
    kit: str = "casual"
    number: Optional[int] = Field(default=None, ge=0, le=99)
    skin: str = "medium"
    hair: str = ""  # empty = the usual one for this body
    hair_colour: str = "brown"
    beard: bool = False
    # Degrees: 0 = facing the camera, 90 = the right, 180 = away. None = what suits the move.
    face: Optional[float] = None
    # Where they stand, in metres to the right and towards the camera. None = in a row.
    x: Optional[float] = Field(default=None, ge=-10, le=10)
    z: Optional[float] = Field(default=None, ge=-15, le=5)

    @model_validator(mode="after")
    def known(self) -> "Person":
        w = wardrobe()
        _one_of("body", self.body, w["hair"])
        _one_of("move", self.move, w["moves"])
        _one_of("kit", self.kit, w["kits"])
        _one_of("skin", self.skin, w["skins"])
        _one_of("hair colour", self.hair_colour, w["hair_colours"])
        if self.hair:
            _one_of(f"hair for a {self.body}", self.hair, w["hair"][self.body])
        return self


class Stage(BaseModel):
    """The characters in a scene, where they are and how they are filmed."""

    model_config = ConfigDict(extra="forbid")

    cast: List[Person] = Field(min_length=1, max_length=6)
    set: str = "studio"
    shot: str = "auto"
    colour: str = Field(default="#3d6fb5", pattern=r"^#[0-9a-fA-F]{6}$")  # of the studio

    @model_validator(mode="after")
    def known(self) -> "Stage":
        _one_of("set", self.set, wardrobe()["sets"])
        _one_of("shot", self.shot, wardrobe()["shots"])
        return self


def _spec(stage: Stage, length: float, backdrop: Optional[Path]) -> Dict[str, Any]:
    """Everything the page needs, with every default filled in."""
    w = wardrobe()
    cast = []
    for person in stage.cast:
        row = person.model_dump()
        row["hair"] = person.hair or w["hair"][person.body][0]
        row["face"] = w["moves"][person.move].get("face", 0) if person.face is None else person.face
        cast.append(row)
    shot = w["moves"][stage.cast[0].move]["shot"] if stage.shot == "auto" else stage.shot
    if stage.shot == "auto" and len(cast) > 1 and shot in ("medium", "close"):
        shot = "full"
    picture = backdrop is not None
    if stage.set == "picture" and not picture:
        raise StageError("a stage on a picture needs the scene's picture")
    return {
        "cast": cast,
        "set": "picture" if picture else stage.set,
        "shot": shot,
        "colour": stage.colour,
        "length": round(length, 3),
        "picture": "/backdrop" if picture else "",
    }


# ── Choosing from the narration ──────────────────────────────────────────

TEAMS = {
    "argentina": ("argentina", "argentine", "argentinian", "messi", "maradona", "albiceleste"),
    "egypt": ("egypt", "egyptian", "salah"),
    "france": ("france", "french", "mbappe", "mbappé"),
    "brazil": ("brazil", "brazilian", "neymar", "pele", "pelé"),
    "england": ("england", "english"),
    "spain": ("spain", "spanish"),
    "germany": ("germany", "german"),
    "netherlands": ("netherlands", "dutch"),
    "portugal": ("portugal", "portuguese", "ronaldo"),
    "croatia": ("croatia", "croatian", "modric"),
}
FOOTBALL = (
    "football footballer soccer goal goalkeeper keeper penalty penalties pitch stadium match "
    "striker midfield midfielder defender kickoff messi maradona final whistle referee"
).split()
# These say something only next to football: "a shot at a better job" is not a kick.
ON_THE_PITCH = ("kick", "save", "dribble", "skypoint")


def _words(text: str) -> List[str]:
    return re.findall(r"[^\W\d_]+", text.lower())


def _pick_move(words: List[str], football: bool, last: str) -> str:
    moves = wardrobe()["moves"]
    score = {
        name: sum(words.count(w) for w in move["words"])
        for name, move in moves.items()
        if football or name not in ON_THE_PITCH
    }
    best = max(score, key=lambda name: score[name])
    if score[best]:
        return best
    # Nothing to go on: talk, and not twice in a row.
    return "stand" if last == "talk" else "talk"


def cast_scenes(scenes: List[Any], title: str = "", only: Optional[Iterable[int]] = None) -> int:
    """Write a stage for scenes that have none. Returns how many were written."""
    wanted = None if only is None else set(only)
    story = _words(" ".join([title] + [s.narration for s in scenes]))
    football = any(w in story for w in FOOTBALL)

    def team(words: List[str]) -> str:
        found = {kit: sum(words.count(n) for n in names) for kit, names in TEAMS.items()}
        best = max(found, key=lambda kit: found[kit])
        return best if found[best] else ""

    main = team(story) if football else ""
    count, last = 0, ""
    for scene in scenes:
        if scene.stage or (wanted is not None and scene.id not in wanted):
            last = scene.stage.cast[0].move if scene.stage else last
            continue
        words = _words(scene.narration)
        move = _pick_move(words, football, last)
        kit = "keeper" if move == "save" else (team(words) or main or "red") if football else ""
        number = (1 if move == "save" else 10) if football else None
        # Without a story that needs a team, one person in everyday clothes tells it.
        person = Person(move=move, kit=kit or "casual", number=number)
        scene.stage = Stage(cast=[person], set="pitch" if football else "studio")
        count, last = count + 1, move
    return count


def apply(plan: Any, choice: str) -> Any:
    """The plan with ``--characters all``, ``2,5`` or ``off`` done."""
    plan = plan.model_copy(deep=True)
    if choice == "off":
        for scene in plan.scenes:
            scene.stage = None
        return plan
    only: Optional[List[int]] = None
    if choice != "all":
        try:
            only = sorted({int(part) for part in choice.split(",") if part.strip()})
        except ValueError as exc:
            raise StageError(
                f"--characters takes all, off, or scene numbers such as 2,5; got '{choice}'"
            ) from exc
        ids = [s.id for s in plan.scenes]
        missing = [i for i in only if i not in ids]
        if missing or not only:
            raise StageError(f"no scene {missing[0] if missing else choice}; this video has {ids}")
    cast_scenes(plan.scenes, plan.title, only)
    return plan


def carry_over(old: Any, new: Any) -> None:
    """Keep the characters of scenes whose words are the same in a new plan."""
    for had in (s for s in old.scenes if s.stage):
        for scene in new.scenes:
            if scene.narration == had.narration and not scene.stage:
                scene.stage = had.stage.model_copy(deep=True)
                break


def on_picture(scene: Any) -> bool:
    """The characters stand in front of the scene's own or AI picture."""
    return bool(scene.stage) and (scene.stage.set == "picture" or bool(scene.own_picture))


def instead_of_picture(scene: Any) -> bool:
    """The characters and their set are the whole picture: no provider draws one."""
    return bool(scene.stage) and not on_picture(scene)


def refuse_redo(plan: Any, scenes: Iterable[int], part: str) -> None:
    """The same stage always gives the same film, so there is no other take to make."""
    for scene in plan.scenes:
        if scene.id not in set(scenes) or not scene.stage or part == "all":
            continue
        if part == "motion" or instead_of_picture(scene):
            raise StageError(
                f"scene {scene.id} has 3D characters, which come out the same every time. Change "
                f"its stage in plan.json (move, kit, shot), or use --characters off"
            )


# ── Filming ──────────────────────────────────────────────────────────────


def check(plan: Any) -> None:
    """Characters can be drawn here. Called before anything is paid for."""
    if any(s.stage for s in plan.scenes):
        try:
            import playwright.sync_api  # noqa: F401
        except ImportError as exc:
            raise MediaError(INSTALL) from exc
        with _ONE, _browser():
            pass


@contextmanager
def _browser() -> Iterator[Any]:
    """Installed Chrome, else Playwright's own Chromium. ``STUDIO_BROWSER`` names another."""
    from playwright.sync_api import Error, sync_playwright

    # Without a graphics card Chrome draws WebGL on the processor, if it is told it may.
    args = ["--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]
    chosen = os.getenv("STUDIO_BROWSER", "").strip()
    tries: List[Dict[str, Any]] = [{"channel": "chrome"}, {}]
    if chosen:
        tries = [{"executable_path": os.path.expanduser(chosen)}]
    with sync_playwright() as p:
        failed: Optional[Error] = None
        for how in tries:
            try:
                browser = p.chromium.launch(args=args, **how)
                break
            except Error as exc:
                failed = exc
        else:
            raise MediaError(f"no browser started ({str(failed).splitlines()[0]}); {INSTALL}")
        try:
            yield browser
        finally:
            browser.close()


@contextmanager
def _open(spec: Dict[str, Any], size: Tuple[int, int], backdrop: Optional[Path]) -> Iterator[Any]:
    """The page with the scene built, ready to be drawn at any moment."""
    from playwright.sync_api import Error

    def answer(route: Any) -> None:
        url = urlsplit(route.request.url)
        file = (HERE / unquote(url.path).lstrip("/")).resolve()
        if url.path == "/backdrop" and backdrop is not None:
            file = backdrop
        elif not file.is_relative_to(HERE) or not file.is_file():
            route.abort()
            return
        kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        if file.suffix == ".js":
            kind = "text/javascript"  # some computers' type tables get this wrong
        route.fulfill(body=file.read_bytes(), content_type=kind)

    with _ONE, _browser() as browser:
        try:
            page = browser.new_page()
            page.route("**/*", answer)
            page.goto(f"{ORIGIN}/stage.html")
            page.wait_for_function("window.stage")
            page.evaluate(
                "([spec, w, h]) => window.stage.load(spec, w, h)",
                [{**spec, "wardrobe": wardrobe()}, *size],
            )
            yield page
        except Error as exc:
            raise MediaError(f"drawing the characters failed: {str(exc).splitlines()[0]}") from exc


def _shoot(page: Any, seconds: float) -> bytes:
    return base64.b64decode(page.evaluate("t => window.stage.shoot(t)", seconds))


@lru_cache(maxsize=1)
def _version() -> str:
    """Changes with the page and its models, so an old clip isn't reused after an update."""
    h = hashlib.sha256()
    for file in sorted(p for p in HERE.rglob("*") if p.is_file()):
        h.update(file.name.encode() + file.read_bytes())
    return h.hexdigest()[:10]


def _name(kind: str, scene: Any, spec: Dict[str, Any], *more: object) -> str:
    key = short_hash(_version(), json.dumps(spec, sort_keys=True), *more)
    return f"{kind}_{scene.id:02d}_{key}"


# The moment that shows best what a move is, for the picture of a scene.
MOMENTS = {
    "kick": 1.36,
    "save": 1.0,
    "celebrate": 2.0,
    "run": 0.42,
    "dribble": 0.42,
    "fall": 0.95,
    "kneel": 2.4,
}


def still(scene: Any, size: Tuple[int, int], assets: Path) -> Path:
    """The picture of a scene whose characters bring their own set."""
    spec = _spec(scene.stage, 4.0, None)
    out = assets / (_name("image", scene, spec, *size) + ".jpg")
    if not out.exists():
        with _open(spec, size, None) as page:
            data = _shoot(page, MOMENTS.get(scene.stage.cast[0].move, 1.5))
        out.write_bytes(data)
    return out


def clip(
    scene: Any, length: float, size: Tuple[int, int], assets: Path, picture: Optional[Path]
) -> Path:
    """The scene as a silent clip, exactly as long as its narration needs."""
    backdrop = picture if on_picture(scene) else None
    spec = _spec(scene.stage, length, backdrop)
    seen = hashlib.sha256(backdrop.read_bytes()).hexdigest() if backdrop else ""
    out = assets / (_name("motion", scene, spec, seen, *size) + ".mp4")
    if out.exists():
        return out
    frames = math.ceil(length * FPS) + 1
    part = out.with_name("part_" + out.name)
    cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "image2pipe"]
    cmd += ["-c:v", "mjpeg", "-framerate", str(FPS), "-i", "-", "-c:v", "libx264"]
    cmd += ["-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p", "-an", str(part)]
    try:
        with _open(spec, size, backdrop) as page:
            film = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
            assert film.stdin is not None
            try:
                for n in range(frames):
                    film.stdin.write(_shoot(page, n / FPS))
                film.stdin.close()
            except BrokenPipeError:
                pass  # ffmpeg stopped; its exit code says so below
            except BaseException:
                film.kill()
                raise
            finally:
                code = film.wait()
        if code:
            raise MediaError(f"ffmpeg could not write the characters of scene {scene.id}")
        part.replace(out)
    finally:
        part.unlink(missing_ok=True)
    return out
