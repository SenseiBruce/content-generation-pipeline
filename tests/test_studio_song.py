import shutil
import subprocess
from pathlib import Path

import pytest

import add_song
import make_video
from studio import song
from studio.media import probe_duration, run_ffmpeg

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def _song(path: Path, drop: float = 20, seconds: float = 40, quiet: float = 0.05) -> Path:
    """Quiet, then loud from ``drop`` on, at 1 kHz."""
    run_ffmpeg(
        ["-f", "lavfi", "-i", f"sine=frequency=1000:duration={seconds}"]
        + ["-af", f"volume='if(lt(t,{drop}),{quiet},0.8)':eval=frame", str(path)]
    )
    return path


def _video(path: Path, seconds: float = 12, voice: bool = True) -> Path:
    """A 200 Hz "voice" that pauses between 5 and 8 seconds."""
    sound = ["-f", "lavfi", "-i", f"sine=frequency=200:duration={seconds}"] if voice else []
    level = ["-af", "volume='if(between(t,5,8),0,0.8)':eval=frame", "-c:a", "aac"] if voice else []
    run_ffmpeg(
        ["-f", "lavfi", "-i", f"color=c=black:s=64x64:d={seconds}:r=10", *sound, *level]
        + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    )
    return path


def _level(path: Path, at: float, freq: int, length: float = 1.0) -> float:
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-ss", str(at), "-t", str(length), "-i", str(path)]
    cmd += ["-af", f"bandpass=f={freq}:w=50,bandpass=f={freq}:w=50,volumedetect"]
    err = subprocess.run([*cmd, "-f", "null", "-"], capture_output=True, text=True).stderr
    line = next(x for x in err.splitlines() if "mean_volume" in x)
    return float(line.split("mean_volume:")[1].split("dB")[0])


def test_times():
    assert song.parse_time("42.5") == 42.5
    assert song.parse_time("1:05") == 65
    assert song.clock(65) == "1:05.0"
    assert song.clock(59.98) == "1:00.0"
    with pytest.raises(ValueError, match="not a time"):
        song.parse_time("soon")


def test_drop_is_the_biggest_rise_into_a_loud_part():
    quiet, middle, loud = [-40.0] * 100, [-25.0] * 100, [-10.0] * 100
    assert song.find_drop(quiet + loud) == 10
    # The first rise is bigger, but it leads to a part that is not loud.
    assert song.find_drop([-60.0] * 100 + middle + loud) == 20
    assert song.find_drop([-10.0] * 300) == 0
    assert song.find_drop([-10.0] * 20) == 0


def test_a_loud_roll_before_the_drop_is_not_the_drop():
    loud = [-40.0] * 100 + [-10.0] * 107  # the roll starts at 10.0 and is as loud as the drop
    bass = [-55.0] * 107 + [-12.0] * 100
    assert song.find_drop(loud) == 10
    assert song.find_drop(loud, bass) == 10.7


def test_song_starts_early_enough_or_comes_in_late(monkeypatch):
    monkeypatch.setattr(song, "levels", lambda *_, **__: [-40.0] * 200 + [-10.0] * 200)
    early = song.place(Path("x"), hit=6)
    assert (early.song_start, early.delay, early.drop) == (14, 0, 20)
    late = song.place(Path("x"), hit=25)
    assert (late.song_start, late.delay) == (0, 5)
    assert song.place(Path("x"), start=3).song_start == 3


@needs_ffmpeg
def test_drop_lands_on_the_hit_and_the_voice_stays_clear(tmp_path):
    video, track = _video(tmp_path / "reel.mp4"), _song(tmp_path / "track.wav")
    before = video.read_bytes()
    result = song.add(video, track, hit=6)
    out = result.preview
    assert out.name == "reel_song.mp4"
    assert probe_duration(out) == pytest.approx(12, abs=0.1)
    # In the pause the song jumps at the hit.
    assert _level(out, 6.3, 1000) - _level(out, 5.5, 1000, 0.4) > 15
    # Under speech it is at least 20 dB below the voice.
    assert _level(out, 9.5, 200) - _level(out, 9.5, 1000) >= 20
    assert video.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "reel.mp4",
        "reel_song.mp4",
        "reel_song.txt",
        "track.wav",
    ]
    note = result.note.read_text(encoding="utf-8")
    assert "Upload reel.mp4" in note and "0:14.0" in note and "WARNING" not in note


@needs_ffmpeg
def test_a_soft_build_does_not_leave_the_drop_too_loud(tmp_path):
    result = song.add(_video(tmp_path / "v.mp4"), _song(tmp_path / "t.wav", quiet=0.3), hit=10)
    assert _level(result.preview, 10.5, 200) - _level(result.preview, 10.5, 1000) >= 20


@needs_ffmpeg
def test_silent_video_and_song_that_comes_in_late(tmp_path):
    video = _video(tmp_path / "edit.mp4", voice=False)
    result = song.add(video, _song(tmp_path / "t.wav", drop=6), hit=9)
    assert result.placement.delay == pytest.approx(3, abs=0.2)
    assert _level(result.preview, 9.5, 1000) - _level(result.preview, 7, 1000) > 15
    assert _level(result.preview, 1, 1000) < -60


def test_note_warns_over_a_minute(tmp_path):
    at = song.Placement(10, 0, 20, 10)
    text = song.posting_note(tmp_path / "a.mp4", tmp_path / "b.mp3", at, 63)
    assert "WARNING" in text and "63s" in text
    assert "WARNING" not in song.posting_note(tmp_path / "a.mp4", tmp_path / "b.mp3", at, 60)


@needs_ffmpeg
def test_wrong_inputs_say_why(tmp_path, capsys):
    video, track = _video(tmp_path / "v.mp4"), _song(tmp_path / "t.wav")
    for args, reason in (
        ([str(video), str(tmp_path / "no.mp3")], "song not found"),
        ([str(tmp_path / "no.mp4"), str(track)], "video not found"),
        ([str(video), str(track), "--hit", "30"], "nothing can land"),
        ([str(video), str(track), "--start", "50"], "over before"),
        ([str(video), str(track), "--hit", "2", "--start", "5"], "not both"),
    ):
        assert add_song.main(args) == 1
        assert reason in capsys.readouterr().err


def test_make_video_refuses_a_bad_song_before_rendering(tmp_path, capsys):
    script = tmp_path / "s.txt"
    script.write_text("They won the final.")
    assert make_video.main([str(script), "--song", str(tmp_path / "no.mp3")]) == 2
    assert "song not found" in capsys.readouterr().err
    track = tmp_path / "t.mp3"
    track.write_bytes(b"x")
    assert make_video.main([str(script), "--song", str(track), "--music", str(track)]) == 2
    assert "--music" in capsys.readouterr().err
