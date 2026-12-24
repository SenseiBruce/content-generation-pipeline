"""Market Pulse as a ready finance topic."""

from __future__ import annotations

import pytest

import run_pipeline
from agents.scriptwriter import _build_user_prompt
from pipeline import metrics, state
from pipeline.market_pulse import DISCLAIMER, add_disclaimer, load_pulse
from tests.helpers import make_valid_script

PULSE = """## Market Pulse

- **Nifty** closed higher as [banks](https://example.com/banks) led.

### Sources
- https://example.com/nse
"""


def test_load_pulse_reads_headline_link_and_context(tmp_path):
    path = tmp_path / "pulse.md"
    path.write_text(PULSE, encoding="utf-8")
    story = load_pulse(path)
    assert story["title"] == "Nifty closed higher as banks led."
    assert story["link"] == "https://example.com/banks"
    assert story["context"] in _build_user_prompt(story)


def test_load_pulse_refuses_a_file_without_text(tmp_path):
    path = tmp_path / "empty.md"
    path.write_text("## Market Pulse\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_pulse(path)


def test_disclaimer_is_added_once():
    script = {"description": "Markets today"}
    add_disclaimer(script)
    add_disclaimer(script)
    assert script["description"].count(DISCLAIMER) == 1


def test_from_pulse_skips_news_fetch_and_adds_disclaimer(monkeypatch, tmp_path):
    path = tmp_path / "pulse.md"
    path.write_text(PULSE, encoding="utf-8")
    script = make_valid_script()
    monkeypatch.setattr(state, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(metrics, "METRICS_JSON", tmp_path / "metrics.json")
    monkeypatch.setattr(run_pipeline, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(run_pipeline, "_check_time_budget", lambda *a, **k: True)
    monkeypatch.setattr(run_pipeline, "notify_failure", lambda *a, **k: False)
    monkeypatch.setattr(run_pipeline, "fetch_all_news", lambda: pytest.fail("fetched RSS"))
    monkeypatch.setattr(run_pipeline, "generate_all", lambda stories: [script])
    monkeypatch.setattr(run_pipeline, "judge_all", lambda scripts: ([script], []))
    produced: list = []
    monkeypatch.setattr(run_pipeline, "generate_images", lambda s: produced.append(s) or {})

    run_pipeline.run_pipeline(dry_run=True, from_pulse=str(path))

    assert produced and DISCLAIMER in produced[0]["description"]
