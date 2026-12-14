import shutil
import subprocess
from pathlib import Path

import pytest

from studio import assemble
from studio.media import measure_loudness, run_ffmpeg

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def _tone(path: Path, seconds: float, freq: int, volume: float) -> Path:
    run_ffmpeg(
        ["-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}"]
        + ["-af", f"volume={volume}", "-ar", "48000", "-ac", "2", str(path)]
    )
    return path


def _speech_like(path: Path) -> Path:
    """Two seconds of tone, one of silence, three of tone: a voice with a pause."""
    run_ffmpeg(
        ["-f", "lavfi", "-i", "sine=frequency=300:duration=6"]
        + ["-af", "volume='if(between(t,2,3),0,0.3)':eval=frame", "-ar", "48000", "-ac", "2"]
        + [str(path)]
    )
    return path


def _video(path: Path, seconds: float) -> Path:
    run_ffmpeg(
        ["-f", "lavfi", "-i", f"color=c=black:s=320x240:d={seconds}:r=30"]
        + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    )
    return path


def _mean_volume(path: Path, start: float, length: float) -> float:
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-ss", str(start), "-t", str(length)]
    cmd += ["-i", str(path), "-af", "volumedetect", "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True).stderr
    line = next(x for x in err.splitlines() if "mean_volume" in x)
    return float(line.split("mean_volume:")[1].split("dB")[0])


def test_loudness_target_from_env(monkeypatch):
    monkeypatch.delenv("STUDIO_LOUDNESS", raising=False)
    assert assemble.loudness_target() == -14.0
    monkeypatch.setenv("STUDIO_LOUDNESS", "off")
    assert assemble.loudness_target() is None
    monkeypatch.setenv("STUDIO_LOUDNESS", "-16")
    assert assemble.loudness_target() == -16.0
    monkeypatch.setenv("STUDIO_LOUDNESS", "-80")
    assert assemble.loudness_target() == -31.0
    monkeypatch.setenv("STUDIO_LOUDNESS", "loud")
    assert assemble.loudness_target() == -14.0


@needs_ffmpeg
def test_measure_loudness_skips_silence(tmp_path: Path):
    silent = tmp_path / "silent.wav"
    run_ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "2", str(silent)])
    assert measure_loudness(silent) is None


@needs_ffmpeg
def test_quiet_voice_is_brought_to_target(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("STUDIO_LOUDNESS", raising=False)
    voice = _tone(tmp_path / "voice.wav", 4, 440, 0.02)  # far too quiet
    video = _video(tmp_path / "v.mp4", 4)
    report: dict = {}
    out = assemble.mux(video, voice, tmp_path / "clean.mp4", report=report)
    assert report["normalized"] is True and report["measured_lufs"] < -30
    after = measure_loudness(out)
    assert after is not None and abs(after["input_i"] - -14.0) < 1.0
    assert after["input_tp"] <= -1.0
    assert not list(tmp_path.glob(".*_mix.wav"))


@needs_ffmpeg
def test_loudness_off_leaves_level_alone(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("STUDIO_LOUDNESS", "off")
    voice = _tone(tmp_path / "voice.wav", 3, 440, 0.02)
    report: dict = {}
    out = assemble.mux(_video(tmp_path / "v.mp4", 3), voice, tmp_path / "c.mp4", report=report)
    assert report == {
        "target_lufs": None,
        "measured_lufs": None,
        "normalized": False,
        "music_ducked": False,
    }
    after = measure_loudness(out)
    assert after is not None and after["input_i"] < -30


@needs_ffmpeg
@pytest.mark.parametrize("duck", ["1", "0"])
def test_music_ducks_under_the_voice(tmp_path: Path, monkeypatch, duck):
    monkeypatch.setenv("STUDIO_LOUDNESS", "off")
    monkeypatch.setenv("STUDIO_MUSIC_DUCK", duck)
    voice = _speech_like(tmp_path / "voice.wav")
    music = _tone(tmp_path / "music.wav", 1, 2000, 0.5)  # loops under the 6s voice
    mixed = assemble.mix_audio(voice, tmp_path / "mix.wav", music, music_volume=0.5)
    # The music's level under the voice against in the pause, filtered to the music's pitch.
    band = "bandpass=f=2000:width_type=q:w=4"
    only_music = tmp_path / "music_only.wav"
    run_ffmpeg(["-i", str(mixed), "-af", ",".join([band] * 3), str(only_music)])
    under_voice = _mean_volume(only_music, 0.5, 1.0)
    in_pause = _mean_volume(only_music, 2.4, 0.4)
    if duck == "1":
        assert under_voice < in_pause - 6
    else:
        assert abs(under_voice - in_pause) < 1.5
