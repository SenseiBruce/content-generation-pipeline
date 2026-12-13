"""Second-channel support: registry, video-studio import, topics, script writer, CLI."""

import json
import sys
import types
from pathlib import Path

import pytest

import run_channel
from channels import CHANNELS, base, get_channel, llm, scriptwriter, topics, video_studio
from channels.psych import CHANNEL as PSYCH
from channels.topics import Topic

SCENE_SCRIPT = {
    "title": "The Power of Reframing",
    "hook": "What if every setback was secretly a setup?",
    "script": "Body text.",
    "call_to_action": "Follow for more.",
    "nlp_concept": "Reframing",
    "hashtags": ["#NLP", "mindset"],
    "scenes": [
        {
            "time": "0-10s",
            "text": "What if every setback was secretly a setup?",
            "overlayConcepts": ["setback", "setup"],
            "imagePrompt": "A broken bridge at dawn",
        },
        {"time": "10-25s", "text": "Reframing changes the meaning.", "imagePrompt": "A frame"},
        {"time": "25-40s", "text": "", "imagePrompt": "skipped: no words"},
        {"time": "40-50s", "text": "Follow for more.", "imagePrompt": "Sunrise"},
    ],
}

TIMED_SCRIPT = {
    "title": "Anchoring: Instant Confidence",
    "hook": "You can switch on confidence in two seconds.",
    "script": (
        "Athletes use a trick called anchoring. They link a gesture to a feeling. "
        "Recall your most confident moment. Press thumb and finger together at its peak. "
        "Repeat it five times. Now the gesture brings the feeling back."
    ),
    "call_to_action": "Try it before your next meeting.",
    "voiceover_tone": "calm and assured",
    "visual_prompts": [
        "0-10s: A sprinter in the blocks, Overlay: 'TWO SECONDS'",
        "10-25s: Glowing neural pathways linking a hand to a heart",
        "25-40s: Close-up of thumb and finger pressing together",
        "40-50s: A person walking confidently into a bright office",
    ],
    "keywords": ["anchoring", "confidence"],
}


@pytest.fixture
def tmp_root(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "ROOT", tmp_path)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    return tmp_path


def test_registry_and_channel_defaults(monkeypatch):
    assert get_channel("psych") is PSYCH
    assert "psych" in CHANNELS
    with pytest.raises(KeyError, match="unknown channel"):
        get_channel("nope")
    assert len(PSYCH.topics) >= 50
    assert len(set(t.lower() for t in PSYCH.topics)) == len(PSYCH.topics)
    assert PSYCH.voice_for("edge")
    monkeypatch.setenv("PSYCH_VOICE", "en-GB-SoniaNeural")
    monkeypatch.setenv("PSYCH_CHANNEL_NAME", "Mind Shift")
    assert PSYCH.voice_for("edge") == "en-GB-SoniaNeural"
    assert PSYCH.display_name == "Mind Shift"


def test_hashtags_dedupe_and_strip():
    tags = PSYCH.hashtags(["#NLP", "nlp", "Mind Set"])
    assert tags[0] == "NLP"
    assert "MindSet" in tags
    assert sum(1 for t in tags if t.lower() == "nlp") == 1


def test_parse_time_range():
    assert video_studio.parse_time_range("10-25s: A light") == (10.0, 25.0, "A light")
    assert video_studio.parse_time_range("0 – 10s A storm") == (0.0, 10.0, "A storm")
    assert video_studio.parse_time_range("no time here") == (None, None, "no time here")


def test_scene_script_to_plan():
    plan = video_studio.to_plan(SCENE_SCRIPT, PSYCH)
    assert plan.title == "The Power of Reframing"
    assert plan.style == PSYCH.style
    assert plan.aspect_ratio == "9:16"
    assert [s.id for s in plan.scenes] == [1, 2, 3]  # the wordless beat is dropped
    assert plan.scenes[0].visual_prompt == "A broken bridge at dawn"
    assert plan.scenes[0].on_screen_text == "SETBACK · SETUP"
    assert plan.scenes[0].model_dump()["time"] == [0.0, 10.0]


