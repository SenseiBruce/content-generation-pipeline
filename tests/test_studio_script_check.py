from pathlib import Path

import make_video
from studio import script_check
from studio.models import Scene, VideoPlan


def _plan(*narrations, title="Why gold rallies", aspect="9:16"):
    scenes = [Scene(id=i + 1, narration=n) for i, n in enumerate(narrations)]
    return VideoPlan(title=title, aspect_ratio=aspect, scenes=scenes)


def _words(n):
    return " ".join(["word"] * n)


def test_words_and_estimate():
    assert script_check.words("RBI cut rates by 0.25% to ₹6.5 today.") == 8
    plan = _plan(_words(26), _words(26))
    assert script_check.estimate_seconds(plan) == round(2 * (10 + script_check.SCENE_GAP), 6)


def test_clean_plan_has_nothing_to_flag():
    plan = _plan("Gold just hit a record.", _words(20), "more " * 20, "Follow for more.")
    assert script_check.review(plan) == []
    assert script_check.format_review(plan).endswith("Nothing to flag.")


def test_long_short_and_shorts_limit():
    plan = _plan("Hook.", *[_words(28)] * 6)  # about 66s
    msgs = [str(f) for f in script_check.review(plan)]
    assert any("Shorts that keep viewers usually stay under 60s" in m for m in msgs)
    plan = _plan("Hook.", *[_words(30)] * 20)
    assert any("past 3 minutes" in str(f) for f in script_check.review(plan))
    landscape = _plan("Hook.", *[_words(30)] * 20, aspect="16:9")
    assert not any("Short" in str(f) for f in script_check.review(landscape))


def test_slow_hook_long_scene_flash_and_duplicates():
    plan = _plan(_words(16), _words(40), "Yes.", "Gold is up.", "gold is UP!")
    found = {(f.scene, f.level): f.message for f in script_check.review(plan)}
    assert "opening line takes about 6.2s" in found[(1, "warn")]
    assert "splitting it into two scenes" in found[(2, "warn")]
    assert "may flash by" in found[(3, "info")]
    assert found[(5, "warn")] == "same narration as scene 4"


def test_title_checks():
    assert any("no title" in str(f) for f in script_check.review(_plan("Hi there.", title="")))
    long = _plan("Gold just hit a record.", title="x" * 120)
    assert any("120 characters" in str(f) for f in script_check.review(long))


def test_cli_review(tmp_path: Path, capsys):
    script = tmp_path / "s.txt"
    script.write_text("Title: Tiny test\n\nThe light never sleeps.\n\nShips pass at night.\n")
    assert make_video.main([str(script), "--review", "--no-llm", "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("About ") and "scenes" in out
    assert not (tmp_path / "tiny-test").exists()  # nothing written


def test_cli_review_never_calls_llm(tmp_path: Path, capsys, monkeypatch):
    """--review stays free: no LLM art direction even when a key is set."""
    from studio import director

    calls = []
    real = director.direct

    def spy(plan, use_llm=True, **kw):
        calls.append(use_llm)
        return real(plan, use_llm=False, **kw)

    monkeypatch.setattr(director, "direct", spy)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    script = tmp_path / "s.txt"
    script.write_text("Title: Tiny test\n\nThe light never sleeps.\n")
    assert make_video.main([str(script), "--review", "--out", str(tmp_path)]) == 0
    assert True not in calls
