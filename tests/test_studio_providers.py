import base64
import json
from pathlib import Path

import pytest

from studio import director, visuals, voice
from studio.captions import build_ass, build_srt, group_words
from studio.models import Scene, VideoPlan, WordTiming


class FakeResponse:
    def __init__(self, payload=None, content=b"", text=""):
        self._payload = payload
        self.content = content
        self.text = text or json.dumps(payload or {})

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _plan() -> VideoPlan:
    return VideoPlan(
        title="Gold",
        scenes=[
            Scene(id=1, narration="Gold hit a record.", visual_prompt="vault door"),
            Scene(id=2, narration="You should know why."),
        ],
    )


def test_director_uses_llm_prompts(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    reply = {
        "style": "warm film look",
        "scenes": [
            {"id": 1, "visual_prompt": "a giant vault door opening", "motion_prompt": "push in"},
            {"id": 2, "visual_prompt": "a woman reading news", "motion_prompt": "pan left"},
        ],
    }
    sent = {}

    def fake_post(url, **kwargs):
        sent.update(kwargs["json"])
        return FakeResponse({"choices": [{"message": {"content": json.dumps(reply)}}]})

    monkeypatch.setattr("pipeline.http_client.post", fake_post)
    plan = director.direct(_plan())
    assert plan.style == "warm film look"
    assert plan.scenes[1].visual_prompt == "a woman reading news"
    assert plan.scenes[0].motion_prompt == "push in"
    # The scriptwriter's visual note is passed to the LLM.
    assert "vault door" in sent["messages"][1]["content"]
    prompt = director.image_prompt(plan, 0)
    assert "warm film look" in prompt and "no text" in prompt


def test_director_falls_back_without_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    plan = director.direct(_plan())
    assert plan.scenes[0].visual_prompt == "vault door"
    assert "record" in plan.scenes[0].visual_prompt or plan.scenes[1].visual_prompt
    assert plan.scenes[1].visual_prompt.startswith("A cinematic scene")
    assert plan.style == director.DEFAULT_STYLE


def test_estimated_word_timings_cover_duration():
    words = voice.estimate_word_timings("One two three, four.", 2.0)
    assert [w.text for w in words] == ["One", "two", "three,", "four."]
    assert words[0].start >= 0 and words[-1].end <= 2.0
    assert all(a.end <= b.start + 1e-6 for a, b in zip(words, words[1:]))


def test_elevenlabs_character_alignment_becomes_words(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    chars = list("Hi you")
    payload = {
        "audio_base64": base64.b64encode(b"mp3").decode(),
        "alignment": {
            "characters": chars,
            "character_start_times_seconds": [0.0, 0.1, 0.2, 0.3, 0.4, 0.5],
            "character_end_times_seconds": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6],
        },
    }
    monkeypatch.setattr("pipeline.http_client.post", lambda *a, **k: FakeResponse(payload))
    words = voice._elevenlabs("Hi you", "voice", tmp_path / "a.mp3")
    assert [(w.text, w.start, w.end) for w in words] == [("Hi", 0.0, 0.2), ("you", 0.3, 0.6)]


def test_auto_provider_selection(monkeypatch):
    for key in (
        "ELEVENLABS_API_KEY",
        "RUNWARE_API_KEY",
        "FAL_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    assert voice.pick_provider("auto") == "edge"
    assert visuals.pick_image_provider("auto") == "pollinations"
    monkeypatch.setenv("FAL_KEY", "x")
    assert visuals.pick_image_provider("auto") == "fal"
    with pytest.raises(ValueError):
        visuals.pick_image_provider("midjourney")


def test_fal_queue_polls_until_complete(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("FAL_KEY", "k")
    monkeypatch.setattr(visuals.time, "sleep", lambda s: None)
    statuses = iter(["IN_QUEUE", "IN_PROGRESS", "COMPLETED"])
    calls = []

    def fake_post(url, **kwargs):
        calls.append(("post", url, kwargs["json"]))
        return FakeResponse(
            {"request_id": "r1", "status_url": "https://q/s", "response_url": "https://q/r"}
        )

    def fake_get(url, **kwargs):
        calls.append(("get", url))
        if url == "https://q/s":
            return FakeResponse({"status": next(statuses)})
        if url == "https://q/r":
            return FakeResponse({"video": {"url": "https://cdn/v.mp4"}})
        return FakeResponse(content=b"\x00" * 5000)

    monkeypatch.setattr("pipeline.http_client.post", fake_post)
    monkeypatch.setattr("pipeline.http_client.get", fake_get)
    image = tmp_path / "img.png"
    image.write_bytes(b"\x89PNG" + b"\x00" * 2000)
    out = visuals.animate_image(image, "slow push in", 6.0, 1, "9:16", tmp_path)
    assert out.exists() and out.stat().st_size == 5000
    payload = calls[0][2]
    assert payload["image_url"].startswith("data:image/png;base64,")
    assert payload["num_frames"] == 97  # 6s at 16fps + 1
    assert calls[0][1].endswith(visuals.DEFAULT_FAL_VIDEO_MODEL)


def test_runware_image(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("RUNWARE_API_KEY", "k")
    monkeypatch.setattr(
        "pipeline.http_client.post",
        lambda *a, **k: FakeResponse({"data": [{"imageURL": "https://img/1.png"}]}),
    )
    monkeypatch.setattr(
        "pipeline.http_client.get", lambda *a, **k: FakeResponse(content=b"p" * 2000)
    )
    path = visuals.generate_image("a vault", 3, "16:9", tmp_path, "runware")
    assert path.name.startswith("image_03_") and path.stat().st_size == 2000
    # Cached on the second call: no network needed.
    monkeypatch.setattr("pipeline.http_client.post", None)
    assert visuals.generate_image("a vault", 3, "16:9", tmp_path, "runware") == path


def test_captions_highlight_each_word():
    words = [
        WordTiming(text="Gold", start=0.0, end=0.4),
        WordTiming(text="hit", start=0.4, end=0.7),
        WordTiming(text="records.", start=0.7, end=1.2),
        WordTiming(text="Why?", start=1.5, end=1.9),
    ]
    assert [len(g) for g in group_words(words, 3)] == [3, 1]
    ass = build_ass(words, (1080, 1920), titles=[(0.0, 2.0, "1,000 tonnes")])
    dialogue = [ln for ln in ass.splitlines() if ln.startswith("Dialogue: 0")]
    assert len(dialogue) == 4
    assert "{\\c&H0000E5FF&" in dialogue[0] and "GOLD" in dialogue[0]
    assert "Title,,0,0,0,,1,000 TONNES" in ass
    srt = build_srt(words)
    assert "00:00:00,000 --> 00:00:01,200" in srt


def test_audio_cache_key_tracks_tts_settings(monkeypatch, tmp_path: Path):
    calls = []

    def fake_provider(text, voice_name, out):
        calls.append(text)
        out.write_bytes(b"x")
        return [WordTiming(text="hi", start=0.0, end=0.5)]

    monkeypatch.setitem(voice.PROVIDERS, "fake", (fake_provider, "mp3"))
    monkeypatch.setattr(voice, "probe_duration", lambda p: 1.0)
    monkeypatch.setenv("OPENAI_TTS_MODEL", "a")
    voice.synthesize("hi", 1, tmp_path, "fake")
    voice.synthesize("hi", 1, tmp_path, "fake")
    assert len(calls) == 1  # cached
    monkeypatch.setenv("OPENAI_TTS_MODEL", "b")
    voice.synthesize("hi", 1, tmp_path, "fake")
    assert len(calls) == 2


def test_image_cache_key_tracks_model(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("STUDIO_FAL_IMAGE_MODEL", "a")
    calls = []
    monkeypatch.setitem(
        visuals.IMAGE_PROVIDERS,
        "fal",
        lambda p, a, out: (calls.append(1), out.write_bytes(b"x" * 2000)),
    )
    first = visuals.generate_image("vault", 1, "9:16", tmp_path, "fal")
    assert visuals.generate_image("vault", 1, "9:16", tmp_path, "fal") == first
    monkeypatch.setenv("STUDIO_FAL_IMAGE_MODEL", "b")
    assert visuals.generate_image("vault", 1, "9:16", tmp_path, "fal") != first
    assert len(calls) == 2


def test_kling_jwt_is_valid_hs256():
    import hashlib
    import hmac

    from studio import kling

    token = kling.make_jwt("ak", "sk", now=1000)
    head, body, sig = token.split(".")
    pad = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
    assert json.loads(base64.urlsafe_b64decode(pad(body))) == {"iss": "ak", "exp": 2800, "nbf": 995}
    expected = hmac.new(b"sk", f"{head}.{body}".encode(), hashlib.sha256).digest()
    assert base64.urlsafe_b64decode(pad(sig)) == expected


def test_kling_image_to_video(monkeypatch, tmp_path: Path):
    from studio import kling

    monkeypatch.setenv("KLING_API_KEY", "key")
    monkeypatch.delenv("KLING_VIDEO_MODEL", raising=False)
    monkeypatch.setattr(kling.time, "sleep", lambda s: None)
    statuses = iter(["submitted", "processing", "succeeded"])
    sent = {}

    def fake_post(url, **kwargs):
        sent["url"], sent["json"], sent["headers"] = url, kwargs["json"], kwargs["headers"]
        return FakeResponse({"code": 0, "data": {"id": "t1", "status": "submitted"}})

    def fake_get(url, **kwargs):
        if url.endswith("/tasks"):
            assert kwargs["params"] == {"task_ids": "t1"}
            status = next(statuses)
            outputs = (
                [{"type": "video", "url": "https://kling/v.mp4"}] if status == "succeeded" else []
            )
            return FakeResponse(
                {"code": 0, "data": [{"id": "t1", "status": status, "outputs": outputs}]}
            )
        return FakeResponse(content=b"\x00" * 4000)

    monkeypatch.setattr("pipeline.http_client.post", fake_post)
    monkeypatch.setattr("pipeline.http_client.get", fake_get)
    image = tmp_path / "img.png"
    image.write_bytes(b"\x89PNG" + b"\x00" * 2000)
    out = visuals.animate_image(image, "slow push in", 7.2, 2, "9:16", tmp_path, "kling")
    assert out.stat().st_size == 4000
    assert sent["url"] == "https://api-singapore.klingai.com/image-to-video/kling-3.0"
    assert sent["headers"]["Authorization"] == "Bearer key"
    contents = {c["type"]: c for c in sent["json"]["contents"]}
    assert contents["prompt"]["text"] == "slow push in"
    assert base64.b64decode(contents["first_frame"]["url"]) == image.read_bytes()
    assert sent["json"]["settings"]["duration"] == 8
    assert sent["json"]["settings"]["audio"] == "off"
    assert kling.clip_seconds(7.2, "kling-2.6") == 10
    assert kling.clip_seconds(1.0, "kling-3.0") == 3


def test_kling_is_preferred_when_keyed(monkeypatch):
    for key in ("RUNWARE_API_KEY", "FAL_KEY", "KLING_ACCESS_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("KLING_API_KEY", raising=False)
    assert visuals.pick_animator("auto") == "kenburns"
    monkeypatch.setenv("RUNWARE_API_KEY", "r")
    monkeypatch.setenv("KLING_API_KEY", "k")
    assert visuals.pick_image_provider("auto") == "kling"
    assert visuals.pick_animator("auto") == "kling"


def test_setup_check_reports_bad_elevenlabs_voice(monkeypatch):
    from studio import doctor

    monkeypatch.setenv("ELEVENLABS_API_KEY", "e")
    monkeypatch.setenv("STUDIO_VOICE", "missing")
    monkeypatch.setenv("KLING_API_KEY", "k")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    class R(FakeResponse):
        status_code = 200

    def fake_get(url, **kwargs):
        if "elevenlabs" in url:
            return R({"voices": [{"voice_id": "v1", "name": "Adam"}]})
        return R({"code": 0, "data": []})

    monkeypatch.setattr("pipeline.http_client.get", fake_get)
    checks = doctor.run_checks()
    by_stage = {c.stage: c for c in checks}
    assert by_stage["voice"].provider == "elevenlabs" and not by_stage["voice"].ok
    assert "Adam (v1)" in by_stage["voice"].detail
    assert by_stage["visuals"].ok and by_stage["motion"].provider == "kling"
    monkeypatch.setenv("STUDIO_VOICE", "v1")
    assert all(c.ok for c in doctor.run_checks() if c.stage == "voice")
