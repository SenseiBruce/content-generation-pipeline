from pathlib import Path

import pytest

from studio import music


def add(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"x")
    return path


def test_detects_mood_from_whole_words():
    assert music.detect_mood("They won the final and lifted the trophy") == "triumphant"
    assert music.detect_mood("The plane was trapped in a storm") == "tense"
    assert music.detect_mood("A warm morning by the sea") == "calm"


def test_single_file_and_no_music_are_unchanged(tmp_path):
    track = add(tmp_path, "a.mp3")
    assert music.choose(track, "they won") == (track, "")
    assert music.choose(None, "they won") == (None, "")


def test_picks_from_the_mood_folder_and_is_repeatable(tmp_path):
    add(tmp_path / "tense", "a.mp3")
    add(tmp_path / "tense", "b.wav")
    add(tmp_path / "tense", "notes.txt")
    first = music.choose(tmp_path, "a deadly storm", seed="Story")
    assert first == music.choose(tmp_path, "a deadly storm", seed="Story")
    assert first[0].parent.name == "tense" and first[0].suffix != ".txt"
    assert first[1] == "tense"


def test_mood_override_and_fallbacks(tmp_path):
    calm = add(tmp_path / "calm", "c.mp3")
    assert music.choose(tmp_path, "a deadly storm") == (calm, "calm")
    happy = add(tmp_path / "triumphant", "t.mp3")
    assert music.choose(tmp_path, "a deadly storm", mood="triumphant") == (happy, "triumphant")


def test_errors(tmp_path):
    with pytest.raises(ValueError, match="not found"):
        music.choose(tmp_path / "missing", "x")
    with pytest.raises(ValueError, match="no audio files"):
        music.choose(tmp_path, "x")
    with pytest.raises(ValueError, match="unknown mood"):
        music.choose(tmp_path, "x", mood="angry")


def test_a_market_crash_is_tense():
    text = "The market crashed and panic spread fast. Nobody expected the collapse."
    assert music.detect_mood(text) == "tense"
