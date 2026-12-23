"""Caption looks, and changing the look of a finished video without paying again."""

import json
import re
import shutil
from pathlib import Path

import pytest

import make_video
from studio import captions, recaption, visuals, voice
from studio.models import RESOLUTIONS, WordTiming

WORDS = [
    WordTiming(text=t, start=i * 0.4, end=i * 0.4 + 0.35)
    for i, t in enumerate("Gold hit {a} record. Why?".split())
]
TALL, WIDE = (1080, 1920), (1920, 1080)


def _style(ass: str) -> list[str]:
    return re.search(r"^Style: Caption,(.*)$", ass, re.MULTILINE).group(1).split(",")


def _lines(ass: str) -> list[str]:
    """What each caption line shows, without its styling."""
    found = re.findall(r"^Dialogue: 0,.*?,,0,0,0,,(.*)$", ass, re.MULTILINE)
    return [re.sub(r"\{[^}]*\}", "", text) for text in found]


@pytest.fixture(autouse=True)
def no_caption_settings(monkeypatch):
    for name in ("LOOK", "WORDS", "FONT"):
        monkeypatch.delenv(f"STUDIO_CAPTION_{name}", raising=False)


def test_the_default_look_is_exactly_todays():
    tail = "&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,"
    tall, wide = captions.build_ass(WORDS, TALL), captions.build_ass(WORDS, WIDE)
    assert f"Style: Caption,Montserrat ExtraBold,86,{tail}6,2,2,60,60,537,1\n" in tall
    assert f"Style: Caption,Montserrat ExtraBold,64,{tail}4,2,2,60,60,86,1\n" in wide
    first = r"{\c&H0000E5FF&\fscx108\fscy108}GOLD{\c&H00FFFFFF&\fscx100\fscy100} HIT (A)"
    assert f"Dialogue: 0,0:00:00.00,0:00:00.40,Caption,,0,0,0,,{first}\n" in tall
    assert _lines(wide)[0] == "Gold hit (a) record."
    assert captions.build_ass(WORDS, TALL, look="classic") == tall


@pytest.mark.parametrize("size", [TALL, WIDE])
def test_every_look_is_different_and_keeps_every_word(size):
    seen = set()
    for name in captions.LOOKS:
        ass = captions.build_ass(WORDS, size, look=name)
        assert len(_lines(ass)) == len(WORDS)
        assert "gold" in _lines(ass)[0].lower() and "why?" in _lines(ass)[-1].lower()
        assert "{a}" not in ass  # brackets in the script never become styling
        seen.add(ass)
    assert len(seen) == len(captions.LOOKS) >= 4


def test_looks_vary_case_words_position_and_box():
    ass = {name: captions.build_ass(WORDS, TALL, look=name) for name in captions.LOOKS}
    assert _lines(ass["punch"])[0] == "GOLD" and _lines(ass["calm"])[0] == "Gold hit (a) record."
    assert _style(ass["boxed"])[14] == "4" and _style(ass["classic"])[14] == "1"
    assert _style(ass["punch"])[17] == "5"  # middle of the frame


def test_a_long_word_is_shrunk_to_fit():
    long = [WordTiming(text="Internationalization", start=0, end=1)]
    size = int(re.search(r"\\fs(\d+)", captions.build_ass(long, TALL, look="punch")).group(1))
    assert size < int(_style(captions.build_ass(long, TALL, look="punch"))[1])
    assert r"\fs8" not in captions.build_ass(WORDS[:1], TALL, look="punch")


def test_the_older_settings_still_win(monkeypatch):
    monkeypatch.setenv("STUDIO_CAPTION_WORDS", "2")
    monkeypatch.setenv("STUDIO_CAPTION_FONT", "Futura")
    for name in captions.LOOKS:
        ass = captions.build_ass(WORDS, TALL, look=name)
        assert _style(ass)[0] == "Futura" and len(_lines(ass)[0].split()) == 2


def test_a_look_from_the_settings_and_a_wrong_one(monkeypatch):
    monkeypatch.setenv("STUDIO_CAPTION_LOOK", "boxed")
    assert captions.pick_look("").name == "boxed" and captions.pick_look("calm").name == "calm"
    monkeypatch.setenv("STUDIO_CAPTION_LOOK", "nope")
    with pytest.raises(captions.LookError, match="boxed"):
        captions.pick_look("")


# ── A finished video ─────────────────────────────────────────────────────

SCRIPT = """Title: Tiny Test
Scene 1
Voiceover: The light never sleeps.
On-screen text: Always on

Scene 2
Voiceover: Ships trust it.
"""


