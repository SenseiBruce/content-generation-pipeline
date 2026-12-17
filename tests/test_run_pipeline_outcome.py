"""How a run is recorded when it stops on the time budget or when no upload goes through."""

from __future__ import annotations

import json
from pathlib import Path

import run_pipeline
from pipeline import metrics, state
from tests.helpers import make_valid_script


def _setup(monkeypatch, tmp_path: Path, scripts: list[dict], uploads):
    state_file = tmp_path / "pipeline_state.json"
    monkeypatch.setattr(state, "STATE_FILE", state_file)
    monkeypatch.setattr(metrics, "METRICS_JSON", tmp_path / "pipeline_metrics.json")
    monkeypatch.setattr(run_pipeline, "PROJECT_ROOT", tmp_path)
    alerts: list[str] = []
    monkeypatch.setattr(
        run_pipeline, "notify_failure", lambda reason, summary: alerts.append(reason)
    )
    scenes = scripts[0]["scenes"]
    image_map = {scene["id"]: tmp_path / f"img_{scene['id']}.png" for scene in scenes}
    audio_map = {scene["id"]: tmp_path / f"aud_{scene['id']}.wav" for scene in scenes}
    stories = [{"hash": s["metadata"]["story_hash"], "title": s["title"]} for s in scripts]
    monkeypatch.setattr(run_pipeline, "fetch_all_news", lambda: stories)
    monkeypatch.setattr(run_pipeline, "prioritize", lambda found: found)
    monkeypatch.setattr(run_pipeline, "generate_all", lambda found: scripts)
    monkeypatch.setattr(run_pipeline, "judge_all", lambda written: (scripts, []))
    monkeypatch.setattr(run_pipeline, "generate_images", lambda s: image_map)
    monkeypatch.setattr(run_pipeline, "synthesize_all", lambda s: audio_map)
    monkeypatch.setattr(
        run_pipeline, "stitch_video", lambda s, images, audio: tmp_path / "final.mp4"
    )
    monkeypatch.setattr(run_pipeline, "apply_openlens", lambda path: path)
    monkeypatch.setattr(run_pipeline, "make_for_script", lambda s, images, video: None)
    monkeypatch.setattr(run_pipeline, "upload_video", uploads)
    monkeypatch.setattr(run_pipeline, "mark_seen", lambda h: None)
    return state_file, alerts


def _runs(state_file: Path) -> list[dict]:
    return json.loads(state_file.read_text(encoding="utf-8"))["runs"]


def _two_scripts() -> list[dict]:
    base = make_valid_script()
    return [
        make_valid_script(project_name="one"),
        make_valid_script(project_name="two", metadata={**base["metadata"], "story_hash": "h2"}),
    ]


def test_a_run_stopped_on_the_time_budget_stays_recorded_as_aborted(monkeypatch, tmp_path):
    state_file, alerts = _setup(monkeypatch, tmp_path, _two_scripts(), lambda *a: "yt1")
    monkeypatch.setattr(
        run_pipeline,
        "_check_time_budget",
        lambda stage, run_id: not stage.startswith("publisher"),
    )

    run_pipeline.run_pipeline()

    runs = _runs(state_file)
    assert [r["status"] for r in runs] == ["aborted"]  # no "success" written after it
    assert runs[-1]["abort_reason"] == "Time exceeded before upload"
    assert alerts == ["Time exceeded before upload"]


def test_the_analyst_runs_once_after_all_uploads(monkeypatch, tmp_path):
    state_file, _ = _setup(monkeypatch, tmp_path, _two_scripts(), lambda *a: "yt1")
    monkeypatch.setattr(run_pipeline, "_check_time_budget", lambda *a, **k: True)
    analyst_calls: list[int] = []
    monkeypatch.setattr(run_pipeline, "pull_and_analyze", lambda: analyst_calls.append(1) or True)

    run_pipeline.run_pipeline()

    assert analyst_calls == [1]
    last = _runs(state_file)[-1]
    assert last["status"] == "success"
    assert last["videos_uploaded"] == 2
    assert last["uploads_failed"] == 0


def test_a_run_where_every_upload_failed_is_reported_as_failed(monkeypatch, tmp_path):
    state_file, alerts = _setup(monkeypatch, tmp_path, _two_scripts(), lambda *a: None)
    monkeypatch.setattr(run_pipeline, "_check_time_budget", lambda *a, **k: True)

    def _no_analyst():
        raise AssertionError("nothing was uploaded, so nothing to analyse")

    monkeypatch.setattr(run_pipeline, "pull_and_analyze", _no_analyst)

    run_pipeline.run_pipeline()

    last = _runs(state_file)[-1]
    assert last["status"] == "failed"
    assert last["videos_produced"] == 2
    assert last["uploads_failed"] == 2
    assert last["failure_reason"] == "all 2 upload(s) failed; videos kept in data/output"
    assert alerts == [last["failure_reason"]]


def test_one_failed_upload_out_of_two_is_still_a_success(monkeypatch, tmp_path):
    answers = iter(["yt1", None])
    state_file, alerts = _setup(monkeypatch, tmp_path, _two_scripts(), lambda *a: next(answers))
    monkeypatch.setattr(run_pipeline, "_check_time_budget", lambda *a, **k: True)
    monkeypatch.setattr(run_pipeline, "pull_and_analyze", lambda: True)

    run_pipeline.run_pipeline()

    last = _runs(state_file)[-1]
    assert last["status"] == "success"
    assert last["uploads_failed"] == 1
    assert alerts == []


def test_a_dry_run_is_not_a_failed_upload(monkeypatch, tmp_path):
    def _no_upload(*a):
        raise AssertionError("dry run must not upload")

    state_file, alerts = _setup(monkeypatch, tmp_path, _two_scripts(), _no_upload)
    monkeypatch.setattr(run_pipeline, "_check_time_budget", lambda *a, **k: True)

    run_pipeline.run_pipeline(dry_run=True)

    last = _runs(state_file)[-1]
    assert last["status"] == "success"
    assert last["uploads_failed"] == 0
    assert alerts == []
