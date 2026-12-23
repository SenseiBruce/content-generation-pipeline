"""Cost tracking: prices, totals, the spending limit, and cost.json from a real render."""

import json
import shutil

import pytest

import make_video
from scripts import video_costs
from studio import costs
from studio.models import Scene, VideoPlan
from studio.run import Options, estimate_cost, render

SCRIPT = """Title: Cost Test
Scene 1
Visual: a lighthouse at dusk
Voiceover: The light never sleeps.

Scene 2
Voiceover: Ships trust it with their lives.
"""


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (
        "STUDIO_RATES",
        "STUDIO_MAX_COST",
        "ELEVENLABS_MODEL",
        "KLING_VIDEO_RESOLUTION",
        "KLING_VIDEO_MODEL",
        "STUDIO_FAL_VIDEO_RESOLUTION",
        *(env for env, _ in costs.PRICED_MODELS.values()),
    ):
        monkeypatch.delenv(name, raising=False)


def _plan(*narrations: str, aspect: str = "9:16") -> VideoPlan:
    return VideoPlan(
        title="Plan",
        aspect_ratio=aspect,
        scenes=[Scene(id=i + 1, narration=n) for i, n in enumerate(narrations)],
    )


# ── Rates ────────────────────────────────────────────────────────────────


def test_builtin_rates_cover_every_provider():
    from studio import visuals, voice

    rates = costs.load_rates()
    for provider in voice.PROVIDERS:
        assert costs.rate_key("voice", provider) in rates["voice"]
    for provider in visuals.IMAGE_PROVIDERS:
        assert costs.rate_key("images", provider) in rates["images"]
    for provider in visuals.ANIMATORS:
        assert costs.rate_key("motion", provider) in rates["motion"]


def test_override_file_replaces_single_entries(tmp_path, monkeypatch):
    override = tmp_path / "rates.json"
    override.write_text(
        json.dumps({"images": {"kling": {"unit": "image", "price": 0.03}}}), encoding="utf-8"
    )
    monkeypatch.setenv("STUDIO_RATES", str(override))
    rates = costs.load_rates()
    assert rates["images"]["kling"]["price"] == 0.03
    assert rates["images"]["gemini"]["price"] == 0.039  # untouched entries survive


def test_rate_key_follows_model_and_resolution(monkeypatch):
    assert costs.rate_key("voice", "elevenlabs") == "elevenlabs"
    monkeypatch.setenv("ELEVENLABS_MODEL", "eleven_flash_v2_5")
    assert costs.rate_key("voice", "elevenlabs") == "elevenlabs-flash"
    assert costs.rate_key("motion", "kling") == "kling-1080p"
    monkeypatch.setenv("KLING_VIDEO_RESOLUTION", "720p")
    assert costs.rate_key("motion", "kling") == "kling-720p"
    monkeypatch.setenv("STUDIO_FAL_VIDEO_RESOLUTION", "480p")
    assert costs.rate_key("motion", "fal") == "fal-480p"


def test_another_model_is_unpriced_until_rated(tmp_path, monkeypatch):
    rates = costs.load_rates()
    monkeypatch.setenv("OPENAI_IMAGE_MODEL", "gpt-image-1")  # the default: still priced
    assert costs.rate_key("images", "openai") == "openai"
    monkeypatch.setenv("OPENAI_IMAGE_MODEL", "gpt-image-1.5")
    assert costs.rate_key("images", "openai") == "openai@gpt-image-1.5"
    item = costs.image_item("openai", 1, "9:16", rates)
    assert item.price is None
    summary = costs.summarize([item], max_cost=5.0)
    assert summary["unpriced"] == ["images:openai@gpt-image-1.5"]
    with pytest.raises(costs.BudgetExceeded):
        costs.check_budget(summary, 5.0)  # a limit can't vouch for an unknown price

    monkeypatch.setenv("KLING_VIDEO_MODEL", "kling-2.6")
    assert costs.rate_key("motion", "kling") == "kling-1080p@kling-2.6"

    override = tmp_path / "rates.json"
    override.write_text(
        json.dumps({"images": {"openai@gpt-image-1.5": {"unit": "image", "price": 0.05}}})
    )
    monkeypatch.setenv("STUDIO_RATES", str(override))
    assert costs.image_item("openai", 1, "9:16", costs.load_rates()).cost == 0.05


# ── Items ────────────────────────────────────────────────────────────────


