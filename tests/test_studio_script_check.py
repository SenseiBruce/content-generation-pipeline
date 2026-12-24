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


def test_split_long_scenes_at_sentences():
    long = " ".join(f"Sentence number {i} has exactly seven words here." for i in range(8))
    plan = _plan("Gold hit a record.", long, "Follow for more.")
    plan.scenes[1].visual_prompt = "gold bars"
    plan.scenes[1].sfx = ["coins"]
    new, split = script_check.split_long_scenes(plan)
    assert split == 1
    assert [s.id for s in new.scenes] == list(range(1, len(new.scenes) + 1))
    middle = new.scenes[1:-1]
    assert len(middle) >= 2
    assert " ".join(s.narration for s in middle) == long
    assert all(script_check.speak_seconds(s.narration) <= 12 for s in middle)
    assert all(s.narration.endswith(".") for s in middle)  # cut at sentence breaks
    assert middle[0].visual_prompt == "gold bars" and middle[0].sfx == ["coins"]
    assert all(s.visual_prompt == "" and s.sfx == [] for s in middle[1:])
    assert new.scenes[-1].narration == "Follow for more."
    assert plan.scenes[1].narration == long  # original untouched
    assert not any("splitting" in str(f) for f in script_check.review(new))


def test_split_one_endless_sentence():
    text = ", ".join(["and then the price kept climbing higher"] * 12)
    new, split = script_check.split_long_scenes(_plan(text))
    assert split == 1 and len(new.scenes) >= 3
    assert all(script_check.speak_seconds(s.narration) <= 12 for s in new.scenes)
    assert " ".join(s.narration for s in new.scenes).split() == text.split()

    run_on = " ".join(["word"] * 100)  # no punctuation at all
    new, _ = script_check.split_long_scenes(_plan(run_on))
    assert all(script_check.speak_seconds(s.narration) <= 12 for s in new.scenes)
    assert sum(script_check.words(s.narration) for s in new.scenes) == 100


def test_short_plans_are_left_alone():
    plan = _plan("Gold hit a record.", "It rose four percent today.")
    new, split = script_check.split_long_scenes(plan)
    assert split == 0 and new.model_dump() == plan.model_dump()


def test_cli_split_long_with_plan_only(tmp_path: Path, capsys):
    long = " ".join(f"Point {i} matters more than you think." for i in range(10))
    script = tmp_path / "s.txt"
    script.write_text(f"Title: Split test\n\nShort hook.\n\n{long}\n")
    args = [str(script), "--plan-only", "--split-long", "--no-llm", "--out", str(tmp_path)]
    assert make_video.main(args) == 0
    import json

    plan = json.loads((tmp_path / "split-test" / "plan.json").read_text())
    assert len(plan["scenes"]) >= 3
    assert all(s["visual_prompt"] for s in plan["scenes"])  # director filled the new ones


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


def test_lines_worth_a_fact_check():
    plan = _plan(
        "Montiel walks up. He is 25 years old.",
        "He was the first man to miss. Nobody spoke.",
        "The net moves. Then silence.",
        '"Damela," he said. 1986 में भारत जीता।',
    )
    assert script_check.claims(plan) == [
        (1, "He is 25 years old."),
        (2, "He was the first man to miss."),
        (2, "Nobody spoke."),
        (4, '"Damela," he said.'),
        (4, "1986 में भारत जीता।"),
    ]
    assert "scene 1: He is 25 years old." in script_check.format_claims(plan)
    assert script_check.format_claims(_plan("The net moves.")) == ""


def test_the_review_lists_them(tmp_path, capsys):
    script = tmp_path / "s.txt"
    script.write_text("Title: Save\nScene 1\nVoiceover: In 2022 he saved it.\n")
    assert make_video.main([str(script), "--review"]) == 0
    assert "scene 1: In 2022 he saved it." in capsys.readouterr().out


def test_only_the_terminal_is_told_which_flag_to_type():
    found = script_check.review(_plan("Gold just hit a record.", _words(40)))[0]
    assert "--split-long" in str(found) and "--" not in found.message
