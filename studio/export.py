"""Editor timelines from ``timeline.json``, so the SFX pass starts in the editor.

Three files land next to ``clean.mp4``:

* ``timeline.fcpxml``: for DaVinci Resolve and Final Cut Pro. One clip of
  ``clean.mp4`` cut at every scene, a marker at each scene start and a marker
  for every SFX note from the script, at the moment it belongs.
* ``timeline.edl``: a CMX 3600 EDL for Premiere Pro and Resolve, one event per
  scene, with the narration and SFX notes as comments.
* ``sfx_markers.edl``: the SFX notes in the marker format Resolve reads with
  Timeline > Import > Timeline Markers from EDL.

The files point at ``clean.mp4`` by its full path on this computer. After
moving the folder, run ``python3 make_video.py --export-timeline <folder>``
to write them again.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple
from xml.sax.saxutils import quoteattr

FCPXML_FILE = "timeline.fcpxml"
EDL_FILE = "timeline.edl"
MARKERS_FILE = "sfx_markers.edl"
DEFAULT_FPS = 30
COMMENT_LIMIT = 200  # EDL readers ignore very long comment lines


class ExportError(RuntimeError):
    """timeline.json or clean.mp4 is missing or unusable."""


def frames(seconds: float, fps: int) -> int:
    return max(int(round(float(seconds) * fps)), 0)


def timecode(frame: int, fps: int) -> str:
    """Non-drop-frame timecode, HH:MM:SS:FF."""
    ff = frame % fps
    total = frame // fps
    return f"{total // 3600:02d}:{total // 60 % 60:02d}:{total % 60:02d}:{ff:02d}"


def _rational(frame: int, fps: int) -> str:
    return "0s" if frame == 0 else f"{frame}/{fps}s"


def _one_line(text: str, limit: int = COMMENT_LIMIT) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: limit - 3].rstrip() + "..."


def _ascii(text: str) -> str:
    """EDLs are read as plain ASCII by some editors."""
    return text.encode("ascii", "replace").decode("ascii")


def load(folder: Path) -> Tuple[Dict[str, Any], Path]:
    timeline_path = folder / "timeline.json"
    clean = folder / "clean.mp4"
    if not timeline_path.exists():
        raise ExportError(f"{timeline_path} not found; render the video first")
    if not clean.exists():
        raise ExportError(f"{clean} not found; render the video first")
    try:
        data = json.loads(timeline_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ExportError(f"{timeline_path} is not valid JSON: {exc}") from exc
    if not data.get("scenes"):
        raise ExportError(f"{timeline_path} has no scenes")
    return data, clean


def cuts(data: Dict[str, Any], fps: int) -> List[Dict[str, Any]]:
    """Scenes as frame ranges with no gaps or overlaps, ending at the video's end."""
    scenes = sorted(data["scenes"], key=lambda s: float(s["start"]))
    end_frame = frames(data.get("duration") or scenes[-1]["end"], fps)
    out = []
    for i, s in enumerate(scenes):
        start = frames(s["start"], fps) if i else 0
        stop = frames(scenes[i + 1]["start"], fps) if i + 1 < len(scenes) else end_frame
        stop = max(stop, start + 1)
        out.append(
            {
                "id": s.get("id", i + 1),
                "start": start,
                "end": stop,
                "narration": str(s.get("narration", "")),
                "sfx": [str(n) for n in s.get("sfx", [])],
            }
        )
    return out


def sfx_cues(data: Dict[str, Any], fps: int, end_frame: int) -> List[Tuple[int, str]]:
    cues = []
    for cue in data.get("sfx_cues", []):
        at = min(frames(cue.get("at", 0), fps), max(end_frame - 1, 0))
        cues.append((at, _one_line(cue.get("note", ""), 120)))
    return sorted(cues, key=lambda c: c[0])


