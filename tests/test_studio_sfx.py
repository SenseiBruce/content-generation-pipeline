import shutil
from pathlib import Path

import pytest

from studio import assemble, sfx
from studio.media import probe_duration, run_ffmpeg

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

FILES = [Path("crowd-cheer.mp3"), Path("door creak.wav"), Path("door slam.wav")]


def test_matches_by_shared_words():
    assert sfx.match("A heavy door slams", FILES) == Path("door slam.wav")
    assert sfx.match("SFX: crowd cheers", FILES) == Path("crowd-cheer.mp3")
    assert sfx.match("thunder", FILES) is None


def test_places_cues_at_their_scene_start():
    placed = sfx.place([["door slam"], ["thunder"], ["crowd cheer"]], [0.0, 3.0, 7.5], FILES)
    assert [(e.path.name, e.start) for e in placed] == [
        ("door slam.wav", 0.0),
        ("crowd-cheer.mp3", 7.5),
    ]


def test_missing_or_empty_folder(tmp_path):
    with pytest.raises(ValueError, match="not found"):
        sfx.library(tmp_path / "nope")
    with pytest.raises(ValueError, match="no audio files"):
        sfx.library(tmp_path)


@needs_ffmpeg
def test_effects_are_mixed_without_changing_length(tmp_path):
    voice, beep, out = tmp_path / "voice.wav", tmp_path / "beep.wav", tmp_path / "mix.wav"
    run_ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "3", str(voice)])
    run_ffmpeg(["-f", "lavfi", "-i", "sine=frequency=880:duration=5", str(beep)])
    assemble.mix_audio(voice, out, effects=[sfx.Effect(beep, 1.0, "beep")])
    assert probe_duration(out) == pytest.approx(3.0, abs=0.05)
    assert out.read_bytes()[44:48000].count(0) > 40000  # still silent before the cue
    assert set(out.read_bytes()[-48000:]) != {0}
