"""Make chosen scenes again (``make_video.py --from-plan ... --redo 3``).

Assets are cached by their inputs, so an unchanged scene is never generated
twice. That also means a picture you don't like comes back on every render. A
redo sets the scene's current files aside in ``assets/old/<n>/`` so the next
render makes new ones, and every other scene is reused. Nothing is deleted, and
when the new take fails the old one goes back.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List

from studio import own_picture

# What to make again -> the files set aside. A clip is made from the picture, so
# a new picture always means a new clip.
PARTS: Dict[str, tuple[str, ...]] = {
    "picture": ("image", "motion"),
    "motion": ("motion",),
    "voice": ("voice",),
    "all": ("voice", "image", "motion"),
}


class RedoError(ValueError):
    """The redo that was asked for can't be done."""


def parse_scenes(text: str) -> List[int]:
    """``"3,5"`` -> ``[3, 5]``."""
    try:
        ids = sorted({int(part) for part in text.split(",") if part.strip()})
    except ValueError as exc:
        raise RedoError(f"--redo takes scene numbers such as 3 or 2,5, got '{text}'") from exc
    if not ids:
        raise RedoError("--redo needs at least one scene number")
    return ids


@dataclass
class Redo:
    assets: Path
    old: Path
    # scene id -> names of the files set aside
    moved: Dict[int, List[str]] = field(default_factory=dict)

    def put_back(self, scenes: Iterable[int]) -> None:
        """Return the old take of these scenes, over anything made since."""
        for scene in scenes:
            for name in self.moved.pop(scene, []):
                (self.old / name).replace(self.assets / name)
        if self.old.is_dir() and not any(self.old.iterdir()):
            self.old.rmdir()


def files_in_use(folder: Path) -> Dict[int, Dict[str, str]]:
    """Each scene's current files, from the last render and the last storyboard.

    Both count: a clip made from a picture has to go when that picture is redone,
    even if the redo comes from the storyboard. The newer record wins.
    """
    records = [folder / "timeline.json", folder / "storyboard.json"]
    found = sorted((r for r in records if r.exists()), key=lambda r: r.stat().st_mtime_ns)
    if not found:
        raise RedoError(f"nothing to redo: {folder} has no finished render or storyboard yet")
    rows: Dict[int, Dict[str, str]] = {}
    for record in found:
        for scene in json.loads(record.read_text(encoding="utf-8"))["scenes"]:
            rows.setdefault(scene["id"], {}).update(scene.get("assets") or {})
    return rows


def set_aside(folder: Path, assets: Path, scenes: Iterable[int], part: str) -> Redo:
    """Move the files now used for these scenes out of the cache."""
    rows = files_in_use(folder)
    names: Dict[int, List[str]] = {}
    for scene in scenes:
        if scene not in rows:
            raise RedoError(f"no scene {scene}; this video has scenes {sorted(rows)}")
        used = rows[scene]
        if not used:
            raise RedoError(
                "this video was rendered before --redo existed. Render it once more with "
                "--from-plan (finished scenes are reused), then --redo"
            )
        found = [used[kind] for kind in PARTS[part] if used.get(kind)]
        # A picture of yours can't be made again, so it is never set aside.
        found = [n for n in found if not n.startswith(own_picture.PREFIX)]
        # Each voice file has its word timings beside it.
        found += [Path(n).with_suffix(".json").name for n in found if n == used.get("voice")]
        names[scene] = [n for n in found if (assets / n).exists()]
        if part == "motion" and not used.get("motion"):
            raise RedoError(f"scene {scene} has no AI motion clip; its move is made locally")
        if part == "voice" and not used.get("voice"):
            raise RedoError(f"scene {scene} has no voice yet; render the video first")

    root = assets / "old"
    root.mkdir(parents=True, exist_ok=True)
    taken = [int(p.name) for p in root.iterdir() if p.name.isdigit()]
    redo = Redo(assets, root / str(max(taken, default=0) + 1))
    redo.old.mkdir()
    for scene, files in names.items():
        for name in files:
            (assets / name).replace(redo.old / name)
        redo.moved[scene] = files
    return redo
