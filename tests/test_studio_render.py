"""End-to-end render with offline providers (silent voice, placeholder images)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import make_video
from studio import assemble

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

SCRIPT = """Title: Tiny Test
Scene 1
Visual: a lighthouse at dusk
Voiceover: The light never sleeps.
SFX: waves crashing

Scene 2
Voiceover: Ships trust it with their lives.
Text on screen: Since 1890
"""


def _duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(out.stdout.strip())


def test_scene_timing_math():
    lengths = assemble.scene_lengths([2.0, 3.0], gap=0.5)
    assert lengths == [2.5, 3.5]
    assert assemble.scene_starts(lengths) == [0.0, 2.5]


def test_make_video_end_to_end(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    script = tmp_path / "script.txt"
    script.write_text(SCRIPT, encoding="utf-8")
    args = [str(script), "--tts", "silent", "--images", "placeholder", "--no-llm"]
    args += ["--aspect", "16:9", "--out", str(tmp_path / "out")]
    assert make_video.main(args) == 0

    folder = tmp_path / "out" / "tiny-test"
    for name in (
        "final.mp4",
        "clean.mp4",
        "voiceover.wav",
        "captions.srt",
        "captions.ass",
        "plan.json",
        "thumbnail.jpg",
        "thumbnail.json",
        "timeline.fcpxml",
        "timeline.edl",
        "sfx_markers.edl",
    ):
        assert (folder / name).exists(), name

    timeline = json.loads((folder / "timeline.json").read_text())
    assert timeline["resolution"] == [1920, 1080]
    # A silent voice has nothing to normalise; the report says so.
    assert timeline["loudness"]["target_lufs"] == -14.0
    assert timeline["loudness"]["normalized"] is False
    assert timeline["sfx_cues"] == [{"scene": 1, "at": 0.0, "note": "waves crashing"}]
    assert timeline["scenes"][1]["start"] == timeline["scenes"][0]["end"]
    # Picture, voice and the timeline all agree on length.
    assert abs(_duration(folder / "final.mp4") - timeline["duration"]) < 0.15
    assert abs(_duration(folder / "voiceover.wav") - timeline["duration"]) < 0.05

    # Plan-only, then render from the (edited) plan reuses the folder.
    assert (
        make_video.main([str(script), "--plan-only", "--no-llm", "--out", str(tmp_path / "p")]) == 0
    )
    plan_path = tmp_path / "p" / "tiny-test" / "plan.json"
    plan = json.loads(plan_path.read_text())
    plan["scenes"][0]["narration"] = "The light never ever sleeps."
    plan_path.write_text(json.dumps(plan))
    argv = ["--from-plan", str(plan_path), "--tts", "silent", "--images", "placeholder"]
    argv += ["--no-llm", "--transition", "0"]
    argv += ["--no-thumbnail"]
    assert make_video.main(argv) == 0
    assert (plan_path.parent / "final.mp4").exists()
    assert not (plan_path.parent / "thumbnail.jpg").exists()


def test_ai_motion_clips_are_fitted_to_scene_length(tmp_path: Path, monkeypatch):
    """--animate fal path, with the fal call replaced by a short local test clip."""
    clip = tmp_path / "gen.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=480x848:rate=16",
            "-t",
            "1.5",
            str(clip),
        ],
        check=True,
    )
    monkeypatch.setenv("FAL_KEY", "test")
    monkeypatch.setattr("studio.visuals.animate_image", lambda *a, **k: clip)
    script = tmp_path / "s.txt"
    script.write_text(SCRIPT, encoding="utf-8")
    args = [
        str(script),
        "--tts",
        "silent",
        "--images",
        "placeholder",
        "--no-llm",
        "--animate",
        "fal",
    ]
    args += ["--out", str(tmp_path / "out")]
    assert make_video.main(args) == 0
    folder = tmp_path / "out" / "tiny-test"
    timeline = json.loads((folder / "timeline.json").read_text())
    assert abs(_duration(folder / "final.mp4") - timeline["duration"]) < 0.15


def test_sample_renders_first_scene_and_full_video_reuses_it(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    script = tmp_path / "s.txt"
    script.write_text(SCRIPT, encoding="utf-8")
    offline = ["--tts", "silent", "--images", "placeholder", "--animate", "kenburns", "--no-llm"]
    argv = [str(script), *offline, "--out", str(tmp_path / "out"), "--sample", "1"]
    assert make_video.main(argv) == 0
    folder = tmp_path / "out" / "tiny-test"
    sample = json.loads((folder / "sample" / "timeline.json").read_text())
    assert [s["id"] for s in sample["scenes"]] == [1]
    assert (folder / "sample" / "final.mp4").exists() and not (folder / "final.mp4").exists()
    assert len(json.loads((folder / "plan.json").read_text())["scenes"]) == 2
    assert f"--from-plan {folder / 'plan.json'}" in capsys.readouterr().out

    made = {p.name: p.stat().st_mtime_ns for p in (folder / "assets").iterdir()}
    assert make_video.main(["--from-plan", str(folder / "plan.json"), *offline]) == 0
    after = {p.name: p.stat().st_mtime_ns for p in (folder / "assets").iterdir()}
    assert made.items() <= after.items() and len(after) > len(made)
    cost = json.loads((folder / "cost.json").read_text())
    assert {i["scene"] for i in cost["items"] if i["cached"]} == {1}


def test_sample_needs_a_positive_number(tmp_path: Path):
    assert make_video.main(["x.txt", "--sample", "0"]) == 2
