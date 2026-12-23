"""The same script twice uses the same plan, so finished scenes stay free."""

import json
from pathlib import Path

import pytest

import make_video

SCRIPT = "Title: Gold\nScene 1\nVoiceover: Gold hit a record.\n\nScene 2\nVoiceover: Here is why.\n"


@pytest.fixture
def studio(tmp_path: Path, monkeypatch):
    """``make`` runs --plan-only; every LLM call words its prompts differently."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    calls = []

    def llm(plan, key, model):
        calls.append(1)
        n = len(calls)
        return {
            "style": f"style {n}",
            "scenes": [
                {"id": s.id, "visual_prompt": f"v{s.id} take {n}", "motion_prompt": f"m{n}"}
                for s in plan.scenes
            ],
        }

    monkeypatch.setattr("studio.director._call_llm", llm)
    script = tmp_path / "s.txt"
    script.write_text(SCRIPT, encoding="utf-8")

    def make(*extra):
        code = make_video.main([str(script), "--plan-only", "--out", str(tmp_path), *extra])
        return code, json.loads((tmp_path / "gold" / "plan.json").read_text())

    return make, calls, script, tmp_path / "gold" / "plan.json"


def test_second_run_keeps_the_plan_and_its_edits(studio, capsys):
    make, calls, _, path = studio
    _, first = make()
    first["scenes"][0]["visual_prompt"] = "my own idea"
    path.write_text(json.dumps(first))
    code, second = make()
    assert code == 0 and second == first and len(calls) == 1
    assert "using the saved plan" in capsys.readouterr().out


@pytest.mark.parametrize("extra", [["--fresh"], ["--aspect", "16:9"], ["--no-llm"]])
def test_fresh_or_other_options_make_a_new_plan(studio, extra):
    make, _, _, _ = studio
    _, first = make()
    _, second = make(*extra)
    assert second["scenes"][0]["visual_prompt"] != first["scenes"][0]["visual_prompt"]


def test_changed_script_makes_a_new_plan(studio):
    make, calls, script, _ = studio
    make()
    script.write_text(SCRIPT.replace("record", "high"), encoding="utf-8")
    _, plan = make()
    assert plan["scenes"][0]["narration"] == "Gold hit a high." and len(calls) == 2


def test_only_missing_prompts_are_written(studio):
    make, calls, _, path = studio
    _, first = make()
    first["scenes"][1]["visual_prompt"] = ""
    path.write_text(json.dumps(first))
    _, second = make()
    assert [s["visual_prompt"] for s in second["scenes"]] == ["v1 take 1", "v2 take 2"]
    assert second["style"] == "style 1" and len(calls) == 2


def test_a_broken_plan_is_not_overwritten(studio, capsys):
    make, _, _, path = studio
    make()
    path.write_text("{ oops")
    assert make_video.main([str(path.parent.parent / "s.txt"), "--out", str(path.parents[1])]) == 2
    assert path.read_text() == "{ oops" and "--fresh" in capsys.readouterr().err
