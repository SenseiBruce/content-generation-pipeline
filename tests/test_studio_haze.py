"""``Haze:`` in a script: read, drawn low in the picture, behind the words, and never jumping."""

import json
import shutil

import pytest
from PIL import Image

from studio import haze, parser, run, story
from studio.media import probe_duration, run_ffmpeg

SIZE = (270, 480)
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.mark.parametrize("written, kept", [("on", "on"), ("skyblue", "skyblue"), ("off", "")])
def test_haze_is_read_and_not_spoken(written, kept):
    plan = parser.parse_script(f"Scene 1\nHaze: {written}\nVoiceover: Cold morning.")
    assert (plan.scenes[0].haze, plan.scenes[0].narration) == (kept, "Cold morning.")
    row = {"narration": "Cold morning.", "haze": "gold"}
    assert parser.parse_script(json.dumps({"scenes": [row]})).scenes[0].haze == "gold"


def test_it_is_thick_below_and_gone_at_the_top(tmp_path):
    with Image.open(haze.picture(SIZE, "red", tmp_path)) as page:
        assert page.width > SIZE[0] and page.height == SIZE[1]
        alpha = page.getchannel("A")
        assert alpha.crop((0, 0, page.width, 96)).getextrema()[1] < 12
        assert 60 < alpha.crop((0, 340, page.width, 480)).getextrema()[1] <= 255 * haze.STRENGTH
        red, green, _, _ = page.getpixel((page.width // 2, 460))
        assert red > 200 and green < 40


def _frame(clip, at, out):
    run_ffmpeg(["-ss", str(at), "-i", str(clip), "-frames:v", "1", str(out)])
    with Image.open(out) as frame:
        return frame.convert("RGB")


@needs_ffmpeg
def test_a_clip_gets_haze_behind_its_score(tmp_path):
    clip = tmp_path / "clip.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=270x480:r=30:d=1", str(clip)])
    done = story.dress(clip, "", "", SIZE, tmp_path, score="A 1 - 0 B", smoke="red")
    assert probe_duration(done) == pytest.approx(1.0, abs=0.05)
    frame = _frame(done, 0.5, tmp_path / "frame.png")
    assert max(frame.crop((0, 340, 270, 480)).getchannel("R").getextrema()) > 60
    assert min(frame.crop((60, 20, 210, 50)).getpixel((0, 0))) < 40  # the top stays dark
    assert frame.crop((60, 20, 210, 50)).getchannel("G").getextrema()[1] > 200  # the score


@needs_ffmpeg
def test_haze_drifts_and_carries_on_over_a_cut(tmp_path):
    clip = tmp_path / "clip.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=270x480:r=30:d=3", str(clip)])
    shots = []
    for since in (0.0, 2.0):
        done = story.dress(clip, "", "", SIZE, tmp_path, smoke="white", drifting=since)
        shots.append([_frame(done, at, tmp_path / "f.png").tobytes() for at in (0, 2)])

    def apart(a, b):
        return sum(abs(x - y) for x, y in zip(a, b)) / len(a)

    moved, kept = apart(*shots[0]), apart(shots[0][1], shots[1][0])
    assert moved > 1.0 > kept  # two seconds in is where the next scene takes over


@needs_ffmpeg
def test_scenes_in_a_row_share_one_drift(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    lines = ["Haze: gold", "Haze: gold", "Visual: A pitch", "Haze: on"]
    script = "Title: T\n" + "".join(
        f"Scene {i}\n{line}\nVoiceover: Line {i}.\n\n" for i, line in enumerate(lines, 1)
    )
    asked = []

    def dress(*args):
        asked.append(args[9:11])
        return args[0]

    monkeypatch.setattr(story, "dress", dress)
    opts = run.Options(tts="silent", images="placeholder", animate="kenburns", use_llm=False)
    result = run.render(parser.parse_script(script), tmp_path / "v", opts)
    first = json.loads(result.timeline.read_text())["scenes"][0]
    assert [smoke for smoke, _ in asked] == ["gold", "gold", "", "on"]
    length = first["end"] - first["start"]
    assert [since for _, since in asked] == pytest.approx([0, length, 0, 0], abs=0.01)
