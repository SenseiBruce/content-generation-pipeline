"""Your own picture for a scene: free, kept, and never lost."""

import json
import shutil
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

import make_video
from studio import own_picture, run, visuals
from studio.models import RESOLUTIONS, Scene, VideoPlan

SCRIPT = """Title: Tiny Test
Scene 1
Voiceover: The light never sleeps.

Scene 2
Voiceover: Ships trust it with their lives.
"""
RED, BLUE, GREEN = (220, 20, 20), (20, 20, 220), (20, 200, 20)


def _bytes(img: Image.Image, kind: str = "PNG", **extra) -> bytes:
    out = BytesIO()
    img.save(out, kind, **extra)
    return out.getvalue()


def _near(got, want, slack=30):
    return all(abs(a - b) <= slack for a, b in zip(got, want))


# ── Reading the file ─────────────────────────────────────────────────────


def _prepared(data: bytes, aspect="9:16") -> Image.Image:
    return Image.open(BytesIO(own_picture.prepare(data, aspect)))


def test_a_sideways_phone_photo_is_turned_upright():
    photo = Image.new("RGB", (1600, 900), RED)
    photo.paste(BLUE, (0, 0, 800, 900))  # left half blue: the top once turned
    exif = Image.Exif()
    exif[0x0112] = 6  # turn 90 degrees clockwise to view
    out = _prepared(_bytes(photo, "JPEG", exif=exif))
    assert out.size == (1080, 1920)
    assert _near(out.getpixel((540, 100)), BLUE) and _near(out.getpixel((540, 1800)), RED)


def test_a_picture_of_another_shape_is_shown_whole():
    wide = Image.new("RGB", (1600, 900), GREEN)
    wide.paste(RED, (0, 0, 80, 900))
    wide.paste(BLUE, (1520, 0, 1600, 900))
    out = _prepared(_bytes(wide))
    assert out.size == (1080, 1920)
    assert _near(out.getpixel((10, 960)), RED) and _near(out.getpixel((1070, 960)), BLUE)
    assert out.getpixel((540, 20)) != (0, 0, 0)  # its own blurred copy, not black bars


def test_a_nearly_right_shape_fills_the_frame():
    photo = Image.new("RGB", (900, 1200), GREEN)  # 3:4, as phones take them
    out = _prepared(_bytes(photo))
    assert _near(out.getpixel((2, 2)), GREEN, 6) and _near(out.getpixel((1077, 1917)), GREEN, 6)


@pytest.mark.parametrize("size", [(3000, 1), (1, 3000), (1, 1)])
def test_extreme_shapes_still_work(size):
    assert _prepared(_bytes(Image.new("RGB", size, RED)), "16:9").size == (1920, 1080)


def test_see_through_parts_become_white():
    logo = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    logo.paste((*RED, 255), (400, 800, 700, 1100))
    out = _prepared(_bytes(logo))
    assert out.mode == "RGB" and _near(out.getpixel((10, 10)), (255, 255, 255))
    assert _near(out.getpixel((550, 950)), RED)


@pytest.mark.parametrize("mode", ["L", "P", "CMYK", "I;16", "1"])
def test_unusual_colour_modes(mode):
    kind = "JPEG" if mode == "CMYK" else "PNG"
    img = Image.new("RGB", (108, 192), (128, 128, 128)).convert(mode if mode != "I;16" else "L")
    if mode == "I;16":
        img = Image.new("I;16", (108, 192), 128 * 256)
    pixel = _prepared(_bytes(img, kind)).getpixel((500, 900))
    assert mode == "1" or _near(pixel, (128, 128, 128))


