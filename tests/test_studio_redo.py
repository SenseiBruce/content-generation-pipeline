"""``--redo``: new takes for chosen scenes, everything else reused, nothing lost."""

import json
import shutil
from pathlib import Path

import pytest

import make_video
from studio import redo, visuals
from studio.models import RESOLUTIONS

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

SCRIPT = """Title: Tiny Test
Scene 1
Voiceover: The light never sleeps.

Scene 2
Voiceover: Ships trust it with their lives.
"""


@pytest.fixture
def video(tmp_path: Path, monkeypatch):
    """A finished two-scene video whose picture provider can be made to differ or fail."""
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    monkeypatch.setitem(RESOLUTIONS, "9:16", (216, 384))  # small frames: these render often
    monkeypatch.setattr("time.sleep", lambda s: None)
    state = {"take": 0, "fail": None}

    def draw(prompt, aspect, out):
        if state["fail"]:
            raise state["fail"]
        state["take"] += 1
        visuals._placeholder(f"{prompt} {state['take']}", aspect, out)

    monkeypatch.setitem(visuals.IMAGE_PROVIDERS, "fal", draw)
    monkeypatch.setitem(visuals.IMAGE_PROVIDERS, "pollinations", visuals._placeholder)
    script = tmp_path / "s.txt"
    script.write_text(SCRIPT, encoding="utf-8")
    flags = ["--tts", "silent", "--images", "fal", "--animate", "kenburns", "--no-llm"]
    flags += ["--no-thumbnail"]
    assert make_video.main([str(script), *flags, "--out", str(tmp_path)]) == 0
    folder = tmp_path / "tiny-test"

    def again(*extra):
        return make_video.main(["--from-plan", str(folder / "plan.json"), *flags, *extra])

    return folder, state, again


def _assets(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in (folder / "assets").iterdir() if p.is_file()}


def _image(files: dict[str, bytes], scene: int) -> bytes:
    return next(data for name, data in files.items() if name.startswith(f"image_{scene:02d}_"))


def test_redo_changes_only_that_scene_and_keeps_the_old_take(video):
    folder, state, again = video
    before = _assets(folder)
    assert again("--redo", "2") == 0
    after = _assets(folder)
    assert state["take"] == 3 and after.keys() == before.keys()
    assert _image(after, 1) == _image(before, 1) and _image(after, 2) != _image(before, 2)
    kept = {p.name: p.read_bytes() for p in (folder / "assets" / "old" / "1").iterdir()}
    assert list(kept.values()) == [_image(before, 2)]


def test_a_failed_redo_keeps_the_old_take(video, capsys):
    folder, state, again = video
    before = _assets(folder)
    state["fail"] = RuntimeError("no credit")
    assert again("--redo", "2") == 0
    assert "Keeping the old take" in capsys.readouterr().out
    after = _assets(folder)
    assert before.items() <= after.items()
    timeline = json.loads((folder / "timeline.json").read_text())
    assert timeline["stand_ins"] == []
    assert after[timeline["scenes"][1]["assets"]["image"]] == _image(before, 2)


def test_an_interrupted_redo_puts_the_old_take_back(video, monkeypatch):
    folder, state, again = video
    before = _assets(folder)

    def stop(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(make_video, "render", stop)
    with pytest.raises(KeyboardInterrupt):
        again("--redo", "1,2", "--redo-part", "all")
    assert _assets(folder) == before


def test_new_picture_means_a_new_clip(tmp_path: Path):
    assets = tmp_path / "assets"
    assets.mkdir()
    used = {"voice": "v.mp3", "image": "i.png", "motion": "m.mp4"}
    for name in ("v.mp3", "v.json", "i.png", "m.mp4"):
        (assets / name).write_text(name)
    timeline = tmp_path / "timeline.json"
    timeline.write_text(json.dumps({"scenes": [{"id": 1, "assets": used}]}))
    assert sorted(redo.set_aside(tmp_path, assets, [1], "picture").moved[1]) == ["i.png", "m.mp4"]
    assert sorted(redo.set_aside(tmp_path, assets, [1], "voice").moved[1]) == ["v.json", "v.mp3"]
    assert sorted(p.name for p in (assets / "old").iterdir()) == ["1", "2"]


def test_storyboard_redo_also_retires_the_clip(tmp_path: Path):
    """The clip is named after the picture, so an old one would be reused by mistake."""
    assets = tmp_path / "assets"
    assets.mkdir()
    for name in ("i.png", "m.mp4"):
        (assets / name).write_text(name)
    for name, used in (
        ("timeline.json", {"image": "i.png", "motion": "m.mp4"}),
        ("storyboard.json", {"image": "i.png"}),
    ):
        (tmp_path / name).write_text(json.dumps({"scenes": [{"id": 1, "assets": used}]}))
    assert sorted(redo.set_aside(tmp_path, assets, [1], "picture").moved[1]) == ["i.png", "m.mp4"]


def test_redo_mistakes_are_explained(video, capsys):
    folder, state, again = video
    before = _assets(folder)
    for extra, words in (
        (["--redo", "9"], "no scene 9"),
        (["--redo", "two"], "scene numbers"),
        (["--redo", "1", "--redo-part", "motion"], "no AI motion clip"),
    ):
        assert again(*extra) == 2
        assert words in capsys.readouterr().err
    assert make_video.main(["s.txt", "--redo", "1"]) == 2
    assert _assets(folder) == before and not (folder / "assets" / "old").exists()