def test_timed_prompt_script_to_plan():
    plan = video_studio.to_plan(TIMED_SCRIPT, PSYCH)
    scenes = plan.scenes
    assert len(scenes) == 4
    assert scenes[0].narration.startswith("You can switch on confidence")
    assert scenes[-1].narration.endswith("Try it before your next meeting.")
    assert scenes[0].on_screen_text == "TWO SECONDS"
    assert "Overlay" not in scenes[0].visual_prompt
    assert scenes[1].visual_prompt.startswith("Glowing neural pathways")
    # every sentence of the body is said exactly once, in order
    said = " ".join(s.narration for s in scenes)
    assert said.count("Athletes use a trick") == 1
    assert said.index("Athletes") < said.index("Repeat it five times")
    assert plan.model_dump()["voiceover_tone"] == "calm and assured"


def test_timed_script_without_prompts_uses_parser():
    plan = video_studio.to_plan({"title": "Plain", "hook": "One.", "script": "Two. Three."})
    assert plan.title == "Plain"
    assert "One." in plan.scenes[0].narration


def test_to_plan_rejects_empty():
    with pytest.raises(ValueError):
        video_studio.to_plan({"title": "Nothing"})
    with pytest.raises(ValueError):
        video_studio.to_plan([])  # type: ignore[arg-type]


def test_share_sentences_never_leaves_a_slot_empty():
    groups = video_studio._share_sentences(["a b", "c d", "e f", "g h"], [15.0, 15.0])
    assert all(groups)
    assert sum(len(g) for g in groups) == 4
    assert video_studio._share_sentences(["only"], [1.0, 1.0]) == [["only"], []]


def test_metadata_shape():
    meta = video_studio.metadata(SCENE_SCRIPT, PSYCH)
    assert meta["channel"] == "psych"
    assert meta["title"] == "The Power of Reframing"
    assert meta["tags"][:2] == ["NLP", "mindset"]
    assert "Technique: Reframing" in meta["description"]
    assert "not medical" in meta["description"]
    assert meta["publish_slots"] == list(PSYCH.publish_slots)


def test_load_json_and_ts(tmp_path):
    js = tmp_path / "a.json"
    js.write_text(json.dumps(TIMED_SCRIPT), encoding="utf-8")
    assert video_studio.load(js)["title"] == TIMED_SCRIPT["title"]
    ts = tmp_path / "script.ts"
    ts.write_text(
        'export const script = {\n  "title": "From TS",\n  "hook": "Hi.",\n  "script": "There.",\n};\n',
        encoding="utf-8",
    )
    assert video_studio.load(ts)["title"] == "From TS"


def test_summarize_vault(tmp_path):
    (tmp_path / "good.json").write_text(json.dumps(SCENE_SCRIPT), encoding="utf-8")
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    rows = {r["file"]: r for r in video_studio.summarize_vault(tmp_path)}
    assert rows["good.json"]["valid"] and rows["good.json"]["scenes"] == 4
    assert rows["bad.json"]["valid"] is False
    report = run_channel.vault_report(tmp_path)
    assert "1 of 2 scripts" in report


def test_fetch_trends_uses_bounded_request(monkeypatch):
    calls = {}

    class Resp:
        content = b"<rss/>"

        def raise_for_status(self):
            return None

    def fake_get(url, **kwargs):
        calls["url"], calls["timeout"] = url, kwargs.get("timeout")
        return Resp()

    fake_feedparser = types.SimpleNamespace(
        parse=lambda data: types.SimpleNamespace(
            entries=[{"title": "Super Bowl"}, {"title": " "}, {"title": "Weather"}]
        )
    )
    monkeypatch.setitem(sys.modules, "feedparser", fake_feedparser)
    monkeypatch.setattr(topics.http_client, "get", fake_get)
    assert topics.fetch_trends("US") == ["Super Bowl", "Weather"]
    assert calls["url"].endswith("geo=US")
    assert calls["timeout"] == topics.TRENDS_TIMEOUT

    def timeout(url, **kwargs):
        raise TimeoutError("stalled")

    monkeypatch.setattr(topics.http_client, "get", timeout)
    assert topics.fetch_trends("US") == []


def test_topic_state_rotation(tmp_root):
    first = topics.pick(PSYCH, use_llm=False)
    assert first.concept == PSYCH.topics[0]
    topics.record_used(PSYCH, first, video="x.mp4")
    state = json.loads((tmp_root / "data/channels/psych/state.json").read_text())
    assert state["used"][0]["concept"] == first.concept
    assert topics.pick(PSYCH, use_llm=False).concept == PSYCH.topics[1]