def test_voice_is_billed_per_character_or_minute():
    rates = costs.load_rates()
    eleven = costs.voice_item("elevenlabs", 1, 1500, 30.0, rates)
    assert eleven.units == 1.5 and eleven.cost == pytest.approx(0.12)
    openai = costs.voice_item("openai", 1, 1500, 120.0, rates)
    assert openai.unit == "minute" and openai.cost == pytest.approx(0.03)
    assert costs.voice_item("edge", 1, 1500, 30.0, rates).cost == 0.0


def test_fal_images_are_billed_per_megapixel_rounded_up():
    rates = costs.load_rates()
    assert costs.image_item("fal", 1, "9:16", rates).cost == pytest.approx(0.025)
    assert costs.image_item("fal", 1, "1:1", rates).cost == pytest.approx(0.05)
    assert costs.image_item("gemini", 1, "9:16", rates).cost == pytest.approx(0.039)


def test_kling_and_elevenlabs_can_be_checked_against_a_limit(monkeypatch):
    monkeypatch.delenv("KLING_IMAGE_MODEL", raising=False)
    providers = {"tts": "elevenlabs", "images": "kling", "animate": "kling"}
    plan = VideoPlan(scenes=[Scene(id=1, narration="Gold hit a record high today.")])
    summary = costs.summarize(costs.estimate(plan, providers))
    assert summary["unpriced"] == [] and summary["by_stage"]["images"] == 0.028
    costs.check_budget(summary, 5.0)


def test_unknown_price_is_none_not_zero(monkeypatch):
    monkeypatch.setenv("KLING_IMAGE_MODEL", "kling-9")
    item = costs.image_item("kling", 1, "9:16", costs.load_rates())
    assert item.price is None and item.cost is None


def test_motion_bills_the_seconds_the_provider_generates():
    rates = costs.load_rates()
    kling = costs.motion_item("kling", 1, 5.2, rates)  # Kling 3.0 rounds 5.2s up to 6s
    assert kling.units == 6.0 and kling.cost == pytest.approx(0.672)
    fal = costs.motion_item("fal", 1, 5.0, rates)  # 81 frames at 16 fps
    assert fal.units == pytest.approx(81 / 16, abs=0.001)
    assert fal.cost == pytest.approx(81 / 16 * 0.08, abs=0.001)


def test_fal_frames_match_the_render():
    assert costs.fal_frames(0.2) == 17
    assert costs.fal_frames(5.0) == 81
    assert costs.fal_frames(30.0) == 161


# ── Totals and the limit ─────────────────────────────────────────────────


def test_cached_items_count_toward_full_render_only(monkeypatch):
    monkeypatch.setenv("KLING_IMAGE_MODEL", "kling-9")
    rates = costs.load_rates()
    items = [
        costs.image_item("gemini", 1, "9:16", rates, cached=True),
        costs.image_item("gemini", 2, "9:16", rates),
        costs.image_item("kling", 3, "9:16", rates),
    ]
    summary = costs.summarize(items)
    assert summary["this_run"] == pytest.approx(0.039)
    assert summary["full_render"] == pytest.approx(0.078)
    assert summary["cached_items"] == 1
    assert summary["unpriced"] == ["images:kling@kling-9"]
    assert "no price for images:kling@kling-9" in costs.format_line(summary)


def test_estimate_includes_motion_only_when_animating():
    plan = _plan("one two three four five", "six seven eight")
    still = costs.estimate(plan, {"tts": "edge", "images": "gemini", "animate": "kenburns"})
    assert {i.stage for i in still} == {"voice", "images"}
    moving = costs.estimate(plan, {"tts": "edge", "images": "gemini", "animate": "kling"})
    assert sum(1 for i in moving if i.stage == "motion") == 2


def test_check_budget():
    over = {"full_render": 2.5, "unpriced": []}
    with pytest.raises(costs.BudgetExceeded, match="over the \\$2.00 limit"):
        costs.check_budget(over, 2.0)
    costs.check_budget(over, None)
    costs.check_budget(over, 3.0)
    with pytest.raises(costs.BudgetExceeded, match="no price"):
        costs.check_budget({"full_render": 0.1, "unpriced": ["images:kling"]}, 3.0)


def test_max_cost_from_env(monkeypatch):
    assert costs.max_cost_from_env() is None
    monkeypatch.setenv("STUDIO_MAX_COST", "1.5")
    assert costs.max_cost_from_env() == 1.5
    monkeypatch.setenv("STUDIO_MAX_COST", "lots")
    with pytest.raises(ValueError):
        costs.max_cost_from_env()


