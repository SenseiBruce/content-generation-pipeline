"""``Sweep:`` in a script: read, drawn soft, gliding once over the picture and haze."""

import json
import shutil

import pytest
from PIL import Image

from studio import parser, run, story, sweep
from studio.media import probe_duration, run_ffmpeg

SIZE = (270, 480)
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.mark.parametrize(
    "written, kept", [("on", "on"), ("gold", "gold"), ("skyblue", "skyblue"), ("off", "")]
)
def test_sweep_is_read_and_not_spoken(written, kept):
    plan = parser.parse_script(f"Scene 1\nSweep: {written}\nVoiceover: Final whistle.")
    assert (plan.scenes[0].sweep, plan.scenes[0].narration) == (kept, "Final whistle.")
    row = {"narration": "Final whistle.", "sweep": "gold"}
    assert parser.parse_script(json.dumps({"scenes": [row]})).scenes[0].sweep == "gold"
    off = {"narration": "Final whistle.", "sweep": "off"}
    assert parser.parse_script(json.dumps({"scenes": [off]})).scenes[0].sweep == ""


def test_only_the_first_clip_of_a_split_scene_gets_the_sweep():
    long_line = " ".join(f"Word{i}." for i in range(45))
    plan = parser.parse_script(f"Scene 1\nSweep: gold\nVoiceover: {long_line}")
    assert len(plan.scenes) > 1
    assert plan.scenes[0].sweep == "gold"
    assert all(scene.sweep == "" for scene in plan.scenes[1:])


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])
def test_picture_is_soft_and_within_strength(tmp_path, size):
    path = sweep.picture(size, "on", tmp_path)
    with Image.open(path) as page:
        assert page.height == size[1]
        alpha = page.getchannel("A")
        low, high = alpha.getextrema()
        assert low == 0
        assert 40 < high <= int(255 * sweep.STRENGTH) + 1
        assert alpha.getpixel((0, 0)) == 0
        assert alpha.getpixel((page.width - 1, page.height - 1)) == 0
        assert alpha.getpixel((0, page.height - 1)) == 0
        assert alpha.getpixel((page.width - 1, 0)) == 0
    assert sweep.picture(size, "on", tmp_path) == path


def test_timing_short_and_normal_scenes():
    assert sweep.timing(5.0) == pytest.approx((0.3, 1.2))
    start, span = sweep.timing(1.0)
    assert start == pytest.approx(0.3)
    assert start + span < 1.0


def _frame(clip, at, out):
    run_ffmpeg(["-ss", str(at), "-i", str(clip), "-frames:v", "1", str(out)])
    with Image.open(out) as frame:
        return frame.convert("RGB")


def _max_luma(img):
    return img.convert("L").getextrema()[1]


@needs_ffmpeg
def test_real_clip_is_brighter_mid_sweep_and_unchanged_before_and_after(tmp_path):
    clip = tmp_path / "clip.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=270x480:r=30:d=2.0", str(clip)])
    done = story.dress(clip, "", "", SIZE, tmp_path, light="on")
    assert probe_duration(done) == pytest.approx(2.0, abs=0.05)
    before = _frame(done, 0.1, tmp_path / "before.png")
    during = _frame(done, 0.9, tmp_path / "during.png")
    after = _frame(done, 1.7, tmp_path / "after.png")
    plain_before = _frame(clip, 0.1, tmp_path / "plain_before.png")
    plain_after = _frame(clip, 1.7, tmp_path / "plain_after.png")
    assert _max_luma(during) > _max_luma(plain_before) + 30
    assert before.tobytes() == plain_before.tobytes()
    assert after.tobytes() == plain_after.tobytes()


@needs_ffmpeg
def test_a_scene_without_sweep_is_returned_unchanged(tmp_path):
    clip = tmp_path / "clip.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=270x480:r=30:d=1.0", str(clip)])
    assert story.dress(clip, "", "", SIZE, tmp_path) == clip


@needs_ffmpeg
def test_render_passes_sweep_only_for_that_scene(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    lines = ["Sweep: gold", "Visual: A pitch", "Sweep: skyblue", "Sweep: off"]
    script = "Title: T\n" + "".join(
        f"Scene {i}\n{line}\nVoiceover: Line {i}.\n\n" for i, line in enumerate(lines, 1)
    )
    asked = []

    def dress(*args):
        asked.append(args[12])
        return args[0]

    monkeypatch.setattr(story, "dress", dress)
    opts = run.Options(tts="silent", images="placeholder", animate="kenburns", use_llm=False)
    run.render(parser.parse_script(script), tmp_path / "v", opts)
    assert asked == ["gold", "", "skyblue", ""]
