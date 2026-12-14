import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

import make_video
from studio import export

TIMELINE = {
    "title": "Why the Lighthouse & the Sea",
    "aspect_ratio": "9:16",
    "resolution": [1080, 1920],
    "fps": 30,
    "duration": 7.5,
    "scenes": [
        {
            "id": 1,
            "start": 0.0,
            "end": 3.2,
            "narration": "The light never sleeps.",
            "sfx": ["waves"],
        },
        {"id": 2, "start": 3.2, "end": 5.0, "narration": "Ships pass — café <night>.", "sfx": []},
        {"id": 3, "start": 5.0, "end": 7.5, "narration": "Dawn comes.", "sfx": ["gull", "bell"]},
    ],
    "sfx_cues": [
        {"scene": 1, "at": 0.0, "note": "waves"},
        {"scene": 3, "at": 5.0, "note": "gull"},
        {"scene": 3, "at": 5.0, "note": "bell"},
    ],
}


def _folder(tmp_path: Path, data=None) -> Path:
    folder = tmp_path / "video"
    folder.mkdir()
    (folder / "timeline.json").write_text(json.dumps(data or TIMELINE), encoding="utf-8")
    (folder / "clean.mp4").write_bytes(b"\0")
    return folder


def test_timecode():
    assert export.timecode(0, 30) == "00:00:00:00"
    assert export.timecode(96, 30) == "00:00:03:06"
    assert export.timecode(30 * 3661 + 29, 30) == "01:01:01:29"


def test_cuts_are_contiguous_and_end_at_duration():
    parts = export.cuts(TIMELINE, 30)
    assert [(p["start"], p["end"]) for p in parts] == [(0, 96), (96, 150), (150, 225)]


def test_fcpxml_has_clip_per_scene_and_sfx_markers(tmp_path: Path):
    folder = _folder(tmp_path)
    written = export.write_all(folder)
    root = ET.parse(written["fcpxml"]).getroot()
    assert root.tag == "fcpxml"
    fmt = root.find("resources/format")
    assert fmt is not None and fmt.get("width") == "1080" and fmt.get("frameDuration") == "1/30s"
    rep = root.find("resources/asset/media-rep")
    assert rep is not None and rep.get("src", "").startswith("file://")
    assert rep.get("src", "").endswith("/clean.mp4")
    clips = root.findall(".//spine/asset-clip")
    assert [c.get("offset") for c in clips] == ["0s", "96/30s", "150/30s"]
    assert [c.get("duration") for c in clips] == ["96/30s", "54/30s", "75/30s"]
    markers = [m.get("value") for m in root.iter("marker")]
    assert "SFX: waves" in markers and "SFX: gull" in markers and "SFX: bell" in markers
    assert any(v.startswith("Scene 2: Ships pass") and "<night>" in v for v in markers)
    project = root.find(".//project")
    assert project is not None and project.get("name") == TIMELINE["title"]


def test_edl_events_and_comments(tmp_path: Path):
    folder = _folder(tmp_path)
    text = export.write_all(folder)["edl"].read_text(encoding="ascii")
    lines = text.splitlines()
    assert lines[0] == "TITLE: Why the Lighthouse & the Sea"
    events = [line for line in lines if line[:3].isdigit()]
    assert events[1].split()[-4:] == ["00:00:03:06", "00:00:05:00", "00:00:03:06", "00:00:05:00"]
    assert "* COMMENT: SFX: gull" in lines
    assert "* FROM CLIP NAME: clean.mp4" in lines
    text.encode("ascii")  # non-ASCII narration is replaced, not written raw


def test_marker_edl_for_resolve(tmp_path: Path):
    folder = _folder(tmp_path)
    text = export.write_all(folder)["markers"].read_text(encoding="ascii")
    assert text.count("|C:ResolveColorYellow |M:SFX:") == 3
    assert "00:00:05:00 00:00:05:01" in text


def test_no_sfx_means_no_marker_file(tmp_path: Path):
    data = {**TIMELINE, "sfx_cues": []}
    folder = _folder(tmp_path, data)
    (folder / "sfx_markers.edl").write_text("old")
    written = export.write_all(folder)
    assert "markers" not in written
    assert not (folder / "sfx_markers.edl").exists()


def test_missing_files_raise(tmp_path: Path):
    with pytest.raises(export.ExportError):
        export.write_all(tmp_path)
    (tmp_path / "timeline.json").write_text(json.dumps(TIMELINE))
    with pytest.raises(export.ExportError):
        export.write_all(tmp_path)


def test_cli_export_timeline(tmp_path: Path, capsys):
    folder = _folder(tmp_path)
    assert make_video.main(["--export-timeline", str(folder)]) == 0
    assert "timeline.fcpxml" in capsys.readouterr().out
    assert make_video.main(["--export-timeline", str(tmp_path / "nope")]) == 2
