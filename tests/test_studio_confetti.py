"""``Confetti:`` in a script: read, drawn, and still falling across a cut."""

import json
import shutil

import pytest
from PIL import Image, ImageStat

from studio import confetti, parser, run, story
from studio.media import probe_duration, run_ffmpeg

SIZE = (270, 480)
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.mark.parametrize(
    "written, kept", [("on", "on"), ("skyblue white", "skyblue white"), ("off", ""), ("No", "")]
)
def test_confetti_is_read_and_not_spoken(written, kept):
    plan = parser.parse_script(f"Scene 1\nConfetti: {written}\nVoiceover: Four one.")
    assert (plan.scenes[0].confetti, plan.scenes[0].narration) == (kept, "Four one.")
    row = {"narration": "Four one.", "confetti": "gold"}
    assert parser.parse_script(json.dumps({"scenes": [row]})).scenes[0].confetti == "gold"


def test_colours():
    assert confetti.colours("red, #0000FF") == [(255, 0, 0), (0, 0, 255)]
    assert confetti.colours("on") == confetti.USUAL


def test_it_falls_from_the_top():
    def reach(t):
        box = confetti._frame(SIZE, t, [(255, 0, 0)]).getchannel("A").getbbox()
        return box[3] if box else 0

    assert reach(0.3) < SIZE[1] / 3 < reach(2.0)


@needs_ffmpeg
def test_a_clip_gets_confetti_and_keeps_its_length(tmp_path):
    clip = tmp_path / "clip.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=270x480:r=30:d=1", str(clip)])
    done = story.dress(clip, "", "", SIZE, tmp_path, paper="white", falling=3.0)
    assert probe_duration(done) == pytest.approx(1.0, abs=0.05)
    run_ffmpeg(["-i", str(done), "-frames:v", "1", str(tmp_path / "first.png")])
    with Image.open(tmp_path / "first.png") as frame:  # already falling in the first frame
        assert ImageStat.Stat(frame.convert("L")).extrema[0][1] > 200
    assert not list(tmp_path.glob("*.mov"))


@needs_ffmpeg
def test_scenes_in_a_row_share_one_fall(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    lines = ["Off.", "Confetti: on", "Confetti: on", "Off.", "Confetti: on"]
    script = "Title: T\n" + "".join(
        f"Scene {i}\n{line if ':' in line else 'Visual: A pitch'}\nVoiceover: Line {i}.\n\n"
        for i, line in enumerate(lines, 1)
    )
    asked = []

    def dress(*args):
        asked.append(args[-2:])
        return args[0]

    monkeypatch.setattr(story, "dress", dress)
    plan = parser.parse_script(script)
    opts = run.Options(tts="silent", images="placeholder", animate="kenburns", use_llm=False)
    result = run.render(plan, tmp_path / "v", opts)
    scenes = json.loads(result.timeline.read_text())["scenes"]
    length = scenes[1]["end"] - scenes[1]["start"]
    assert [paper for paper, _ in asked] == ["", "on", "on", "", "on"]
    assert [since for _, since in asked] == pytest.approx([0, 0, length, 0, 0], abs=0.01)
