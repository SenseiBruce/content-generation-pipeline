"""Thumbnail text: a few words that read at a glance, not the whole video title."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from agents import thumbnailer
from channels import PSYCH, video_studio
from studio import thumbnail
from studio.models import Scene, VideoPlan
from studio.run import Options, _make_thumbnail

TOON = """textColor: #FFD400
textOutline: 8px solid black
imageFilters: increase-vibrance
aestheticScore: 9
colorPalette: #FFD400, #0A1F44
thumbnailText: "REPO RATE CUT"
"""


def _frame(path: Path) -> Path:
    Image.new("RGB", (1080, 1920), (20, 40, 90)).save(path)
    return path


@pytest.mark.parametrize(
    "title,expected",
    [
        ("RBI Repo Rate Cut: What It Means for Your Home Loan EMI", "RBI Repo Rate Cut"),
        ("Why You Procrastinate (And the 2-Minute Fix That Works)", "Why You Procrastinate"),
        (
            "The Spotlight Effect — why nobody watches you as closely as you think",
            "The Spotlight Effect",
        ),
        ("How to stop overthinking | 3 steps that work for anyone", "How to stop overthinking"),
        ("Anchoring: the mind skill you already use every day", "Anchoring"),
        # Short titles stay whole.
        ("Anchoring: the first number wins", "Anchoring: the first number wins"),
        # Hashtags and emoji go, the rest stays.
        ("Gold hits ₹80,000 🔥 #Shorts #gold", "Gold hits ₹80,000"),
        # No clean break: never cut a sentence midway.
        (
            "Income tax new regime vs old regime which saves you more in 2026",
            "Income tax new regime vs old regime which saves you more in 2026",
        ),
    ],
)
def test_short_text(title, expected):
    assert thumbnail.short_text(title) == expected


def test_short_text_never_returns_nothing():
    assert thumbnail.short_text("🔥🔥") == "🔥🔥"
    assert thumbnail.short_text("#Shorts") == "#Shorts"


def test_gemini_suggestion_is_parsed_and_asked_for():
    assert thumbnail.parse_toon(TOON).thumbnail_text == "REPO RATE CUT"
    assert "thumbnailText:" in thumbnail.design_prompt("RBI cuts the repo rate")
    # Other answers still parse without it.
    assert thumbnail.parse_toon("textColor: #FFFFFF").thumbnail_text == ""


@pytest.mark.parametrize(
    "suggestion,expected",
    [
        ("REPO RATE CUT", "REPO RATE CUT"),
        ("RATE CUT TO 6.25", "RATE CUT TO 6.25"),  # the title has 6.25
        ("RATE CUT TO 5.5", ""),  # a number the title doesn't have
        ("THIS IS FAR TOO MANY WORDS FOR A THUMBNAIL", ""),
        ("  ", ""),
    ],
)
def test_usable_suggestion(suggestion, expected):
    assert thumbnail.usable_suggestion(suggestion, "RBI cuts repo rate to 6.25%") == expected


def test_choose_text_order():
    title = "RBI Repo Rate Cut: What It Means for Your Home Loan EMI"
    gemini = thumbnail.DesignSpec(thumbnail_text="EMI RELIEF", source="gemini")
    local = thumbnail.DesignSpec()
    assert thumbnail.choose_text(title, gemini, "Your EMI drops") == ("Your EMI drops", "given")
    assert thumbnail.choose_text(title, gemini) == ("EMI RELIEF", "gemini")
    assert thumbnail.choose_text(title, local) == ("RBI Repo Rate Cut", "headline")
    assert thumbnail.choose_text("Gold hits a record", local) == ("Gold hits a record", "title")
    made_up = thumbnail.DesignSpec(thumbnail_text="GOLD AT 99,000")
    assert thumbnail.choose_text("Gold hits a record", made_up)[1] == "title"


def test_make_thumbnail_prints_the_short_text(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    drawn = []
    real_render = thumbnail.render

    def spy(image, words, *a, **k):
        drawn.append(words)
        return real_render(image, words, *a, **k)

    monkeypatch.setattr(thumbnail, "render", spy)
    out = tmp_path / "thumbnail.jpg"
    title = "RBI Repo Rate Cut: What It Means for Your Home Loan EMI"
    thumbnail.make_thumbnail(_frame(tmp_path / "f.png"), title, out, "9:16")
    assert drawn == ["RBI Repo Rate Cut"]
    meta = json.loads(out.with_suffix(".json").read_text())
    assert meta["title"] == title
    assert meta["text"] == "RBI Repo Rate Cut" and meta["text_source"] == "headline"


def test_make_thumbnail_uses_gemini_words(tmp_path: Path, monkeypatch):
    class Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": TOON}]}}]}

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(thumbnail.http_client, "post", lambda *a, **k: Resp())
    out = tmp_path / "t.jpg"
    thumbnail.make_thumbnail(_frame(tmp_path / "f.png"), "RBI cuts the repo rate today", out)
    meta = json.loads(out.with_suffix(".json").read_text())
    assert meta["text"] == "REPO RATE CUT" and meta["text_source"] == "gemini"


def test_cli_text_option(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    out = tmp_path / "x.jpg"
    frame = str(_frame(tmp_path / "f.png"))
    assert thumbnail.main([frame, "A long title: here", "--out", str(out), "--text", "Big"]) == 0
    assert json.loads(out.with_suffix(".json").read_text())["text"] == "Big"


def test_finance_thumbnailer_prefers_the_scripts_thumbnail_text(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    images = {1: _frame(tmp_path / "a.png")}
    script = {"title": "RBI holds rates for the sixth time", "thumbnail_text": "RATES ON HOLD"}
    out = thumbnailer.make_for_script(script, images, tmp_path / "abc_final.mp4")
    assert out is not None
    meta = json.loads(out.with_suffix(".json").read_text())
    assert meta["title"] == script["title"]
    assert meta["text"] == "RATES ON HOLD" and meta["text_source"] == "given"


def test_finance_thumbnailer_with_only_thumbnail_text(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    images = {1: _frame(tmp_path / "a.png")}
    out = thumbnailer.make_for_script({"thumbnail_text": "GOLD"}, images, tmp_path / "v.mp4")
    assert out is not None


def test_channel_scripts_carry_their_thumbnail_text_into_the_render(tmp_path: Path, monkeypatch):
    data = {
        "title": "Anchoring: why the first number you hear sets the price",
        "thumbnail_text": "FIRST NUMBER WINS",
        "scenes": [{"time": "0-10s", "text": "The first number you hear sticks."}],
    }
    plan = video_studio.to_plan(data, PSYCH)
    assert plan.thumbnail_text == "FIRST NUMBER WINS"  # type: ignore[attr-defined]
    # It survives a save and reload of plan.json.
    again = VideoPlan.model_validate_json(plan.model_dump_json())
    assert again.thumbnail_text == "FIRST NUMBER WINS"  # type: ignore[attr-defined]

    seen = {}
    monkeypatch.setattr(
        thumbnail, "make_thumbnail", lambda *a, **k: seen.update(k) or tmp_path / "t.jpg"
    )
    _make_thumbnail(plan, tmp_path / "f.png", tmp_path, Options())
    assert seen["text"] == "FIRST NUMBER WINS"
    _make_thumbnail(plan, tmp_path / "f.png", tmp_path, Options(thumb_text="Mine"))
    assert seen["text"] == "Mine"


def test_plain_plans_leave_the_choice_to_the_thumbnail_stage(tmp_path: Path, monkeypatch):
    plan = VideoPlan(title="A title", scenes=[Scene(id=1, narration="Hello there.")])
    seen = {}
    monkeypatch.setattr(
        thumbnail, "make_thumbnail", lambda *a, **k: seen.update(k) or tmp_path / "t.jpg"
    )
    _make_thumbnail(plan, tmp_path / "f.png", tmp_path, Options())
    assert seen["text"] == ""


# ── A script writer's thumbnail_text is model-written: check it like Gemini's ──


def test_script_text_allows_numbers_the_narration_says():
    title = "RBI cuts the repo rate"
    said = "The repo rate is now 6.25 percent, the first cut in two years."
    assert thumbnail.script_text("RATE NOW 6.25", title, said) == "RATE NOW 6.25"
    assert thumbnail.script_text("RATE NOW 5.75", title, said) == ""
    assert thumbnail.script_text("", title, said) == ""


def test_finance_thumbnailer_drops_a_made_up_number(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    images = {1: _frame(tmp_path / "a.png")}
    script = {
        "title": "RBI Repo Rate Cut: What It Means for Your Home Loan EMI",
        "thumbnail_text": "EMI DROPS 40%",
        "scenes": [
            {"voice_over": "Your EMI just got cheaper.", "caption": {"text": "EMI relief"}},
        ],
    }
    out = thumbnailer.make_for_script(script, images, tmp_path / "abc_final.mp4")
    assert out is not None
    meta = json.loads(out.with_suffix(".json").read_text())
    assert meta["text"] == "RBI Repo Rate Cut" and meta["text_source"] == "headline"


def test_finance_thumbnailer_keeps_a_number_from_the_captions(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    images = {1: _frame(tmp_path / "a.png")}
    script = {
        "title": "RBI cuts the repo rate",
        "thumbnail_text": "REPO AT 6.25%",
        "scenes": [{"voice_over": "Big news today.", "caption": {"text": "Repo now 6.25%"}}],
    }
    out = thumbnailer.make_for_script(script, images, tmp_path / "abc_final.mp4")
    assert out is not None
    assert json.loads(out.with_suffix(".json").read_text())["text"] == "REPO AT 6.25%"


def test_channel_plans_drop_a_made_up_number():
    data = {
        "title": "Anchoring: why the first number you hear sets the price",
        "thumbnail_text": "93% FALL FOR IT",
        "scenes": [{"time": "0-10s", "text": "The first number you hear sticks."}],
    }
    plan = video_studio.to_plan(data, PSYCH)
    assert getattr(plan, "thumbnail_text", "") == ""
