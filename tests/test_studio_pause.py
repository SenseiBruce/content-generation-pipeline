"""``Pause:`` in a script: a beat of picture with no voice before the scene's line."""

import json
import re

import pytest

import make_video
from studio import costs, parser, script_check
from studio.media import run_ffmpeg
from studio.models import Scene, VideoPlan

SCRIPT = """Title: Goal
Scene 1
Voiceover: He runs.

Scene 2
Pause: 2
Voiceover: He scores.
"""


@pytest.mark.parametrize(
    "written, seconds",
    [("2", 2), ("1.5s", 1.5), ("2 seconds", 2), ("a long beat", 1.5), ("60", 8), ("off", 0)],
)
def test_a_pause_is_read_from_the_script(written, seconds):
    plan = parser.parse_script(SCRIPT.replace("Pause: 2", f"Pause: {written}"))
    assert [s.pause for s in plan.scenes] == [0, seconds]
    assert plan.scenes[1].narration == "He scores."


def test_a_pause_from_a_json_script():
    scenes = [{"narration": "He runs."}, {"narration": "He scores.", "pause": 1.2}]
    plan = parser.parse_script(json.dumps({"title": "Goal", "scenes": scenes}))
    assert [s.pause for s in plan.scenes] == [0, 1.2]


def test_a_delivery_note_is_still_not_spoken():
    plan = parser.parse_script("Title: T\nScene 1\nVoiceover: He runs (pause) and scores.\n")
    assert (plan.scenes[0].narration, plan.scenes[0].pause) == ("He runs and scores.", 0)


def test_length_price_and_advice_count_the_pause():
    def plan(pause):
        scenes = [Scene(id=1, narration="He runs up."), Scene(id=2, narration="Goal.", pause=pause)]
        return VideoPlan(title="Goal", scenes=scenes)

    def motion(pause):
        items = costs.estimate(plan(pause), {"tts": "edge", "images": "fal", "animate": "fal"})
        return sum(i.units for i in items if i.stage == "motion")

    longer = script_check.estimate_seconds(plan(2)) - script_check.estimate_seconds(plan(0))
    assert longer == pytest.approx(2)
    assert motion(2) > motion(0)
    assert not [f for f in script_check.review(plan(2)) if "no words" in f.message]
    assert [f.scene for f in script_check.review(plan(5)) if "no words" in f.message] == [2]


def test_the_voice_and_captions_wait(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    script = tmp_path / "goal.txt"
    script.write_text(SCRIPT)
    args = [str(script), "--out", str(tmp_path), "--tts", "silent", "--images", "placeholder"]
    assert make_video.main([*args, "--animate", "kenburns", "--no-llm"]) == 0
    folder = tmp_path / "goal"
    first, second = json.loads((folder / "timeline.json").read_text())["scenes"]
    assert first["voice_start"] == first["start"] == 0
    assert second["voice_start"] == pytest.approx(second["start"] + 2)

    def caption_starts():
        times = re.findall(r"(\d+):(\d+):(\d+),(\d+) -->", (folder / "captions.srt").read_text())
        return [int(m) * 60 + int(s) + int(ms) / 1000 for _, m, s, ms in times]

    before = caption_starts()
    assert not [t for t in before if second["start"] <= t < second["voice_start"] - 0.05]
    assert max(before) >= second["voice_start"] - 0.05
    # New captions on the finished video keep the same times.
    assert make_video.main(["--recaption", str(folder), "--caption-look", "boxed"]) == 0
    assert caption_starts() == before


def test_the_voice_track_is_silent_through_the_pause(tmp_path):
    from studio import assemble

    tone = tmp_path / "tone.wav"
    run_ffmpeg(["-f", "lavfi", "-i", "sine=frequency=440:duration=1", str(tone)])
    lengths = assemble.scene_lengths([1.0, 1.0], gap=0.0, pauses=[0.0, 1.0])
    assert lengths == [1.0, 2.0]
    track = assemble.build_voiceover([tone, tone], lengths, tmp_path, tmp_path / "v.wav", [0, 1.0])
    import array
    import wave

    with wave.open(str(track)) as f:
        assert f.getnframes() / f.getframerate() == pytest.approx(3.0, abs=0.01)
        rate, samples = f.getframerate(), array.array("h", f.readframes(f.getnframes()))

    def loudest(start, end):
        return max(map(abs, samples[int(start * rate) * 2 : int(end * rate) * 2]))

    assert loudest(1.05, 1.95) == 0 and loudest(0.1, 0.9) > 1000 and loudest(2.1, 2.9) > 1000
