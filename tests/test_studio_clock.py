"""``Clock:`` in a script: read, carried across scenes, drawn beside the score bar or alone."""

import json
import shutil

import pytest
from PIL import Image

from studio import parser, run, story
from studio.media import probe_duration, run_ffmpeg

SIZE = (270, 480)
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.mark.parametrize("written", ["79", "90+3", "off"])
def test_clock_is_read_and_not_spoken(written):
    plan = parser.parse_script(f"Scene 1\nClock: {written}\nVoiceover: Final minutes.")
    assert (plan.scenes[0].clock, plan.scenes[0].narration) == (written, "Final minutes.")
    for raw in ("90+3", 79):
        row = {"narration": "Final minutes.", "clock": raw}
        scene = parser.parse_script(json.dumps({"scenes": [row]})).scenes[0]
        assert (scene.clock, scene.narration) == (str(raw), "Final minutes.")


def test_clock_stays_until_changed_and_off_takes_it_down():
    assert story.clocks(["", "79", "", "90+3", "off", ""]) == ["", "79", "79", "90+3", "", ""]


def test_no_clock_matches_plain_score_bar(tmp_path):
    plain = story.score_bar("ARG 1 - 0 ENG", SIZE, tmp_path)
    empty = story.score_bar("ARG 1 - 0 ENG", SIZE, tmp_path, clock="")
    assert plain == empty


def test_clock_sits_to_the_right_of_score_bar(tmp_path):
    size = (1080, 1920)
    plain_path = story.score_bar("ARG 1 - 0 ENG", size, tmp_path)
    both_path = story.score_bar("ARG 1 - 0 ENG", size, tmp_path, clock="79")
    assert both_path != plain_path
    with Image.open(plain_path) as plain, Image.open(both_path) as both:
        plain_box = plain.getchannel("A").getbbox()
        both_box = both.getchannel("A").getbbox()
        assert plain_box and both_box
        assert both_box[2] - both_box[0] > plain_box[2] - plain_box[0]
        # Two separate boxes on the midline: opaque score, transparent gap, opaque clock.
        mid_y = int(size[1] * 0.07)
        alpha = both.getchannel("A")
        row = [alpha.getpixel((x, mid_y)) > 0 for x in range(both_box[0], both_box[2])]
        runs = sum(a and not b for a, b in zip(row, [False, *row]))
        assert runs == 2


def test_clock_alone_is_centred_where_score_bar_sits(tmp_path):
    size = (1080, 1920)
    with Image.open(story.score_bar("", size, tmp_path, clock="90+3")) as page:
        box = page.getchannel("A").getbbox()
        assert box is not None
        assert (box[0] + box[2]) / 2 == pytest.approx(size[0] / 2, abs=2)
        assert (box[1] + box[3]) / 2 == pytest.approx(size[1] * 0.07, abs=2)


def test_bracketed_score_and_clock_in_json_narration_are_read_and_not_spoken():
    raw = json.dumps({"scenes": [{"narration": "Kickoff [Score: 1 - 0] [Clock: 79] goal."}]})
    scene = parser.parse_script(raw).scenes[0]
    assert (scene.score, scene.clock, scene.narration) == ("1 - 0", "79", "Kickoff goal.")


def test_short_score_box_does_not_shift_when_clock_appears(tmp_path):
    size = (1080, 1920)
    plain_path = story.score_bar("ARG 1 - 0 ENG", size, tmp_path)
    both_path = story.score_bar("ARG 1 - 0 ENG", size, tmp_path, clock="79")
    mid_y = int(size[1] * 0.07)

    def first_box_edges(path):
        with Image.open(path) as page:
            alpha = page.getchannel("A")
            xs = [x for x in range(size[0]) if alpha.getpixel((x, mid_y)) > 0]
        assert xs
        left = xs[0]
        right = left
        for x in xs[1:]:
            if x != right + 1:
                break
            right = x
        return left, right + 1

    assert first_box_edges(both_path) == first_box_edges(plain_path)


def test_very_long_score_with_stoppage_time_stays_inside_frame(tmp_path):
    size = (1080, 1920)
    path = story.score_bar(
        "FC Internazionale Milano 4 - 3 Borussia Dortmund", size, tmp_path, clock="90+3"
    )
    with Image.open(path) as page:
        box = page.getchannel("A").getbbox()
        assert box is not None
        assert box[0] > 0 and box[2] < size[0]
        assert box[1] > 0 and box[3] < size[1] * 0.2


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])
def test_long_score_and_clock_fit_the_frame(tmp_path, size):
    path = story.score_bar("Argentina 4 - 1 England", size, tmp_path, clock="90+3")
    with Image.open(path) as page:
        box = page.getchannel("A").getbbox()
        assert box is not None
        assert box[0] > 0 and box[2] < size[0]
        assert box[1] > 0 and box[3] < size[1] * 0.2


def _frame(clip, at, out):
    run_ffmpeg(["-ss", str(at), "-i", str(clip), "-frames:v", "1", str(out)])
    with Image.open(out) as frame:
        return frame.convert("RGB")


@needs_ffmpeg
def test_a_clip_gets_clock_alone_and_with_score(tmp_path):
    clip = tmp_path / "clip.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=270x480:r=30:d=1", str(clip)])
    assert story.dress(clip, "", "", SIZE, tmp_path) == clip
    alone = story.dress(clip, "", "", SIZE, tmp_path, clock="79")
    assert probe_duration(alone) == pytest.approx(1.0, abs=0.05)
    frame = _frame(alone, 0.5, tmp_path / "alone.png")
    assert frame.crop((90, 20, 180, 50)).getchannel("G").getextrema()[1] > 200
    both = story.dress(clip, "", "", SIZE, tmp_path, score="A 1 - 0 B", clock="90+3")
    assert probe_duration(both) == pytest.approx(1.0, abs=0.05)


@needs_ffmpeg
def test_render_carries_clock_across_scenes(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    lines = ["Clock: 79", "Visual: A pitch", "Clock: 90+3", "Clock: off"]
    script = "Title: T\n" + "".join(
        f"Scene {i}\n{line}\nVoiceover: Line {i}.\n\n" for i, line in enumerate(lines, 1)
    )
    asked = []

    def dress(*args):
        asked.append(args[11])
        return args[0]

    monkeypatch.setattr(story, "dress", dress)
    opts = run.Options(tts="silent", images="placeholder", animate="kenburns", use_llm=False)
    run.render(parser.parse_script(script), tmp_path / "v", opts)
    assert asked == ["79", "79", "90+3", ""]