def fcpxml(data: Dict[str, Any], clean: Path) -> str:
    fps = int(data.get("fps") or DEFAULT_FPS)
    width, height = (list(data.get("resolution") or []) + [1080, 1920])[:2]
    parts = cuts(data, fps)
    total = parts[-1]["end"]
    title = str(data.get("title") or clean.parent.name)
    src = quoteattr(clean.resolve().as_uri())
    cues = sfx_cues(data, fps, total)

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!DOCTYPE fcpxml>",
        '<fcpxml version="1.9">',
        "  <resources>",
        f'    <format id="r1" name="FFVideoFormat{height}p{fps}" frameDuration="1/{fps}s"'
        f' width="{width}" height="{height}"/>',
        f'    <asset id="r2" name="clean" start="0s" duration="{_rational(total, fps)}"'
        f' hasVideo="1" hasAudio="1" format="r1" audioSources="1" audioChannels="2">',
        f'      <media-rep kind="original-media" src={src}/>',
        "    </asset>",
        "  </resources>",
        "  <library>",
        f"    <event name={quoteattr(title)}>",
        f"      <project name={quoteattr(title)}>",
        f'        <sequence format="r1" duration="{_rational(total, fps)}"'
        ' tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">',
        "          <spine>",
    ]
    for part in parts:
        start, end = part["start"], part["end"]
        length = _rational(end - start, fps)
        name = f"Scene {part['id']}"
        lines.append(
            f'            <asset-clip ref="r2" name={quoteattr(name)}'
            f' offset="{_rational(start, fps)}" start="{_rational(start, fps)}"'
            f' duration="{length}" format="r1" tcFormat="NDF">'
        )
        note = _one_line(part["narration"], 120)
        label = f"{name}: {note}" if note else name
        lines.append(
            f'              <marker start="{_rational(start, fps)}" duration="1/{fps}s"'
            f" value={quoteattr(label)}/>"
        )
        for at, cue in cues:
            if start <= at < end:
                lines.append(
                    f'              <marker start="{_rational(at, fps)}" duration="1/{fps}s"'
                    f" value={quoteattr('SFX: ' + cue)}/>"
                )
        lines.append("            </asset-clip>")
    lines += [
        "          </spine>",
        "        </sequence>",
        "      </project>",
        "    </event>",
        "  </library>",
        "</fcpxml>",
        "",
    ]
    return "\n".join(lines)


def edl(data: Dict[str, Any], clean: Path) -> str:
    fps = int(data.get("fps") or DEFAULT_FPS)
    title = _ascii(_one_line(str(data.get("title") or clean.parent.name), 60))
    lines = [f"TITLE: {title}", "FCM: NON-DROP FRAME", ""]
    for n, part in enumerate(cuts(data, fps), start=1):
        tc_in, tc_out = timecode(part["start"], fps), timecode(part["end"], fps)
        lines.append(f"{n:03d}  AX       AA/V  C        {tc_in} {tc_out} {tc_in} {tc_out}")
        lines.append(f"* FROM CLIP NAME: {clean.name}")
        if part["narration"]:
            lines.append(f"* COMMENT: SCENE {part['id']}: {_ascii(_one_line(part['narration']))}")
        for note in part["sfx"]:
            lines.append(f"* COMMENT: SFX: {_ascii(_one_line(note))}")
        lines.append("")
    return "\n".join(lines)


def marker_edl(data: Dict[str, Any], clean: Path) -> str:
    """Resolve's marker EDL: one zero-length event per SFX note."""
    fps = int(data.get("fps") or DEFAULT_FPS)
    total = cuts(data, fps)[-1]["end"]
    title = _ascii(_one_line(str(data.get("title") or clean.parent.name), 60))
    lines = [f"TITLE: {title} SFX", "FCM: NON-DROP FRAME", ""]
    for n, (at, note) in enumerate(sfx_cues(data, fps, total), start=1):
        tc_in, tc_out = timecode(at, fps), timecode(at + 1, fps)
        lines.append(f"{n:03d}  001      V     C        {tc_in} {tc_out} {tc_in} {tc_out}  ")
        lines.append(f" |C:ResolveColorYellow |M:SFX: {_ascii(note)} |D:1")
        lines.append("")
    return "\n".join(lines)


def write_all(folder: Path) -> Dict[str, Path]:
    """Write the three files into ``folder``; returns their paths by kind."""
    folder = Path(folder)
    data, clean = load(folder)
    out = {
        "fcpxml": folder / FCPXML_FILE,
        "edl": folder / EDL_FILE,
        "markers": folder / MARKERS_FILE,
    }
    out["fcpxml"].write_text(fcpxml(data, clean), encoding="utf-8")
    out["edl"].write_text(edl(data, clean), encoding="ascii", errors="replace")
    if data.get("sfx_cues"):
        out["markers"].write_text(marker_edl(data, clean), encoding="ascii", errors="replace")
    else:
        out["markers"].unlink(missing_ok=True)
        del out["markers"]
    return out
