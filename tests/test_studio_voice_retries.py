"""The voice step tries a failed provider call again, but not one that can't succeed."""

from pathlib import Path

import pytest
import requests

from studio import voice
from studio.models import WordTiming


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    waits = []
    monkeypatch.setattr(voice.time, "sleep", waits.append)
    monkeypatch.setattr(voice, "probe_duration", lambda p: 1.0)
    for name in ("STUDIO_VOICE_RETRIES", "STUDIO_VOICE_RETRY_DELAY"):
        monkeypatch.delenv(name, raising=False)
    return waits


def _provider(monkeypatch, outcomes):
    """A fake provider that fails or writes audio as `outcomes` says, one per call."""
    calls = []

    def fake(text, voice_name, out: Path):
        calls.append(out)
        step = outcomes[min(len(calls), len(outcomes)) - 1]
        if isinstance(step, BaseException):
            out.write_bytes(b"partial")  # a half-written file must not survive
            raise step
        out.write_bytes(step)
        return [WordTiming(text="hi", start=0.0, end=0.5)]

    monkeypatch.setitem(voice.PROVIDERS, "fake", (fake, "mp3"))
    return calls


def _http_error(status: int) -> requests.HTTPError:
    resp = requests.Response()
    resp.status_code = status
    return requests.HTTPError(f"{status} error", response=resp)


def test_a_dropped_connection_is_tried_again(monkeypatch, tmp_path, _fast):
    calls = _provider(monkeypatch, [ConnectionError("reset"), OSError("timeout"), b"audio"])
    audio = voice.synthesize("hi there", 1, tmp_path, "fake")
    assert len(calls) == 3
    assert Path(audio.path).read_bytes() == b"audio"
    assert _fast == [2.0, 4.0]  # waits double


def test_gives_up_after_the_last_try_and_leaves_no_file(monkeypatch, tmp_path):
    calls = _provider(monkeypatch, [ConnectionError("down")])
    with pytest.raises(ConnectionError):
        voice.synthesize("hi", 1, tmp_path, "fake")
    assert len(calls) == 3
    assert list(tmp_path.iterdir()) == []  # nothing for the cache to pick up


def test_empty_audio_counts_as_a_failure(monkeypatch, tmp_path):
    calls = _provider(monkeypatch, [b"", b"audio"])
    voice.synthesize("hi", 1, tmp_path, "fake")
    assert len(calls) == 2


@pytest.mark.parametrize(
    "status,tries", [(401, 1), (400, 1), (404, 1), (429, 3), (503, 3), (408, 3)]
)
def test_refused_requests_fail_at_once(monkeypatch, tmp_path, status, tries):
    calls = _provider(monkeypatch, [_http_error(status)])
    with pytest.raises(requests.HTTPError):
        voice.synthesize("hi", 1, tmp_path, "fake")
    assert len(calls) == tries


def test_missing_key_fails_at_once(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(voice.VoiceSetupError):
        voice.synthesize("hi", 1, tmp_path, "openai")
    assert issubclass(voice.VoiceSetupError, RuntimeError)  # old callers still catch it


def test_missing_package_fails_at_once(monkeypatch, tmp_path):
    calls = _provider(monkeypatch, [ImportError("No module named edge_tts")])
    with pytest.raises(ImportError):
        voice.synthesize("hi", 1, tmp_path, "fake")
    assert len(calls) == 1


def test_settings_change_tries_and_wait(monkeypatch, tmp_path, _fast):
    monkeypatch.setenv("STUDIO_VOICE_RETRIES", "5")
    monkeypatch.setenv("STUDIO_VOICE_RETRY_DELAY", "0.5")
    calls = _provider(monkeypatch, [ConnectionError("x")] * 4 + [b"audio"])
    voice.synthesize("hi", 1, tmp_path, "fake")
    assert len(calls) == 5 and _fast == [0.5, 1.0, 2.0, 4.0]

    monkeypatch.setenv("STUDIO_VOICE_RETRIES", "1")
    calls = _provider(monkeypatch, [ConnectionError("x")])
    with pytest.raises(ConnectionError):
        voice.synthesize("other text", 2, tmp_path, "fake")
    assert len(calls) == 1

    monkeypatch.setenv("STUDIO_VOICE_RETRIES", "lots")  # not a number: default
    calls = _provider(monkeypatch, [ConnectionError("x")])
    with pytest.raises(ConnectionError):
        voice.synthesize("third text", 3, tmp_path, "fake")
    assert len(calls) == 3


def test_silent_voice_is_never_retried(monkeypatch, tmp_path):
    calls = []

    def broken(text, voice_name, out):
        calls.append(1)
        raise OSError("ffmpeg missing")

    monkeypatch.setitem(voice.PROVIDERS, "silent", (broken, "wav"))
    with pytest.raises(OSError):
        voice.synthesize("hi", 1, tmp_path, "silent")
    assert calls == [1]
