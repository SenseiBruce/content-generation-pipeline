"""The studio page in a real browser: every click a person makes to use their own picture.

Needs Playwright and a browser, which only the ``browser`` job in CI installs; without
Playwright these tests are skipped. ``STUDIO_TEST_BROWSER=chrome`` uses installed Chrome.
The page runs the real commands, with stand-ins for everything a provider would make.
"""

import io
import json
import os
import re
import subprocess
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

from studio import parser, ui

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect
pytestmark = pytest.mark.enable_socket  # only this computer: the page and its browser

SCRIPT = """Title: Light Test
Scene 1
Voiceover: The light never sleeps.

Scene 2
Voiceover: Ships trust it with their lives.
"""
KEYS = ["OPENROUTER", "GEMINI", "KLING", "RUNWARE", "FAL", "OPENAI", "ELEVENLABS"]
RED, BLUE = (220, 20, 20), (20, 20, 220)
SLOW = 120_000  # a command that renders


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        started = p.chromium.launch(channel=os.getenv("STUDIO_TEST_BROWSER") or None)
        yield started
        started.close()


@pytest.fixture
def studio(tmp_path: Path, monkeypatch, browser):
    """The page, open in the browser, and the folder its videos go to."""
    for key in KEYS:  # empty, not unset: a .env on this computer must not fill them in
        monkeypatch.setenv(f"{key}_KEY" if key == "FAL" else f"{key}_API_KEY", "")
    monkeypatch.setenv("KLING_ACCESS_KEY", "")
    monkeypatch.setenv("STUDIO_TTS", "silent")
    monkeypatch.setenv("STUDIO_IMAGES", "placeholder")
    monkeypatch.setenv("STUDIO_ANIMATE", "kenburns")
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    out = tmp_path / "videos"
    app = ui.Studio(out)
    server = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(app, "t0ken"))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page = browser.new_page()
    broken: list[str] = []
    page.on("pageerror", lambda error: broken.append(str(error)))
    page.goto(f"http://127.0.0.1:{server.server_address[1]}/")
    yield page, out / "light-test"
    page.close()
    if app.job.running():
        app.job.stop()
        app.job.process.wait(60)
    server.shutdown()
    server.server_close()
    assert broken == []


def photo(path: Path) -> Path:
    """A phone photo stored on its side: upright, it is red on top and blue below."""
    upright = Image.new("RGB", (450, 800), RED)
    upright.paste(BLUE, (0, 400, 450, 800))
    turned = Image.Exif()
    turned[0x0112] = 6  # "turn me a quarter clockwise to view"
    upright.rotate(90, expand=True).save(path, "JPEG", exif=turned)
    return path


def near(pixel, colour) -> bool:
    return all(abs(a - b) < 60 for a, b in zip(pixel, colour))


