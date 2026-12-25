"""``Underline:`` in a script: read, drawn like chalk, revealed left to right under ``Big:``."""

import json
import shutil

import pytest
from PIL import Image

from studio import layers, parser, run, story, underline, visuals
from studio.media import probe_duration, run_ffmpeg

SIZE = (270, 480)
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.mark.parametrize(
    "written, kept", [("on", "on"), ("gold", "gold"), ("skyblue", "skyblue"), ("off", "")]
)
def test_underline_is_read_and_not_spoken(written, kept):
    plan = parser.parse_script(f"Scene 1\nBig: 1971\nUnderline: {written}\nVoiceover: Kickoff.")
    assert (plan.scenes[0].underline, plan.scenes[0].narration) == (kept, "Kickoff.")
    row = {"narration": "Kickoff.", "big_text": "1971", "underline": "gold"}
    assert parser.parse_script(json.dumps({"scenes": [row]})).scenes[0].underline == "gold"
    off = {"narration": "Kickoff.", "big_text": "1971", "underline": "off"}
    assert parser.parse_script(json.dumps({"scenes": [off]})).scenes[0].underline == ""


def test_only_the_first_clip_of_a_split_scene_gets_the_underline():
    long_line = " ".join(f"Word{i}." for i in range(45))
    plan = parser.parse_script(f"Scene 1\nBig: 1971\nUnderline: gold\nVoiceover: {long_line}")
    assert len(plan.scenes) > 1
    assert plan.scenes[0].underline == "gold"
    assert all(scene.underline == "" for scene in plan.scenes[1:])


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])
def test_picture_is_cached_deterministic_and_stays_in_frame(tmp_path, size):
    path = underline.picture("1971", size, "on", tmp_path)
    other_dir = tmp_path / "other"
    same = underline.picture("1971", size, "on", other_dir)
    assert path.read_bytes() == same.read_bytes()
    assert underline.picture("1971", size, "on", tmp_path) == path

    x0, y0, x1, y1 = underline.layout("1971", size)
    assert 0 <= x0 < x1 <= size[0]
    assert 0 <= y0 < y1 <= size[1]

    with Image.open(story.big_type("1971", size, tmp_path)) as big:
        alpha_box = big.getchannel("A").point(lambda v: 255 if v > 180 else 0).getbbox()
    assert alpha_box is not None
    assert y0 > alpha_box[3]

    with Image.open(path) as strip:
        assert strip.size == (x1 - x0, y1 - y0)
        low, high = strip.getchannel("A").getextrema()
        assert low == 0
        assert high > 180


def test_underline_follows_big_type_width(tmp_path):
    narrow = underline.layout("7", (1080, 1920))
    wide = underline.layout("1971", (1080, 1920))
    assert (wide[2] - wide[0]) > (narrow[2] - narrow[0])
    assert underline.picture("1971", (1080, 1920), "gold", tmp_path).exists()


def test_timing_short_and_normal_scenes():
    assert underline.timing(5.0) == pytest.approx((0.3, 0.4))
    start, span = underline.timing(0.6)
    assert start == pytest.approx(0.3)
    assert start + span < 0.6


def _frame(clip, at, out):
    run_ffmpeg(["-ss", str(at), "-i", str(clip), "-frames:v", "1", str(out)])
    with Image.open(out) as frame:
        return frame.convert("RGB")


def _lit_columns(img, box):
    crop = img.crop(box).convert("L")
    w, h = crop.size
    return [x for x in range(w) if any(crop.getpixel((x, y)) > 40 for y in range(h))]


@needs_ffmpeg
def test_real_clip_draws_left_to_right_and_stays(tmp_path):
    clip = tmp_path / "clip.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=270x480:r=30:d=1.5", str(clip)])
    box = underline.layout("1971", SIZE)
    done = story.dress(clip, "1971", "", SIZE, tmp_path, chalk="on")
    assert probe_duration(done) == pytest.approx(1.5, abs=0.05)

    before = _lit_columns(_frame(done, 0.15, tmp_path / "before.png"), box)
    mid = _lit_columns(_frame(done, 0.5, tmp_path / "mid.png"), box)
    after = _lit_columns(_frame(done, 1.2, tmp_path / "after.png"), box)

    assert before == []
    assert len(mid) > 0
    assert len(after) > len(mid)
    strip_w = box[2] - box[0]
    assert max(mid) < strip_w * 0.75
    assert max(after) > strip_w * 0.85


@needs_ffmpeg
def test_scene_without_big_type_or_underline_is_unchanged(tmp_path):
    clip = tmp_path / "clip.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=270x480:r=30:d=1.0", str(clip)])
    assert story.dress(clip, "", "", SIZE, tmp_path) == clip
    assert story.dress(clip, "", "", SIZE, tmp_path, chalk="on") == clip


@needs_ffmpeg
def test_render_passes_underline_only_for_that_scene(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    lines = ["Underline: gold", "Visual: A pitch", "Underline: skyblue", "Underline: off"]
    script = "Title: T\n" + "".join(
        f"Scene {i}\nBig: {i}\n{line}\nVoiceover: Line {i}.\n\n" for i, line in enumerate(lines, 1)
    )
    asked = []

    def dress(*args):
        asked.append(args[13])
        return args[0]

    monkeypatch.setattr(story, "dress", dress)
    opts = run.Options(tts="silent", images="placeholder", animate="kenburns", use_llm=False)
    run.render(parser.parse_script(script), tmp_path / "v", opts)
    assert asked == ["gold", "", "skyblue", ""]


@needs_ffmpeg
def test_render_hands_underline_to_layers_animator(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    monkeypatch.setattr(layers, "ready", lambda: None)
    script = (
        "Title: T\n"
        "Scene 1\nBig: 1\nUnderline: gold\nVoiceover: Line 1.\n\n"
        "Scene 2\nBig: 2\nVisual: A pitch\nVoiceover: Line 2.\n\n"
        "Scene 3\nUnderline: gold\nVisual: A crowd\nVoiceover: Line 3.\n\n"
        "Scene 4\nBig: 4\nUnderline: skyblue\nVoiceover: Line 4.\n"
    )
    calls = {}
    dressed = []

    def fake_animate(image, motion_prompt, duration, scene_id, aspect, out_dir, provider, **kwargs):
        calls[scene_id] = kwargs
        if scene_id == 4:
            raise layers.NoSubject("nothing stands out")
        clip = out_dir / f"fake_{scene_id}.mp4"
        run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=270x480:r=30:d=0.5", str(clip)])
        return clip

    def fake_dress(*args):
        dressed.append((args[1], args[13]))
        return args[0]

    monkeypatch.setattr(visuals, "animate_image", fake_animate)
    monkeypatch.setattr(story, "dress", fake_dress)
    opts = run.Options(tts="silent", images="placeholder", animate="layers", use_llm=False)
    opts.workers, opts.captions, opts.thumbnail = 1, False, False
    run.render(parser.parse_script(script), tmp_path / "v", opts)

    assert calls == {
        1: {"big_text": "1", "underline": "gold"},
        2: {"big_text": "2"},
        3: {},
        4: {"big_text": "4", "underline": "skyblue"},
    }
    assert dressed == [("", "gold"), ("", ""), ("", "gold"), ("4", "skyblue")]
