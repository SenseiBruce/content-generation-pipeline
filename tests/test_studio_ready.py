"""The before-posting check: each fault is found, and a good video passes clean."""

import shutil
import subprocess

import pytest

import make_video
from studio import ready
from studio.media import MediaError

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

LOUD = "sine=f=300:d=6,volume=8dB"


def film(out, picture="testsrc2=s=1080x1920:r=30:d=6", sound=LOUD, extra=()):
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", picture]
    if sound:
        cmd += ["-f", "lavfi", "-i", sound, "-c:a", "aac"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", *extra, str(out)]
    subprocess.run(cmd, check=True)
    return out


@pytest.fixture(scope="module")
def good(tmp_path_factory):
    return film(tmp_path_factory.mktemp("ready") / "final.mp4")


def test_a_good_video_passes_with_nothing_to_say(good):
    report = ready.check(good)
    assert (report.problems, report.notes) == ([], [])
    assert report.facts.startswith("1080x1920, 6.0 s, 30 fps")
    assert "Ready to post" in ready.text(report)
    assert ready.check(good.parent).video == good  # a video's folder works too


@pytest.mark.parametrize(
    "picture,sound,words",
    [
        ("testsrc2=s=1080x1920:r=30:d=6,fade=in:st=1:d=0.1", LOUD, "opens on black for 1."),
        (
            "testsrc2=s=1080x1920:r=30:d=6,drawbox=c=black:t=fill:enable='between(t,2,3)'",
            LOUD,
            "Black picture at 2.0 to 3.",
        ),
        ("testsrc2=s=1080x1920:r=30:d=6", None, "no sound at all"),
        ("testsrc2=s=1080x1920:r=30:d=6", "anullsrc=d=6", "sound track is silent"),
        ("testsrc2=s=1080x1920:r=30:d=6", "sine=d=6,volume=-20dB", "Too quiet"),
        ("testsrc2=s=1080x1920:r=30:d=6", "sine=d=4,volume=8dB", "The sound stops 2.0 s before"),
        ("testsrc2=s=1920x1080:r=30:d=6", LOUD, "not upright"),
        ("testsrc2=s=360x640:r=30:d=6", LOUD, "look soft"),
        ("testsrc2=s=720x1280:r=5:d=181", "sine=d=181,volume=8dB", "over the 3 minutes"),
    ],
)
def test_each_fault_must_be_fixed(tmp_path, picture, sound, words):
    report = ready.check(film(tmp_path / "v.mp4", picture, sound))
    assert not report.ok
    assert any(words in p for p in report.problems), report.problems


@pytest.mark.parametrize(
    "picture,sound,words",
    [
        (
            "testsrc2=s=1080x1920:r=30:d=2,tpad=stop_mode=clone:stop_duration=4",
            LOUD,
            "Nothing moves at 2.0 to",
        ),
        (
            "testsrc2=s=1080x1920:r=30:d=6",
            "sine=d=6,volume=8dB:enable='lt(t,2)',volume=0:enable='gt(t,2)'",
            "No sound at 2.0 to",
        ),
        ("testsrc2=s=720x1280:r=30:d=6", LOUD, "small copy"),
        ("testsrc2=s=720x1280:r=5:d=61", "sine=d=61,volume=8dB", "famous song"),
        ("testsrc2=s=1080x1920:r=30:d=6", "sine=d=6,volume=30dB", "may crackle"),
    ],
)
def test_lesser_things_are_notes_only(tmp_path, picture, sound, words):
    report = ready.check(film(tmp_path / "v.mp4", picture, sound))
    assert any(words in n for n in report.notes), (report.notes, report.problems)


def test_a_short_fade_to_black_at_the_end_is_fine(tmp_path):
    out = film(tmp_path / "v.mp4", "testsrc2=s=1080x1920:r=30:d=6,fade=out:st=5:d=0.3")
    assert ready.check(out).problems == []


def test_a_phone_clip_stored_sideways_counts_as_upright(tmp_path):
    side = film(tmp_path / "side.mp4", "testsrc2=s=1920x1080:r=30:d=6")
    out = tmp_path / "phone.mp4"
    cmd = ["ffmpeg", "-loglevel", "error", "-display_rotation", "90", "-i", str(side)]
    if subprocess.run([*cmd, "-c", "copy", str(out)], capture_output=True).returncode:
        pytest.skip("this ffmpeg can't mark a video as turned")
    assert ready.check(out).facts.startswith("1080x1920")


def test_hevc_without_the_apple_tag_is_caught():
    picture = {"codec_name": "hevc", "codec_tag_string": "hev1", "pix_fmt": "yuv420p"}
    report = ready.Report(video=None)
    ready._check_file(report, picture, 1080, 1920, 30, 30)
    assert "iPhones" in report.problems[0]


def test_not_a_video(tmp_path):
    with pytest.raises(MediaError, match="no such video"):
        ready.check(tmp_path)
    (tmp_path / "x.mp4").write_text("hello")
    with pytest.raises(MediaError, match="not a video"):
        ready.check(tmp_path / "x.mp4")


def test_the_command_checks_every_video_and_says_if_one_fails(good, tmp_path, capsys):
    assert make_video.main(["--ready", str(good)]) == 0
    small = film(tmp_path / "bad.mp4", "testsrc2=s=360x640:r=30:d=6")
    assert make_video.main(["--ready", str(tmp_path / "gone.mp4"), str(small), str(good)]) == 1
    shown = capsys.readouterr()
    assert "FIX" in shown.out and "no such video" in shown.err
    assert shown.out.rstrip().endswith("for the story and the facts.")
