"""Small copies for sending: under the limit, playable on a phone, original untouched."""

import json
import shutil
import subprocess

import pytest

import make_video
from studio import phone_copy
from studio.media import MediaError

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.fixture(scope="module")
def noisy(tmp_path_factory):
    """Three seconds that are hard to squeeze: noise, 360x640, with a tone."""
    out = tmp_path_factory.mktemp("v") / "my reel's cut.mp4"
    cmd = ["ffmpeg", "-loglevel", "error", "-f", "lavfi"]
    cmd += ["-i", "testsrc2=s=360x640:r=30:d=3,noise=alls=60:allf=t"]
    cmd += ["-f", "lavfi", "-i", "sine=d=3", "-c:v", "libx264", "-preset", "ultrafast"]
    subprocess.run([*cmd, "-crf", "12", "-c:a", "aac", str(out)], check=True)
    return out


def streams(path):
    cmd = ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)]
    found = json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)
    return {s["codec_type"]: s for s in found["streams"]}


@pytest.mark.parametrize("codec,name,tag", [("hevc", "hevc", "hvc1"), ("h264", "h264", "avc1")])
def test_the_copy_is_under_the_limit_and_the_original_stays(noisy, codec, name, tag):
    if codec == "hevc" and not phone_copy._has_encoder("ffmpeg", "libx265"):
        pytest.skip("this ffmpeg has no libx265")
    before = noisy.read_bytes()
    assert len(before) > 1_000_000
    copy = phone_copy.make(noisy, 0.3, codec)
    assert copy.name == "my reel's cut_phone.mp4"
    assert 150_000 < copy.stat().st_size <= 300_000
    found = streams(copy)
    assert (found["video"]["codec_name"], found["video"]["codec_tag_string"]) == (name, tag)
    assert (found["video"]["width"], found["video"]["height"]) == (360, 640)  # never enlarged
    assert abs(float(found["audio"]["duration"]) - 3) < 0.2
    assert noisy.read_bytes() == before
    assert {p.name for p in noisy.parent.iterdir()} == {noisy.name, copy.name}


def test_a_video_that_is_small_already_is_copied_as_it_is(noisy):
    copy = phone_copy.make(noisy, 100)
    assert copy.read_bytes() == noisy.read_bytes()


def test_without_hevc_it_makes_h264(noisy, monkeypatch):
    monkeypatch.setattr(phone_copy, "_has_encoder", lambda *a: False)
    assert streams(phone_copy.make(noisy, 0.3))["video"]["codec_name"] == "h264"


def test_frame_size_follows_the_bits_there_are():
    assert phone_copy.pick_size("hevc", 1080, 800) == 1080
    assert phone_copy.pick_size("hevc", 1080, 400) == 720
    assert phone_copy.pick_size("hevc", 1080, 100) == 540
    assert phone_copy.pick_size("hevc", 720, 5000) == 720
    assert phone_copy.pick_size("hevc", 480, 5000) == 480


def test_what_cannot_work_says_why(noisy, tmp_path, capsys):
    with pytest.raises(MediaError, match="--phone-mb"):
        phone_copy.make(noisy, 0.02)
    (tmp_path / "a.mp4").write_text("not a video")
    for path in (tmp_path / "a.mp4", tmp_path, tmp_path / "none.mp4"):
        assert make_video.main(["--phone-copy", str(path)]) == 1
        assert "error:" in capsys.readouterr().err


def test_a_finished_videos_folder(noisy, tmp_path, capsys):
    shutil.copyfile(noisy, tmp_path / "final.mp4")
    assert make_video.main(["--phone-copy", str(tmp_path), "--phone-mb", "0.4"]) == 0
    assert "final_phone.mp4 (0." in capsys.readouterr().out
