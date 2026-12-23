"""ElevenLabs hears the neighbouring lines; the cache doesn't depend on them."""

import base64
import shutil

import pytest

from studio import voice


class Reply:
    def __init__(self, status=200):
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return {"audio_base64": base64.b64encode(b"\x01" * 2000).decode()}


@pytest.fixture
def calls(monkeypatch):
    sent = []
    replies = []

    def post(url, **kwargs):
        sent.append(kwargs["json"])
        return replies.pop(0) if replies else Reply()

    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    monkeypatch.delenv("ELEVENLABS_MODEL", raising=False)
    monkeypatch.setattr("pipeline.http_client.post", post)
    monkeypatch.setattr(voice, "probe_duration", lambda path: 1.0)
    monkeypatch.setattr(voice, "_whisper_words", lambda path, text: None)
    sent_and_replies = type("Calls", (), {"sent": sent, "replies": replies})
    return sent_and_replies


def _say(folder, **context):
    return voice.synthesize("Here is why.", 2, folder, "elevenlabs", "v1", **context)


def test_neighbours_are_sent_and_cleaned(calls, tmp_path):
    _say(tmp_path, before="Gold *hit* a record.", after="x" * 900)
    body = calls.sent[0]
    assert body["text"] == "Here is why."
    assert body["previous_text"] == "Gold hit a record."
    assert body["next_text"] == "x" * voice.CONTEXT_CHARS


def test_first_scene_and_v3_send_no_context(calls, tmp_path, monkeypatch):
    _say(tmp_path / "a")
    monkeypatch.setenv("ELEVENLABS_MODEL", "eleven_v3")
    _say(tmp_path / "b", before="Gold hit a record.")
    assert not any(k in body for body in calls.sent for k in ("previous_text", "next_text"))


def test_a_model_that_refuses_context_is_asked_without_it(calls, tmp_path):
    calls.replies.append(Reply(400))
    assert _say(tmp_path, before="Gold hit a record.").duration == 1.0
    assert "previous_text" in calls.sent[0] and "previous_text" not in calls.sent[1]


def test_editing_a_neighbour_costs_nothing_here(calls, tmp_path):
    _say(tmp_path, before="Gold hit a record.")
    _say(tmp_path, before="Silver hit a record.")
    assert len(calls.sent) == 1


def test_cached_voice_survives_moving_the_folder(calls, tmp_path):
    _say(tmp_path / "old")
    shutil.move(tmp_path / "old", tmp_path / "new")
    audio = _say(tmp_path / "new")
    assert len(calls.sent) == 1 and audio.path.startswith(str(tmp_path / "new"))