@pytest.mark.parametrize(
    "data, words",
    [
        (b"", "not a picture"),
        (b"%PDF-1.7 hello", "not a picture"),
        (b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00", "HEIC"),
        (_bytes(Image.effect_noise((400, 400), 90), "PNG")[:5000], "damaged"),
    ],
)
def test_files_that_cannot_be_used_are_explained(data, words):
    with pytest.raises(own_picture.PictureError, match=words):
        own_picture.prepare(data, "9:16")


def test_a_huge_picture_is_refused_before_it_is_opened(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(own_picture.PictureError, match="too large"):
        own_picture.prepare(_bytes(Image.new("RGB", (100, 100))), "9:16")


# ── From the command line ────────────────────────────────────────────────


@pytest.fixture
def studio(tmp_path: Path, monkeypatch):
    """A planned two-scene video. Drawing with "openai" (a priced provider) is counted."""
    drawn: list[str] = []

    def draw(prompt, aspect, out):
        drawn.append(prompt)
        visuals._placeholder(prompt, aspect, out)

    monkeypatch.setitem(visuals.IMAGE_PROVIDERS, "openai", draw)
    monkeypatch.delenv("STUDIO_MAX_COST", raising=False)
    script = tmp_path / "s.txt"
    script.write_text(SCRIPT, encoding="utf-8")
    flags = ["--tts", "silent", "--images", "openai", "--animate", "kenburns", "--no-llm"]
    flags += ["--no-thumbnail"]
    folder = tmp_path / "tiny-test"

    def script_run(*extra):
        return make_video.main([str(script), *flags, "--out", str(tmp_path), *extra])

    def again(*extra):
        return make_video.main(["--from-plan", str(folder / "plan.json"), *flags, *extra])

    assert script_run("--plan-only") == 0
    for name, colour in (("red", RED), ("blue", BLUE)):
        Image.new("RGB", (1080, 1920), colour).save(tmp_path / f"{name}.png")
    return folder, again, script_run, drawn


def _picture(folder: Path, scene: int) -> str:
    return json.loads((folder / "plan.json").read_text())["scenes"][scene - 1]["own_picture"]


def _colour(folder: Path, name: str):
    return Image.open(folder / "assets" / name).getpixel((500, 900))


def test_it_replaces_the_ai_picture_for_free_and_is_kept(studio, tmp_path):
    folder, again, script_run, drawn = studio
    assert again("--storyboard", "--picture", f"2={tmp_path / 'red.png'}") == 0
    assert len(drawn) == 1  # only scene 1
    name = _picture(folder, 2)
    assert _near(_colour(folder, name), RED) and "Your own picture" in (
        folder / "storyboard.html"
    ).read_text("utf-8")
    # The original can go: the video has its own copy, and later runs keep using it.
    (tmp_path / "red.png").unlink()
    moved = folder.rename(tmp_path / "moved")
    moved.rename(folder)
    assert again("--storyboard") == 0 and script_run("--storyboard") == 0
    assert len(drawn) == 1 and _picture(folder, 2) == name


def test_it_costs_nothing_in_the_estimate_and_the_limit(studio, tmp_path, capsys):
    folder, again, _, drawn = studio
    red = tmp_path / "red.png"
    assert again("--estimate", "--picture", f"1={red}") == 0
    assert "images: $0.06" in capsys.readouterr().out
    assert _picture(folder, 1) == "" and not (folder / "assets").exists()  # only asked
    assert again("--storyboard", "--max-cost", "0.1") == 3
    assert again("--storyboard", "--max-cost", "0.1", "--picture", f"1={red}") == 0
    assert again("--estimate", "--picture", f"2={red}") == 0
    assert "Estimated cost from scratch: $0.00" in capsys.readouterr().out


def test_removing_it_goes_back_to_the_ai_picture(studio, tmp_path):
    folder, again, _, drawn = studio
    assert again("--storyboard", "--picture", f"2={tmp_path / 'red.png'}") == 0
    name = _picture(folder, 2)
    assert again("--storyboard", "--remove-picture", "2") == 0
    assert _picture(folder, 2) == "" and len(drawn) == 2
    assert (folder / "assets" / name).exists()  # his picture is not thrown away


def test_redo_never_touches_it(studio, tmp_path, capsys):
    folder, again, _, drawn = studio
    assert again("--storyboard", "--picture", f"2={tmp_path / 'red.png'}") == 0
    name = _picture(folder, 2)
    capsys.readouterr()
    assert again("--storyboard", "--redo", "2") == 2
    err = capsys.readouterr().err
    assert "your own picture" in err and "--remove-picture 2" in err
    # Taken off the plan but still the last picture on record: a redo leaves the file alone.
    assert again("--plan-only", "--remove-picture", "2") == 0
    assert again("--storyboard", "--redo", "2") == 0
    assert (folder / "assets" / name).exists() and len(drawn) == 2


def test_an_edited_or_fresh_script_keeps_it_where_the_words_are_the_same(studio, tmp_path):
    folder, again, script_run, _ = studio
    assert again("--plan-only", "--picture", f"2={tmp_path / 'red.png'}") == 0
    name = _picture(folder, 2)
    assert script_run("--plan-only", "--fresh") == 0 and _picture(folder, 2) == name
    (tmp_path / "s.txt").write_text(SCRIPT.replace("never sleeps", "is on"), encoding="utf-8")
    assert script_run("--plan-only") == 0
    assert _picture(folder, 1) == "" and _picture(folder, 2) == name
    # Fitted to a tall video, it would be wrong in a wide one.
    assert script_run("--plan-only", "--aspect", "16:9") == 0 and _picture(folder, 2) == ""


def test_mistakes_change_nothing(studio, tmp_path, capsys):
    folder, again, _, drawn = studio
    before = (folder / "plan.json").read_text()
    (tmp_path / "notes.txt").write_text("hello")
    for extra, words in (
        (["--picture", str(tmp_path / "red.png")], "--picture 3=photo.jpg"),
        (["--picture", f"9={tmp_path / 'red.png'}"], "no scene 9"),
        (["--picture", f"1={tmp_path / 'nope.png'}"], "nope.png"),
        (["--picture", f"1={tmp_path / 'notes.txt'}"], "not a picture"),
        (["--remove-picture", "1"], "has no picture of yours"),
        (["--remove-picture", "one"], "scene numbers"),
    ):
        assert again("--storyboard", *extra) == 2
        assert words in capsys.readouterr().err
    assert (folder / "plan.json").read_text() == before and drawn == []


def test_a_missing_file_stops_before_anything_is_paid_for(studio, tmp_path, capsys):
    folder, again, _, drawn = studio
    assert again("--plan-only", "--picture", f"2={tmp_path / 'red.png'}") == 0
    (folder / "assets" / _picture(folder, 2)).unlink()
    for extra in (["--storyboard"], []):
        assert again(*extra) == 1
        assert "scene 2" in capsys.readouterr().err.lower()
    assert drawn == []


@pytest.mark.parametrize("name", ["../plan.json", "/etc/hosts", ".."])
def test_the_plan_can_only_name_a_file_in_assets(tmp_path, name):
    plan = VideoPlan(scenes=[Scene(id=1, narration="x", own_picture=name)])
    (tmp_path / "assets").mkdir()
    (tmp_path / "plan.json").write_text("{}")
    with pytest.raises(own_picture.PictureError):
        own_picture.check(plan, tmp_path / "assets")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_render_uses_it_for_motion_thumbnail_and_cost(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    monkeypatch.setitem(RESOLUTIONS, "9:16", (216, 384))
    animated: list[str] = []

    def animate(image, prompt, duration, scene_id, aspect, out_dir, provider="fal"):
        animated.append(image.name)
        raise RuntimeError("no credit")

    monkeypatch.setattr(visuals, "animate_image", animate)
    thumbs: list[str] = []
    monkeypatch.setattr(run, "_make_thumbnail", lambda plan, image, *a: thumbs.append(image.name))
    plan = VideoPlan(title="T", scenes=[Scene(id=1, narration="Hello there.", visual_prompt="v")])
    opts = run.Options(tts="silent", images="openai", animate="fal", captions=False)
    names = []
    for colour in (RED, BLUE):
        data = _bytes(Image.new("RGB", (216, 384), colour))
        own_picture.attach(plan, 1, data, tmp_path / "assets")
        result = run.render(plan, tmp_path, opts)
        names.append(plan.scenes[0].own_picture)
    # A clip is cached by its picture's name, so a changed picture gets a new one.
    assert names[0] != names[1] and animated == names and thumbs == names
    cost = json.loads((tmp_path / "cost.json").read_text())
    images = [i for i in cost["items"] if i["stage"] == "images"]
    assert [(i["provider"], i["cost"]) for i in images] == [("own", 0.0)]
    assert result.cost["unpriced"] == []
    timeline = json.loads((tmp_path / "timeline.json").read_text())
    assert timeline["scenes"][0]["assets"]["image"] == names[1]
