"""The finance channel's voice step: how text is read out, and how Voicebox failures are handled."""

from __future__ import annotations

from pathlib import Path

import pytest
import requests

from agents import voicer
from pipeline import http_client


@pytest.mark.parametrize(
    ("raw", "spoken"),
    [
        ("Tax relief of ₹5,000 crore announced", "Tax relief of 5,000 crore rupees announced"),
        ("You now pay Rs. 500 a month", "You now pay 500 rupees a month"),
        ("₹12 lakh income is tax free", "12 lakh rupees income is tax free"),
        ("A ₹2cr flat", "A 2 crore rupees flat"),
        ("A ₹1.5 lakh crore budget", "A 1.5 lakh crore rupees budget"),
        ("Rs 2 lakh cr deficit", "2 lakh crore rupees deficit"),
        ("INR 1.5 trillion", "1.5 trillion rupees"),
        ("Rates rose—and markets fell…", "Rates rose, and markets fell..."),
        ("Returns of 5–7% in FY2024–25", "Returns of 5 to 7% in FY2024 to 25"),
        ("The ₹ fell against the dollar", "The rupee fell against the dollar"),
        ("It’s “big” news", 'It\'s "big" news'),
        ("RBI hikes 🚀  repo   rate", "RBI hikes repo rate"),
    ],
)
def test_text_is_written_the_way_it_should_be_read(raw, spoken):
    assert voicer._sanitize_text(raw) == spoken


def test_words_either_side_of_a_dash_stay_apart():
    assert "ratesand" not in voicer._sanitize_text("rates—and").replace(" ", "")


class _Resp:
    def __init__(self, status: int, json_data=None, body: bytes = b"", fail_mid_stream=False):
        self.status_code = status
        self._json = json_data
        self._body = body
        self._fail = fail_mid_stream

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            resp = requests.Response()
            resp.status_code = self.status_code
            raise requests.HTTPError(f"{self.status_code}", response=resp)

    def iter_content(self, chunk_size=8192):
        yield self._body[:3]
        if self._fail:
            raise requests.ConnectionError("connection reset mid-download")
        yield self._body[3:]


@pytest.fixture
def voicebox(monkeypatch, tmp_path):
    """Script Voicebox's answers: lists of POST and GET responses (or exceptions), one per call."""
    waits: list[float] = []
    monkeypatch.setattr(voicer, "VOICEBOX_PROFILE_ID", "profile-1")
    monkeypatch.setattr(voicer, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(voicer.time, "sleep", waits.append)
    for name in ("VOICEBOX_RETRIES", "VOICEBOX_RETRY_DELAY"):
        monkeypatch.delenv(name, raising=False)
    calls = {"post": [], "get": []}

    def script(posts, gets):
        def answer(kind, plan):
            def fn(url, **kwargs):
                calls[kind].append(url)
                step = plan[min(len(calls[kind]), len(plan)) - 1]
                if isinstance(step, BaseException):
                    raise step
                return step

            return fn

        monkeypatch.setattr(http_client, "post", answer("post", posts))
        monkeypatch.setattr(http_client, "get", answer("get", gets))
        return calls, waits

    return script


def _scene():
    return {"id": 1, "voice_over": "The RBI held the repo rate at 6.5 percent today."}


def test_a_loading_model_is_waited_for_instead_of_dropping_the_video(voicebox, tmp_path):
    calls, waits = voicebox(
        posts=[_Resp(202), _Resp(200, {"id": "gen1"})],
        gets=[_Resp(200, body=b"RIFFaudio-bytes")],
    )
    wav = voicer.synthesize_scene(_scene(), "story")
    assert wav is not None
    assert wav.read_bytes() == b"RIFFaudio-bytes"
    assert len(calls["post"]) == 2
    assert waits == [5.0]


def test_a_dropped_connection_is_tried_again_with_longer_waits(voicebox):
    calls, waits = voicebox(
        posts=[
            requests.ConnectionError("refused"),
            _Resp(503),
            _Resp(200, {"id": "gen1"}),
        ],
        gets=[_Resp(200, body=b"RIFFok")],
    )
    assert voicer.synthesize_scene(_scene(), "story") is not None
    assert len(calls["post"]) == 3
    assert waits == [5.0, 10.0]


def test_a_cut_off_download_is_never_cached(voicebox, tmp_path):
    voicebox(
        posts=[_Resp(200, {"id": "gen1"})],
        gets=[_Resp(200, body=b"RIFF" + b"x" * 400, fail_mid_stream=True)],
    )
    assert voicer.synthesize_scene(_scene(), "story") is None
    assert list((tmp_path / "story").iterdir()) == []  # nothing for the next run to reuse


def test_a_refused_request_is_not_retried(voicebox):
    calls, waits = voicebox(posts=[_Resp(400)], gets=[])
    assert voicer.synthesize_scene(_scene(), "story") is None
    assert len(calls["post"]) == 1
    assert waits == []


def test_retries_can_be_turned_down(voicebox, monkeypatch):
    monkeypatch.setenv("VOICEBOX_RETRIES", "1")
    calls, waits = voicebox(posts=[_Resp(202)], gets=[])
    assert voicer.synthesize_scene(_scene(), "story") is None
    assert len(calls["post"]) == 1
    assert waits == []


def test_gives_up_after_the_last_try(voicebox, tmp_path):
    calls, waits = voicebox(posts=[_Resp(500)], gets=[])
    assert voicer.synthesize_scene(_scene(), "story") is None
    assert len(calls["post"]) == 3
    assert list((tmp_path / "story").iterdir()) == []


def test_the_rupee_amount_reaches_voicebox_spoken(voicebox, monkeypatch):
    calls, _ = voicebox(posts=[_Resp(200, {"id": "g"})], gets=[_Resp(200, body=b"RIFFok")])
    sent: list = []
    original = http_client.post

    def capture(url, **kwargs):
        sent.append(kwargs["json"]["text"])
        return original(url, **kwargs)

    monkeypatch.setattr(http_client, "post", capture)
    voicer.synthesize_scene({"id": 2, "voice_over": "Save ₹50,000 a year"}, "story")
    assert sent == ["Save 50,000 rupees a year"]


def test_cached_audio_is_reused_without_calling_voicebox(voicebox, tmp_path):
    calls, _ = voicebox(posts=[_Resp(500)], gets=[])
    story_dir = Path(tmp_path) / "story"
    story_dir.mkdir()
    (story_dir / "voice_01.wav").write_bytes(b"R" * 200)
    assert voicer.synthesize_scene(_scene(), "story") == story_dir / "voice_01.wav"
    assert calls["post"] == []


def test_the_voice_step_stops_at_the_first_failed_scene(voicebox):
    calls, _ = voicebox(posts=[_Resp(500)], gets=[])
    script = {
        "metadata": {"story_hash": "story"},
        "scenes": [
            {"id": 1, "voice_over": "First scene."},
            {"id": 2, "voice_over": "Second scene."},
        ],
    }
    assert voicer.synthesize_all(script) == {}
    assert len(calls["post"]) == 3  # scene 1's three tries, none for scene 2