@pytest.fixture
def video(tmp_path: Path, monkeypatch):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    monkeypatch.setitem(RESOLUTIONS, "9:16", (216, 384))
    script = tmp_path / "s.txt"
    script.write_text(SCRIPT, encoding="utf-8")
    flags = ["--tts", "silent", "--images", "placeholder", "--animate", "kenburns", "--no-llm"]
    flags += ["--no-thumbnail"]
    assert make_video.main([str(script), *flags, "--out", str(tmp_path)]) == 0
    folder = tmp_path / "tiny-test"

    def forbidden(*args, **kwargs):
        raise AssertionError("changing the captions must not make anything")

    monkeypatch.setattr(voice, "synthesize", forbidden)
    monkeypatch.setattr(visuals, "generate_image", forbidden)
    monkeypatch.setattr(visuals, "animate_image", forbidden)
    return folder


def _change(folder: Path, look: str) -> int:
    return make_video.main(["--recaption", str(folder), "--caption-look", look])


def test_a_finished_video_gets_new_captions_only(video, capsys):
    before = {p.name: p.read_bytes() for p in video.iterdir() if p.is_file()}
    assert _change(video, "boxed") == 0
    assert str(video / "final.mp4") in capsys.readouterr().out
    after = {p.name: p.read_bytes() for p in video.iterdir() if p.is_file()}
    changed = {name for name in after if after[name] != before.get(name)}
    assert changed == {"final.mp4", "captions.ass", "plan.json"} and after.keys() == before.keys()
    ass = after["captions.ass"].decode()
    assert _style(ass)[14] == "4" and "Always on" in ass
    # And back again: the very same captions as the first render.
    assert _change(video, "classic") == 0
    assert (video / "captions.ass").read_bytes() == before["captions.ass"]


def test_the_look_is_remembered_by_the_next_render(video, monkeypatch):
    assert _change(video, "calm") == 0
    monkeypatch.undo()
    monkeypatch.setitem(RESOLUTIONS, "9:16", (216, 384))
    flags = ["--tts", "silent", "--images", "placeholder", "--animate", "kenburns", "--no-llm"]
    argv = ["--from-plan", str(video / "plan.json"), *flags, "--no-thumbnail"]
    assert make_video.main(argv) == 0
    assert "Helvetica Neue" in (video / "captions.ass").read_text()


def test_a_sample_changes_too(video):
    sample = video / "sample"
    sample.mkdir()
    for name in ("timeline.json", "clean.mp4", "final.mp4", "plan.json"):
        shutil.move(video / name, sample / name)
    shutil.copy(sample / "plan.json", video / "plan.json")
    assert _change(video, "boxed") == 0  # only a sample was made so far
    assert "Boxed" not in (sample / "captions.ass").read_text()
    assert _style((sample / "captions.ass").read_text())[14] == "4"
    assert json.loads((video / "plan.json").read_text())["caption_look"] == "boxed"


def test_a_failure_leaves_the_video_as_it_was(video, monkeypatch, capsys):
    before = {p.name: p.read_bytes() for p in video.iterdir() if p.is_file()}

    def broken(source, ass, out):
        out.write_bytes(b"half")
        raise recaption.MediaError("ffmpeg failed")

    monkeypatch.setattr(recaption.assemble, "burn_captions", broken)
    assert _change(video, "boxed") == 1
    assert {p.name: p.read_bytes() for p in video.iterdir() if p.is_file()} == before


def test_what_cannot_be_changed_is_explained(video, tmp_path, monkeypatch, capsys):
    (tmp_path / "empty").mkdir()
    assert _change(tmp_path / "empty", "boxed") == 1
    assert "no finished video" in capsys.readouterr().err
    voices = [p for p in (video / "assets").glob("voice_*.json")]
    voices[0].unlink()
    assert _change(video, "boxed") == 1
    assert "--from-plan" in capsys.readouterr().err
    monkeypatch.setattr(recaption, "can_burn_captions", lambda: False)
    assert _change(video, "boxed") == 1
    assert "libass" in capsys.readouterr().err


def test_a_wrong_look_in_the_plan_stops_before_paying(video, capsys):
    plan = json.loads((video / "plan.json").read_text())
    plan["caption_look"] = "nope"
    (video / "plan.json").write_text(json.dumps(plan))
    argv = ["--from-plan", str(video / "plan.json"), "--tts", "silent", "--images", "placeholder"]
    assert make_video.main([*argv, "--animate", "kenburns", "--no-llm"]) == 1
    assert "nope" in capsys.readouterr().err