def is_the_photo(image: Image.Image) -> bool:
    rgb = image.convert("RGB")
    x = rgb.width // 2
    top, bottom = rgb.getpixel((x, rgb.height // 5)), rgb.getpixel((x, rgb.height * 4 // 5))
    return near(top, RED) and near(bottom, BLUE)


def shown(page, scene) -> Image.Image:
    """The picture the scene card has really loaded."""
    picture = scene.locator("img")
    picture.scroll_into_view_if_needed()
    page.wait_for_function("i => i.complete && i.naturalWidth > 0", arg=picture.element_handle())
    return Image.open(io.BytesIO(page.request.get(picture.evaluate("i => i.src")).body()))


def choose(page, scene, button: str, file: Path) -> None:
    with page.expect_file_chooser() as opened:
        scene.get_by_role("button", name=button).click()
    opened.value.set_files(file)


def lay_out(page):
    page.get_by_label("Script").fill(SCRIPT)
    page.get_by_role("button", name="Show the scenes first").click()
    scenes = page.locator(".scene")
    expect(scenes).to_have_count(2, timeout=SLOW)
    expect(page.locator("#job-label")).to_have_text("Laying out the scenes: done", timeout=SLOW)
    return scenes


def test_your_own_picture_from_the_button_to_the_video(studio, tmp_path):
    page, folder = studio
    scene = lay_out(page).first
    expect(scene.get_by_text("No picture yet")).to_be_visible()

    choose(page, scene, "Use my own picture", photo(tmp_path / "me.jpg"))
    expect(scene.get_by_role("button", name="Use another file")).to_be_visible()
    assert is_the_photo(shown(page, scene))

    page.get_by_role("button", name="Sample scene 1").click()
    expect(page.locator("video")).to_be_visible(timeout=SLOW)
    expect(page.locator("#job-label")).to_have_text(
        "Making a sample of the first scene: done", timeout=SLOW
    )
    frame = tmp_path / "frame.png"
    clip = folder / "sample" / "clean.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", "0.5", "-i", clip, "-frames:v", "1", frame], check=True
    )
    assert is_the_photo(Image.open(frame))

    scene.get_by_role("button", name="Use an AI picture").click()
    expect(scene.get_by_role("button", name="Use my own picture")).to_be_visible(timeout=SLOW)
    expect(scene.get_by_role("button", name="Try another")).to_be_enabled(timeout=SLOW)
    assert not is_the_photo(shown(page, scene))
    plan = json.loads((folder / "plan.json").read_text())
    assert plan["scenes"][0]["own_picture"] == ""
    assert list((folder / "assets").glob("own_01_*.jpg")), "the picture itself is never deleted"


def test_a_file_that_is_no_picture_is_refused_in_words(studio, tmp_path):
    page, folder = studio
    scene = lay_out(page).first
    notes = tmp_path / "notes.jpg"
    notes.write_text("not a picture")
    choose(page, scene, "Use my own picture", notes)
    expect(page.get_by_role("alert")).to_contain_text("not a picture")
    expect(scene.get_by_role("button", name="Use my own picture")).to_be_visible()
    assert not list(folder.glob("assets/own_*"))


def test_a_finished_video_is_checked_by_itself_and_made_ready_to_post(studio):
    page, folder = studio
    lay_out(page)
    page.get_by_label("Movement").select_option("kenburns")
    page.get_by_role("button", name="Make the video").click()
    label = page.locator("#job-label")
    expect(label).to_have_text("Making the video: done", timeout=SLOW)
    # The stand-in voice is silence, so the check, which nobody asked for, must say so.
    expect(page.get_by_text("Fix this before you post")).to_be_visible(timeout=SLOW)
    expect(page.get_by_text("The sound track is silent.")).to_be_visible()
    expect(page.get_by_label("Movement")).to_have_value("kenburns")

    page.get_by_role("button", name="Make a small copy for your phone").click()
    save = page.get_by_role("link", name="Save the small copy")
    expect(save).to_be_visible(timeout=SLOW)
    with page.expect_download() as got:
        save.click()
    assert got.value.suggested_filename == "light-test-phone.mp4"

    page.get_by_role("button", name="Write titles and captions").click()
    page.get_by_text("Titles, captions and hashtags").click(timeout=SLOW)
    expect(page.get_by_label("Copy what you need")).to_have_value(re.compile("Light Test"))

    page.get_by_role("button", name="Check it again").click()
    expect(page.get_by_role("button", name="Check it again")).to_be_enabled(timeout=SLOW)
    assert (folder / "final_phone.mp4").is_file() and (folder / "posting.md").is_file()


def test_the_script_is_looked_at_before_anything_is_paid_for(studio):
    page, _ = studio
    slow = "The keeper waits on his line and the whole stadium holds its breath."
    script = (
        f"Title: Light Test\nScene 1\nVoiceover: {slow}\n\nScene 2\nVoiceover: In 2022 he dives.\n"
    )
    page.get_by_label("Script").fill(script)
    page.get_by_role("button", name="Show the scenes first").click()
    expect(page.locator(".scene")).to_have_count(2, timeout=SLOW)
    expect(
        page.get_by_role("listitem").filter(has_text="Scene 1: the opening line")
    ).to_be_visible()
    page.get_by_text("Facts to check (1)").click()
    expect(
        page.get_by_role("listitem").filter(has_text="Scene 2: In 2022 he dives.")
    ).to_be_visible()