def test_render_stops_before_any_paid_call(tmp_path, monkeypatch):
    """Over the limit, render raises before voice or images are requested."""
    from studio import visuals, voice

    def boom(*_a, **_k):
        raise AssertionError("a paid call was made")

    monkeypatch.setattr(voice, "synthesize", boom)
    monkeypatch.setattr(visuals, "generate_image", boom)
    plan = _plan("The light never sleeps.", "Ships trust it with their lives.")
    opts = Options(tts="silent", images="openai", animate="kenburns", use_llm=False, max_cost=0.05)
    with pytest.raises(costs.BudgetExceeded):
        render(plan, tmp_path / "video", opts)
    assert not (tmp_path / "video" / "final.mp4").exists()


def test_env_limit_applies_when_no_option_given(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_MAX_COST", "0.01")
    plan = _plan("The light never sleeps.")
    opts = Options(tts="silent", images="gemini", animate="kenburns", use_llm=False)
    with pytest.raises(costs.BudgetExceeded):
        render(plan, tmp_path / "video", opts)


def test_estimate_cost_names_providers():
    plan = _plan("The light never sleeps.", "Ships trust it.")
    est = estimate_cost(plan, Options(tts="silent", images="gemini", animate="kenburns"))
    assert est["providers"] == {"tts": "silent", "images": "gemini", "animate": "kenburns"}
    assert est["full_render"] == pytest.approx(0.078)


def test_make_video_estimate_and_limit(tmp_path, capsys):
    script = tmp_path / "script.txt"
    script.write_text(SCRIPT, encoding="utf-8")
    base = [str(script), "--tts", "silent", "--images", "gemini", "--animate", "kenburns"]
    base += ["--no-llm", "--out", str(tmp_path / "out")]

    assert make_video.main(base + ["--estimate", "--max-cost", "1"]) == 0
    out = capsys.readouterr().out
    assert "Estimated cost from scratch: $0.08 for 2 scenes" in out
    assert "within the $1.00 limit" in out
    assert not (tmp_path / "out" / "cost-test" / "final.mp4").exists()

    assert make_video.main(base + ["--max-cost", "0.01"]) == 3
    assert "Not rendered" in capsys.readouterr().err


# ── A real render ────────────────────────────────────────────────────────


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_render_writes_cost_json_and_reuses_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    plan = _plan("The light never sleeps.", "Ships trust it.", aspect="16:9")
    opts = Options(tts="silent", images="placeholder", animate="kenburns", use_llm=False)
    opts.thumbnail = False
    folder = tmp_path / "video"

    first = render(plan, folder, opts)
    data = json.loads((folder / "cost.json").read_text(encoding="utf-8"))
    assert data["this_run"] == 0.0 and data["full_render"] == 0.0
    assert {i["stage"] for i in data["items"]} == {"voice", "images"}
    assert all(not i["cached"] for i in data["items"])
    assert first.cost["full_render"] == 0.0
    timeline = json.loads((folder / "timeline.json").read_text(encoding="utf-8"))
    assert timeline["cost"]["currency"] == "USD"

    render(plan, folder, opts)
    again = json.loads((folder / "cost.json").read_text(encoding="utf-8"))
    assert again["cached_items"] == len(again["items"]) == 4

    # A voice file whose metadata is gone gets made again under the same name: not cached.
    for meta in (folder / "assets").glob("voice_01_*.json"):
        meta.unlink()
    render(plan, folder, opts)
    third = json.loads((folder / "cost.json").read_text(encoding="utf-8"))
    remade = [i for i in third["items"] if not i["cached"]]
    assert [(i["stage"], i["scene"]) for i in remade] == [("voice", 1)]


# ── Summary script ───────────────────────────────────────────────────────


def test_video_costs_script(tmp_path, capsys):
    for name, amount in (("a", 0.5), ("b", 1.5)):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "cost.json").write_text(
            json.dumps({"full_render": amount, "this_run": amount, "by_stage": {"images": amount}}),
            encoding="utf-8",
        )
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "cost.json").write_text("{not json", encoding="utf-8")

    summary = video_costs.summarize_costs(video_costs.find_cost_files([tmp_path]), base=tmp_path)
    assert summary["count"] == 2
    assert summary["total"] == 2.0 and summary["average"] == 1.0
    assert summary["by_stage"] == {"images": 2.0}

    assert video_costs.main(["--root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].endswith("b")  # most expensive first
    assert "2 videos, $2.00 in all, $1.00 each on average" in out


def test_video_costs_with_nothing_rendered(tmp_path):
    summary = video_costs.summarize_costs([])
    assert summary["count"] == 0
    assert "No cost.json files yet" in video_costs.format_report(summary)