def test_topic_picker_uses_llm_answer(tmp_root, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(
        llm,
        "ask_json",
        lambda *a, **k: {"trend": "Super Bowl", "concept": "Anchoring", "angle": "Calm nerves."},
    )
    topic = topics.pick(PSYCH, trends=["Super Bowl", "Weather"])
    assert topic == Topic(concept="Anchoring", trend="Super Bowl", angle="Calm nerves.")
    assert topic.label == "Anchoring (Super Bowl)"


def test_topic_picker_drops_invented_trend_and_survives_errors(tmp_root, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(llm, "ask_json", lambda *a, **k: {"trend": "Made up", "concept": "Rapport"})
    assert topics.pick(PSYCH, trends=["Real trend"]).trend is None

    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(llm, "ask_json", boom)
    assert topics.pick(PSYCH, trends=[]).concept == PSYCH.topics[0]


def test_scriptwriter_template_and_fallback(tmp_root, monkeypatch):
    data = scriptwriter.write(PSYCH, Topic(concept="Anchoring"), use_llm=False)
    assert [s["time"] for s in data["scenes"]] == list(scriptwriter.BEATS)
    assert video_studio.to_plan(data, PSYCH).scenes

    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(llm, "ask_json", lambda *a, **k: {"title": "No scenes"})
    assert scriptwriter.write(PSYCH, Topic(concept="Anchoring"))["nlp_concept"] == "Anchoring"

    captured = {}

    def fake(system, user, **k):
        captured["system"] = system
        return dict(SCENE_SCRIPT)

    monkeypatch.setattr(llm, "ask_json", fake)
    out = scriptwriter.write(PSYCH, Topic(concept="Reframing"))
    assert out["title"] == "The Power of Reframing"
    assert "Never diagnose" in captured["system"]


def test_llm_requires_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert llm.available() is False
    with pytest.raises(RuntimeError):
        llm.ask_json("s", "u")


def test_llm_parses_json(monkeypatch):
    class Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": 'Sure: {"a": 1}'}}]}

    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(llm.http_client, "post", lambda *a, **k: Resp())
    assert llm.ask_json("s", "u") == {"a": 1}


def test_cli_list_and_errors(tmp_root, capsys):
    assert run_channel.main(["--list"]) == 0
    assert "psych" in capsys.readouterr().out
    assert run_channel.main([]) == 2
    assert run_channel.main(["nope"]) == 2


def test_cli_plan_only_offline(tmp_root, capsys):
    assert run_channel.main(["psych", "--no-llm", "--plan-only", "--topic", "Anchoring"]) == 0
    folders = list((tmp_root / "data/channels/psych/videos").iterdir())
    assert len(folders) == 1
    folder = folders[0]
    plan = json.loads((folder / "plan.json").read_text())
    assert len(plan["scenes"]) == 4 and all(s["visual_prompt"] for s in plan["scenes"])
    meta = json.loads((folder / "metadata.json").read_text())
    assert meta["channel"] == "psych"
    assert (folder / "script.json").exists()
    # a plan-only run does not use up the topic
    assert topics.load_state(PSYCH)["used"] == []


def test_cli_from_video_studio_plan_only(tmp_root, tmp_path):
    src = tmp_path / "latest.json"
    src.write_text(json.dumps(TIMED_SCRIPT), encoding="utf-8")
    out = tmp_path / "out"
    assert (
        run_channel.main(
            ["psych", "--no-llm", "--plan-only", "--from-video-studio", str(src), "--out", str(out)]
        )
        == 0
    )
    assert (out / "anchoring-instant-confidence" / "plan.json").exists()


def test_cli_render_records_topic(tmp_root, monkeypatch):
    calls = {}

    class Result:
        final = Path("final.mp4")
        duration = 48.0

        class plan:  # noqa: N801 - mimics the attribute
            scenes = [1, 2, 3, 4]

    def fake_render(plan, folder, opts):
        calls["opts"] = opts
        return Result()

    monkeypatch.setattr(run_channel, "render", fake_render)
    assert run_channel.main(["psych", "--no-llm", "--topic", "Mirroring", "--tts", "edge"]) == 0
    assert calls["opts"].voice == PSYCH.voices["edge"]
    assert topics.load_state(PSYCH)["used"][0]["concept"] == "Mirroring"
