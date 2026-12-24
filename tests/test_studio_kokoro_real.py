"""Speaks with the real Kokoro model. Runs in CI's ``voice`` job; skipped where it isn't installed."""

import shutil

import pytest

pytest.importorskip("kokoro_onnx")
if shutil.which("ffmpeg") is None:
    pytest.skip("ffmpeg not installed", allow_module_level=True)

from studio import kokoro, voice
from studio.media import measure_loudness


def test_it_speaks(tmp_path, monkeypatch):
    for name in ("STUDIO_VOICE_RATE", "STUDIO_PRONOUNCE"):
        monkeypatch.delenv(name, raising=False)
    line = "Seven years later, the letter came for Di María."
    audio = voice.synthesize(line, 1, tmp_path, "kokoro")
    assert 2.0 < audio.duration < 7.0
    assert len(audio.words) == len(line.split())
    heard = measure_loudness(tmp_path / audio.path)
    assert heard and heard["input_i"] > -35  # a voice, not silence


def test_every_voice_the_docs_name_exists():
    have = kokoro._load().get_voices()
    named = "bm_george bm_fable bm_lewis bm_daniel bf_emma bf_isabella am_michael am_fenrir am_puck"
    named += " af_heart af_bella hm_omega hm_psi hf_alpha hf_beta"
    assert set(named.split()) <= set(have)