def test_make_three_covers_and_use_one(studio):
    page, folder = studio
    page.get_by_label("Script").fill(SCRIPT)
    page.get_by_role("button", name="Draw the pictures").click()
    page.get_by_text("Make a cover").click(timeout=SLOW)
    page.get_by_label("Words on the cover (optional)").fill("Never sleeps")
    draw = page.get_by_role("button", name="Draw three covers, free")
    expect(draw).to_be_enabled(timeout=SLOW)
    draw.click()
    pick = page.get_by_role("button", name="Use cover 2")
    expect(pick).to_be_enabled(timeout=SLOW)  # and still open
    pick.click()
    expect(page.get_by_text("This is your cover.")).to_be_visible()
    note = json.loads((folder / "thumbnail.json").read_text(encoding="utf-8"))
    assert note["text"] == "Never sleeps" and (folder / "thumbnail.jpg").is_file()


def test_effect_button_adds_to_current_scene_and_selects_value(studio):
    page, _ = studio
    box = page.get_by_label("Script")
    box.fill(SCRIPT)
    box.evaluate(
        "b => { const i = b.value.indexOf('Ships'); b.focus(); b.setSelectionRange(i, i); }"
    )
    page.locator("#effects > summary").click()
    page.get_by_role("button", name=re.compile("^Big words")).click()

    expected = (
        "Title: Light Test\nScene 1\nVoiceover: The light never sleeps.\n\n"
        "Scene 2\nBig: 79'\nVoiceover: Ships trust it with their lives.\n"
    )
    expect(box).to_have_value(expected)
    assert box.evaluate("b => b.value.slice(b.selectionStart, b.selectionEnd)") == "79'"
    assert box.evaluate("b => document.activeElement === b")

    # Clicking again selects the existing value instead of adding a second line.
    page.get_by_role("button", name=re.compile("^Big words")).click()
    expect(box).to_have_value(expected)
    assert box.evaluate("b => b.value.slice(b.selectionStart, b.selectionEnd)") == "79'"


def test_effect_button_works_without_scene_headings(studio):
    page, _ = studio
    box = page.get_by_label("Script")
    box.fill("The light never sleeps.")
    box.evaluate("b => { b.focus(); b.setSelectionRange(4, 4); }")
    page.locator("#effects > summary").click()
    page.get_by_role("button", name=re.compile("^Silent beat")).click()

    expect(box).to_have_value("The light never sleeps.\nPause: 1.5")
    assert box.evaluate("b => b.value.slice(b.selectionStart, b.selectionEnd)") == "1.5"
    assert box.evaluate("b => document.activeElement === b")


@pytest.mark.parametrize("heading", ["**Scene {}**", "### Scene {}: The sea", "[Shot {}]"])
def test_effect_button_knows_the_headings_the_script_reader_knows(studio, heading):
    page, _ = studio
    first, second = heading.format(1), heading.format(2)
    script = (
        f"{first}\n**Clock:** 12\n**Voiceover:** One.\n\n{second}\n**Voiceover:** Two.\n\n"
        "**Outro**\n**Voiceover:** Three.\n"
    )
    assert [s.narration for s in parser.parse_script(script).scenes] == ["One.", "Two.", "Three."]
    box = page.get_by_label("Script")
    box.fill(script)
    page.locator("#effects > summary").click()
    for word, picked in (("Two", "79"), ("One", "12"), ("Three", "79")):
        box.evaluate(
            "(b, w) => { const i = b.value.indexOf(w); b.focus(); b.setSelectionRange(i, i); }",
            word,
        )
        page.get_by_role("button", name=re.compile("^Clock")).click()
        assert box.evaluate("b => b.value.slice(b.selectionStart, b.selectionEnd)") == picked
    scenes = parser.parse_script(box.input_value()).scenes
    assert [s.clock for s in scenes] == ["12", "79", "79"]
