"""Ready-written scripts a channel can render one by one, folded in from triple-perigee.

triple-perigee turned a JSON list of finished scripts into videos with moviepy,
Edge voices, blank stills and a Ken Burns zoom. The studio already does each of
those steps better, so only its scripts and its batch idea came over: a bank is
a JSON list of entries, each one short script that needs no writing step::

    [{"name": "03_The_Broken_Bowl", "script": "Take a ceramic bowl. ..."}]

triple-perigee's own shape (``project_name`` / ``script_text``) is read too, so
its ``input_scripts.json`` can be used as it is. Which entries a channel has
already rendered is kept in ``data/channels/<key>/script_bank_state.json``,
apart from the concept list in ``state.json``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from channels.base import ROOT, Channel
from studio.models import VideoPlan, slugify
from studio.parser import parse_script, split_sentences

DEFAULT_BANK = ROOT / "data" / "script_banks" / "resilience.json"
STATE_FILE = "script_bank_state.json"

NAME_KEYS = ("name", "project_name", "title")
SCRIPT_KEYS = ("script", "script_text", "text")


@dataclass(frozen=True)
class BankEntry:
    name: str
    script: str

    @property
    def slug(self) -> str:
        """Folder name for this entry's video; unique within a bank."""
        return slugify(self.name, max_len=64)

    @property
    def title(self) -> str:
        """``"03_The_Broken_Bowl"`` -> ``"The Broken Bowl"``."""
        words = re.sub(r"^\d+[_\-\s]+", "", self.name).replace("_", " ").replace("-", " ")
        words = " ".join(words.split())
        if not words:
            return self.name
        return " ".join(w[0].upper() + w[1:] for w in words.split())


def _pick(data: Dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def parse_bank(raw: Any, source: str = "bank") -> List[BankEntry]:
    """Validate a bank's JSON. Raises ``ValueError`` naming the first bad entry."""
    if not isinstance(raw, list):
        raise ValueError(f"{source} must be a JSON list of scripts")
    if not raw:
        raise ValueError(f"{source} has no scripts")
    entries: List[BankEntry] = []
    seen: set[str] = set()
    slugs: Dict[str, str] = {}
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"{source}: entry {index + 1} is not an object")
        name = _pick(item, NAME_KEYS)
        script = _pick(item, SCRIPT_KEYS)
        if not name:
            raise ValueError(f"{source}: entry {index + 1} has no name")
        if not script:
            raise ValueError(f"{source}: '{name}' has no script text")
        if name.lower() in seen:
            raise ValueError(f"{source}: the name '{name}' is used twice")
        entry = BankEntry(name=name, script=script)
        if entry.slug in slugs:
            raise ValueError(
                f"{source}: '{name}' and '{slugs[entry.slug]}' would share a video folder; "
                "rename one"
            )
        seen.add(name.lower())
        slugs[entry.slug] = name
        entries.append(entry)
    return entries


def load_bank(path: Path = DEFAULT_BANK) -> List[BankEntry]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"script bank not found: {path}") from None
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not valid JSON: {exc}") from None
    return parse_bank(raw, source=str(path))


def find(entries: List[BankEntry], name: str) -> BankEntry:
    """Look an entry up by its name, ignoring case; a unique prefix or title also works."""
    wanted = name.strip().lower()
    for entry in entries:
        if wanted in (entry.name.lower(), entry.title.lower()):
            return entry
    matches = [e for e in entries if e.name.lower().startswith(wanted)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise KeyError(f"no script named '{name}' in the bank")
    raise KeyError(f"'{name}' matches {len(matches)} scripts; give more of the name")


# ── State: which entries a channel has rendered ──────────────────────────────


def bank_id(bank: Path) -> str:
    """How a bank is named in the state file: its path inside the repo, else its full path."""
    path = Path(bank).resolve()
    try:
        return path.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _state_path(channel: Channel) -> Path:
    return channel.data_dir / STATE_FILE


def load_state(channel: Channel) -> Dict[str, Any]:
    path = _state_path(channel)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("used"), list):
                return data
        except json.JSONDecodeError:
            pass
    return {"used": []}


def used_names(channel: Channel, bank: Optional[Path] = None) -> set[str]:
    """Names already rendered for ``channel`` (from any bank, or from ``bank`` only)."""
    names = set()
    for row in load_state(channel)["used"]:
        if not isinstance(row, dict):
            continue
        if bank is not None and row.get("bank") != bank_id(bank):
            continue
        names.add(str(row.get("name", "")).lower())
    return names


def record_used(channel: Channel, entry: BankEntry, bank: Path, video: str = "") -> None:
    state = load_state(channel)
    state["used"].append(
        {
            "name": entry.name,
            "bank": bank_id(bank),
            "video": video,
            "at": datetime.now(timezone.utc).isoformat(),
        }
    )
    channel.data_dir.mkdir(parents=True, exist_ok=True)
    _state_path(channel).write_text(json.dumps(state, indent=2), encoding="utf-8")


def unused(entries: List[BankEntry], channel: Channel, bank: Path) -> List[BankEntry]:
    done = used_names(channel, bank)
    return [e for e in entries if e.name.lower() not in done]


# ── Turning an entry into a plan and upload metadata ─────────────────────────


def to_plan(entry: BankEntry, channel: Optional[Channel] = None) -> VideoPlan:
    """Scenes come from the studio's parser, which keeps the words exactly as written."""
    plan = parse_script(
        entry.script,
        title=entry.title,
        aspect_ratio=channel.aspect_ratio if channel else "9:16",
    )
    if channel:
        plan.style = channel.style
    return plan


def to_script(entry: BankEntry) -> Dict[str, Any]:
    """The entry as a script record, saved next to the video as ``script.json``."""
    sentences = split_sentences(entry.script)
    return {
        "source": "script_bank",
        "name": entry.name,
        "title": entry.title,
        "hook": sentences[0] if sentences else "",
        "script": entry.script,
        "words": len(entry.script.split()),
    }


def metadata(entry: BankEntry, channel: Channel) -> Dict[str, Any]:
    """Upload metadata in the same shape as the channel's own videos."""
    tags = channel.hashtags(["mindset", "resilience"])
    hook = split_sentences(entry.script)[0]
    description = "\n\n".join(
        [
            hook,
            "Educational content, not medical or mental-health advice.",
            " ".join(f"#{t}" for t in tags[:6]),
        ]
    )
    return {
        "channel": channel.key,
        "channel_name": channel.display_name,
        "title": entry.title[:100],
        "description": description,
        "tags": tags,
        "timezone": channel.timezone,
        "publish_slots": list(channel.publish_slots),
        "background_music": "",
        "script_bank_entry": entry.name,
    }
