"""Thumbnail stage (ported from IntelliThumb): design parsing, Gemini call, rendering."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from agents import publisher, thumbnailer
from studio import thumbnail

TOON = """textColor: #FFD400
textShadow: 5px 5px 0 #000000
textOutline: 8px solid black
fontFamily: Anton
fontWeight: 900
fontSize: large
imageFilters: increase-vibrance; sharpen-details; increase-contrast
aestheticScore: 9
aestheticScoreReasoning: * Bold yellow on deep blue
colorPalette: #FFD400, #0A1F44, #FF3B30, #FFFFFF, #000000
ctaPlacementDescription: top left, small red pill
ctaTextColor: #FFFFFF
ctaBoxColor: #FF3B30
"""


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _frame(path: Path, size=(1080, 1920), colour=(20, 40, 90)) -> Path:
    img = Image.new("RGB", size, colour)
    draw = ImageDraw.Draw(img)
    w, h = size
    draw.ellipse((w * 0.3, h * 0.35, w * 0.7, h * 0.6), fill=(230, 150, 60))
    img.save(path)
    return path


def test_parse_toon_reads_every_field():
    spec = thumbnail.parse_toon(TOON)
    assert spec.text_color == "#FFD400"
    assert spec.font_family == "Anton"
    assert spec.font_size == "large"
    assert spec.image_filters == ["increase-vibrance", "sharpen-details", "increase-contrast"]
    assert spec.aesthetic_score == 9
    assert spec.color_palette[1] == "#0A1F44"
    assert spec.cta is not None and spec.cta.box_color == "#FF3B30"
    assert spec.source == "gemini"


def test_parse_toon_defaults_when_fields_missing():
    spec = thumbnail.parse_toon("aestheticScore: 15/10\nnoise without a colon")
    assert spec.text_color == "#FFFFFF"
    assert spec.image_filters == ["increase-vibrance", "sharpen-details"]
    assert spec.aesthetic_score == 10
    assert spec.cta is None


def test_design_prompt_asks_for_cta_only_when_given():
    assert "ctaTextColor" not in thumbnail.design_prompt("Gold hits a record")
    prompt = thumbnail.design_prompt("Gold hits a record", "Watch now")
    assert '"Gold hits a record"' in prompt and "ctaTextColor" in prompt and "Watch now" in prompt


def test_design_uses_gemini_when_keyed(tmp_path: Path, monkeypatch):
    frame = _frame(tmp_path / "f.png")
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse({"candidates": [{"content": {"parts": [{"text": TOON}]}}]})

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(thumbnail.http_client, "post", fake_post)
    spec = thumbnail.design(frame, "Gold hits a record", "Watch now")

    assert spec.source == "gemini" and spec.text_color == "#FFD400"
    url, kwargs = calls[0]
    assert "gemini-2.5-flash:generateContent" in url
    assert kwargs["headers"]["x-goog-api-key"] == "test-key"
    parts = kwargs["json"]["contents"][0]["parts"]
    assert parts[0]["inlineData"]["mimeType"] == "image/jpeg" and parts[0]["inlineData"]["data"]
    assert not list(tmp_path.glob("*.analysis.jpg"))


def test_design_falls_back_to_local_when_gemini_fails(tmp_path: Path, monkeypatch):
    frame = _frame(tmp_path / "f.png")

    def boom(*_a, **_k):
        raise RuntimeError("quota")

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(thumbnail.http_client, "post", boom)
    spec = thumbnail.design(frame, "Title", "New")
    assert spec.source == "local"
    assert spec.cta is not None


def test_design_skips_gemini_without_key(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(
        thumbnail.http_client, "post", lambda *a, **k: pytest.fail("no network call")
    )
    assert thumbnail.design(_frame(tmp_path / "f.png"), "Title").source == "local"


def test_local_design_contrasts_with_brightness():
    dark = thumbnail.local_design(Image.new("RGB", (100, 100), (10, 10, 10)))
    bright = thumbnail.local_design(Image.new("RGB", (100, 100), (250, 250, 250)))
    assert dark.text_color == "#FFE600"
    assert bright.text_color == "#FFFFFF"
    assert dark.color_palette


def test_colour_parsing():
    assert thumbnail._colour("#FFF", (0, 0, 0)) == (255, 255, 255)
    assert thumbnail._colour("2px solid black", (9, 9, 9)) == (0, 0, 0)
    assert thumbnail._colour("none", (1, 2, 3)) == (1, 2, 3)
    assert thumbnail._colour("not-a-colour", (1, 2, 3)) == (1, 2, 3)


def test_calmest_band_avoids_busy_areas():
    img = Image.new("RGB", (300, 300), (40, 40, 40))
    draw = ImageDraw.Draw(img)
    for x in range(0, 300, 6):  # stripes in the top two thirds only
        draw.line((x, 0, x, 200), fill=(255, 255, 255), width=2)
    assert thumbnail.calmest_band(img) == 2


def test_fit_title_keeps_every_word():
    title = "Abcdefghi " * 7  # seven long words, 70 characters
    lines, _ = thumbnail.fit_title(title.strip(), (600, 200))
    assert len(lines) <= 3
    assert " ".join(lines).split() == title.upper().split()


def test_fit_title_fits_box():
    lines, font = thumbnail.fit_title("The five second rule that beats procrastination", (600, 200))
    assert 1 <= len(lines) <= 3
    from PIL import ImageDraw as D

    probe = D.Draw(Image.new("RGB", (1, 1)))
    assert max(probe.textlength(line, font=font) for line in lines) <= 600


@pytest.mark.parametrize("aspect,size", [("16:9", (1280, 720)), ("9:16", (720, 1280))])
def test_make_thumbnail_writes_image_and_design(tmp_path: Path, monkeypatch, aspect, size):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    out = tmp_path / "thumbnail.jpg"
    thumbnail.make_thumbnail(
        _frame(tmp_path / "f.png"), "Gold just hit a record", out, aspect, cta_text="New"
    )
    with Image.open(out) as img:
        assert img.size == size and img.format == "JPEG"
    assert out.stat().st_size < 2_000_000
    meta = json.loads(out.with_suffix(".json").read_text())
    assert meta["title"] == "Gold just hit a record" and meta["source"] == "local"


def test_render_applies_gemini_design(tmp_path: Path):
    spec = thumbnail.parse_toon(TOON)
    out = thumbnail.render(_frame(tmp_path / "f.png"), "Title", spec, tmp_path / "t.jpg")
    with Image.open(out) as img:
        colours = {c for _, c in img.convert("RGB").getcolors(1 << 20) or []}
    # The design's yellow title colour is drawn (allowing for JPEG rounding).
    assert any(abs(r - 255) < 12 and abs(g - 212) < 12 and b < 30 for r, g, b in colours)


def test_cli(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    out = tmp_path / "x.jpg"
    assert thumbnail.main([str(_frame(tmp_path / "f.png")), "Hi", "--out", str(out)]) == 0
    assert out.exists()


# ── agents/thumbnailer + publisher ───────────────────────────────────────────
def test_thumbnailer_uses_hook_image(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    images = {2: _frame(tmp_path / "b.png", colour=(200, 0, 0)), 1: _frame(tmp_path / "a.png")}
    video = tmp_path / "abc_final.mp4"
    out = thumbnailer.make_for_script({"title": "RBI holds rates"}, images, video)
    assert out == tmp_path / "abc_final_thumbnail.jpg"
    meta = json.loads(out.with_suffix(".json").read_text())
    assert meta["source_image"].endswith("a.png")


def test_thumbnailer_skips_without_images_or_title(tmp_path: Path):
    video = tmp_path / "v.mp4"
    assert thumbnailer.make_for_script({"title": "T"}, {}, video) is None
    assert thumbnailer.make_for_script({}, {1: _frame(tmp_path / "a.png")}, video) is None


def test_thumbnailer_never_raises(tmp_path: Path):
    missing = {1: tmp_path / "missing.png"}
    assert thumbnailer.make_for_script({"title": "T"}, missing, tmp_path / "v.mp4") is None


class _FakeYouTube:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def thumbnails(self):
        return self

    def set(self, **kwargs):
        self.calls.append(kwargs)
        return self

    def execute(self):
        if self.fail:
            raise RuntimeError("channel not verified")
        return {}


@pytest.fixture
def fake_media(monkeypatch):
    http = types.ModuleType("googleapiclient.http")
    http.MediaFileUpload = lambda path, mimetype=None: ("media", path, mimetype)  # type: ignore[attr-defined]
    pkg = types.ModuleType("googleapiclient")
    pkg.http = http  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "googleapiclient", pkg)
    monkeypatch.setitem(sys.modules, "googleapiclient.http", http)


def test_set_thumbnail(tmp_path: Path, fake_media):
    thumb = _frame(tmp_path / "t.jpg")
    yt = _FakeYouTube()
    assert publisher.set_thumbnail(yt, "vid1", thumb) is True
    assert yt.calls[0]["videoId"] == "vid1"
    assert yt.calls[0]["media_body"] == ("media", str(thumb), "image/jpeg")


def test_set_thumbnail_failures_are_soft(tmp_path: Path, fake_media):
    assert publisher.set_thumbnail(_FakeYouTube(), "v", tmp_path / "missing.jpg") is False
    thumb = _frame(tmp_path / "t.jpg")
    assert publisher.set_thumbnail(_FakeYouTube(fail=True), "v", thumb) is False
