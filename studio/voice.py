"""Voiceover: one audio file per scene, plus word timings for captions.

Providers (pick with ``--tts`` or ``STUDIO_TTS``):

* ``edge``       Microsoft Edge neural voices via ``edge-tts``. Free, no key,
                 returns exact word timings. Default.
* ``elevenlabs`` Most natural voices. Needs ``ELEVENLABS_API_KEY``; returns
                 character timings that are turned into word timings. Each scene
                 is sent with the lines around it, so the tone carries over.
* ``openai``     ``gpt-4o-mini-tts``. Needs ``OPENAI_API_KEY``.
* ``kokoro``     Kokoro-82M on this computer. Free, no key, works offline once its model
                 is downloaded. Needs ``requirements-kokoro.txt``. See ``studio/kokoro.py``.
* ``voicebox``   The Voicebox (Qwen3-TTS) server the news pipeline already uses,
                 including cloned voice profiles. Needs ``VOICEBOX_PROFILE_ID``.
* ``silent``     Silence of the right length. For offline tests and dry runs.

A failed or empty call is tried again (3 tries in all, waiting 2 s then 4 s;
``STUDIO_VOICE_RETRIES`` and ``STUDIO_VOICE_RETRY_DELAY`` change that). A missing
key, a missing package or a refused request (4xx other than 408/429) fails at once.

When a provider gives no word timings, they are measured with faster-whisper
if it is installed (the approach openLens uses with WhisperX), otherwise
estimated from word length.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import time
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from pipeline import http_client
from studio import kokoro
from studio.media import probe_duration, run_ffmpeg, short_hash
from studio.models import SceneAudio, WordTiming

DEFAULT_VOICES = {
    "edge": "en-US-AndrewMultilingualNeural",
    "elevenlabs": "JBFqnCBsd6RMkjVDRZzb",
    "openai": "onyx",
    "gemini": "Charon",
    "kokoro": "bm_george",
    "voicebox": "",
    "silent": "",
}
WORDS_PER_SECOND = 2.6
CONTEXT_CHARS = 500  # of the neighbouring scenes, sent to ElevenLabs
RETRY_ATTEMPTS = 3
RETRY_DELAY = 2.0  # seconds before the second try; doubles after each failure

log = logging.getLogger(__name__)


class VoiceSetupError(RuntimeError):
    """A problem another try can't fix, such as a missing API key."""


class EmptyAudio(RuntimeError):
    """The provider answered but wrote no audio."""


def _clean_for_speech(text: str) -> str:
    text = re.sub(r"[*_#`~]", "", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def spoken_text(text: str) -> str:
    """The narration as it is sent to the voice provider (what TTS is billed on)."""
    return _clean_for_speech(text)


def estimate_word_timings(text: str, duration: float, lead: float = 0.05) -> List[WordTiming]:
    """Spread words over ``duration`` in proportion to their length."""
    words = text.split()
    if not words:
        return []
    usable = max(duration - 2 * lead, 0.1)
    weights = [
        len(re.sub(r"\W", "", w)) + 2 + (3 if re.search(r"[.!?,;:]$", w) else 0) for w in words
    ]
    total = float(sum(weights))
    timings: List[WordTiming] = []
    cursor = lead
    for word, weight in zip(words, weights):
        span = usable * weight / total
        timings.append(WordTiming(text=word, start=round(cursor, 3), end=round(cursor + span, 3)))
        cursor += span
    return timings


def _chars_to_words(chars: List[str], starts: List[float], ends: List[float]) -> List[WordTiming]:
    words: List[WordTiming] = []
    buf, w_start, w_end = "", None, 0.0
    for ch, s, e in zip(chars, starts, ends):
        if ch.isspace():
            if buf.strip():
                words.append(WordTiming(text=buf.strip(), start=w_start or 0.0, end=w_end))
            buf, w_start = "", None
            continue
        if w_start is None:
            w_start = s
        buf += ch
        w_end = e
    if buf.strip():
        words.append(WordTiming(text=buf.strip(), start=w_start or 0.0, end=w_end))
    return words


# ── Providers. Each writes ``out`` and returns word timings or None. ──────────


def _edge(text: str, voice: str, out: Path) -> Optional[List[WordTiming]]:
    import edge_tts  # local import: optional dependency

    rate = os.getenv("STUDIO_VOICE_RATE", "+0%")
    proxy = os.getenv("STUDIO_EDGE_PROXY") or None

    async def run() -> List[WordTiming]:
        comm = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary", proxy=proxy)
        words: List[WordTiming] = []
        with open(out, "wb") as fh:
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    fh.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    start = chunk["offset"] / 10_000_000
                    words.append(
                        WordTiming(
                            text=chunk["text"],
                            start=round(start, 3),
                            end=round(start + chunk["duration"] / 10_000_000, 3),
                        )
                    )
        return words

    return asyncio.run(run())


def _elevenlabs(
    text: str, voice: str, out: Path, before: str = "", after: str = ""
) -> Optional[List[WordTiming]]:
    key = os.getenv("ELEVENLABS_API_KEY", "")
    if not key:
        raise VoiceSetupError("ELEVENLABS_API_KEY is not set")
    model = os.getenv("ELEVENLABS_MODEL") or "eleven_multilingual_v2"
    payload = {"text": text, "model_id": model, "output_format": "mp3_44100_128"}
    # The lines around this one, not spoken: they keep the tone going from scene to scene.
    context: Dict[str, str] = {}
    if not model.startswith("eleven_v3"):  # v3 doesn't take them
        if before:
            context["previous_text"] = before[-CONTEXT_CHARS:]
        if after:
            context["next_text"] = after[:CONTEXT_CHARS]

    def ask(body: Dict[str, str]) -> http_client.Response:
        return http_client.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice}/with-timestamps",
            headers={"xi-api-key": key, "Content-Type": "application/json"},
            json=body,
            timeout=180,
        )

    resp = ask({**payload, **context})
    if context and getattr(resp, "status_code", 200) in (400, 422):
        log.info("ElevenLabs refused the request (%s); asking without context", resp.status_code)
        resp = ask(payload)
    resp.raise_for_status()
    data = resp.json()
    out.write_bytes(base64.b64decode(data["audio_base64"]))
    align = data.get("alignment") or data.get("normalized_alignment") or {}
    if align.get("characters"):
        return _chars_to_words(
            align["characters"],
            align["character_start_times_seconds"],
            align["character_end_times_seconds"],
        )
    return None


def _openai(text: str, voice: str, out: Path) -> Optional[List[WordTiming]]:
    key = os.getenv("OPENAI_API_KEY", "")
    if not key:
        raise VoiceSetupError("OPENAI_API_KEY is not set")
    payload: Dict[str, str] = {
        "model": os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts"),
        "voice": voice,
        "input": text,
        "response_format": "mp3",
    }
    instructions = os.getenv("STUDIO_VOICE_INSTRUCTIONS")
    if instructions:
        payload["instructions"] = instructions
    resp = http_client.post(
        "https://api.openai.com/v1/audio/speech",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=payload,
        timeout=180,
    )
    resp.raise_for_status()
    out.write_bytes(resp.content)
    return None


def _wav_in(data: Any) -> Optional[bytes]:
    """The audio in a Gemini reply: the first long base64 ``data`` field."""
    if isinstance(data, dict):
        found = data.get("data")
        if isinstance(found, str) and len(found) > 2000:
            return base64.b64decode(found)
        data = list(data.values())
    if isinstance(data, list):
        for item in data:
            audio = _wav_in(item)
            if audio:
                return audio
    return None


def _gemini(text: str, voice: str, out: Path) -> Optional[List[WordTiming]]:
    key = os.getenv("GEMINI_API_KEY", "")
    if not key:
        raise VoiceSetupError("GEMINI_API_KEY is not set")
    part: Dict[str, Any] = {"type": "text", "text": text}
    style = os.getenv("STUDIO_VOICE_INSTRUCTIONS")
    if style:
        part["annotations"] = [{"type": "speech_metadata", "style": style}]
    resp = http_client.post(
        "https://generativelanguage.googleapis.com/v1beta/interactions",
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        json={
            "model": os.getenv("GEMINI_TTS_MODEL") or "gemini-3.8-flash-lite-tts",
            "input": [{"type": "user_input", "content": [part]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": voice}]},
        },
        timeout=300,
    )
    resp.raise_for_status()
    audio = _wav_in(resp.json())
    if not audio:
        raise EmptyAudio("gemini returned no audio")
    out.write_bytes(audio)
    return None


def _voicebox(text: str, voice: str, out: Path) -> Optional[List[WordTiming]]:
    import agents.voicer as voicer

    if voice:
        voicer.VOICEBOX_PROFILE_ID = voice
    if not voicer._synthesize_with_voicebox(text, out):
        raise RuntimeError("Voicebox generation failed (is the server running?)")
    return None


def _kokoro(text: str, voice: str, out: Path) -> Optional[List[WordTiming]]:
    kokoro.speak(text, voice, out)
    return None


def _silent(text: str, voice: str, out: Path) -> Optional[List[WordTiming]]:
    duration = max(len(text.split()) / WORDS_PER_SECOND, 1.0)
    run_ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", f"{duration:.2f}", str(out)])
    return None


PROVIDERS: Dict[str, Tuple[Callable[[str, str, Path], Optional[List[WordTiming]]], str]] = {
    "edge": (_edge, "mp3"),
    "elevenlabs": (_elevenlabs, "mp3"),
    "openai": (_openai, "mp3"),
    "gemini": (_gemini, "wav"),
    "kokoro": (_kokoro, "wav"),
    "voicebox": (_voicebox, "wav"),
    "silent": (_silent, "wav"),
}


def pick_provider(requested: str) -> str:
    if requested and requested != "auto":
        if requested not in PROVIDERS:
            raise ValueError(f"unknown TTS provider '{requested}'; choose {sorted(PROVIDERS)}")
        return requested
    if os.getenv("ELEVENLABS_API_KEY"):
        return "elevenlabs"
    return "edge"


def _whisper_words(path: Path, text: str) -> Optional[List[WordTiming]]:
    """Measure word timings with faster-whisper when it is installed."""
    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
    except ImportError:
        return None
    model = WhisperModel(os.getenv("STUDIO_WHISPER_MODEL", "base"), compute_type="int8")
    segments, _ = model.transcribe(str(path), word_timestamps=True, initial_prompt=text)
    heard = [w for seg in segments for w in (seg.words or [])]
    script_words = text.split()
    if len(heard) != len(script_words):
        # Whisper split or merged words differently; a partial list would drop captions.
        return None
    # Keep the script's spelling; take whisper's timing.
    return [
        WordTiming(text=sw, start=round(hw.start, 3), end=round(hw.end, 3))
        for sw, hw in zip(script_words, heard)
    ]


def _env_number(name: str, default: float, low: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(float(raw), low)
    except ValueError:
        log.warning("Ignoring %s=%r (not a number)", name, raw)
        return default


def _worth_retrying(exc: BaseException) -> bool:
    if isinstance(exc, (VoiceSetupError, ImportError, ValueError, KeyError, TypeError)):
        return False
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int) and 400 <= status < 500 and status not in (408, 429):
        return False  # bad key, bad voice id, text refused: the same request fails again
    return True


def _call_with_retries(
    provider: str,
    fn: Callable[[str, str, Path], Optional[List[WordTiming]]],
    text: str,
    voice: str,
    out: Path,
) -> Optional[List[WordTiming]]:
    """Run one provider call, trying again after a network hiccup or an empty file."""
    attempts = (
        1 if provider == "silent" else int(_env_number("STUDIO_VOICE_RETRIES", RETRY_ATTEMPTS, 1))
    )
    delay = _env_number("STUDIO_VOICE_RETRY_DELAY", RETRY_DELAY, 0)
    for attempt in range(1, attempts + 1):
        try:
            words = fn(text, voice, out)
            if not out.exists() or out.stat().st_size == 0:
                raise EmptyAudio(f"{provider} returned no audio")
            return words
        except Exception as exc:
            out.unlink(missing_ok=True)  # never leave a partial file to be cached
            if attempt >= attempts or not _worth_retrying(exc):
                raise
            wait = delay * 2 ** (attempt - 1)
            log.warning(
                "%s voice failed (%s); try %d of %d in %.0fs",
                provider,
                exc,
                attempt + 1,
                attempts,
                wait,
            )
            time.sleep(wait)
    raise AssertionError("unreachable")  # pragma: no cover


def synthesize(
    text: str,
    scene_id: int,
    out_dir: Path,
    provider: str,
    voice: str = "",
    before: str = "",
    after: str = "",
) -> SceneAudio:
    """Voice one scene, reusing the cached file when text and voice are unchanged.

    ``before`` and ``after`` are the neighbouring scenes' lines, for providers that
    can match their tone. They are left out of the cache key on purpose: editing
    one scene shouldn't mean paying for its neighbours again.
    """
    fn, ext = PROVIDERS[provider]
    voice = voice or DEFAULT_VOICES.get(provider, "")
    spoken = _clean_for_speech(text)
    settings = [
        os.getenv(name, "")
        for name in (
            "STUDIO_VOICE_RATE",
            "STUDIO_VOICE_INSTRUCTIONS",
            "OPENAI_TTS_MODEL",
            "ELEVENLABS_MODEL",
            *(["GEMINI_TTS_MODEL"] if provider == "gemini" else []),
            "VOICEBOX_API_URL",
        )
    ]
    if provider == "kokoro":
        settings.append(kokoro.cache_key(spoken))
    key = short_hash(provider, voice, spoken, *settings)
    out = out_dir / f"voice_{scene_id:02d}_{key}.{ext}"
    meta = out.with_suffix(".json")
    if out.exists() and meta.exists() and out.stat().st_size > 0:
        cached = SceneAudio.model_validate_json(meta.read_text(encoding="utf-8"))
        # The saved path is stale once the video's folder has been moved.
        return cached.model_copy(update={"path": str(out)})

    out_dir.mkdir(parents=True, exist_ok=True)
    if provider == "elevenlabs":
        fn = partial(_elevenlabs, before=_clean_for_speech(before), after=_clean_for_speech(after))
    words = _call_with_retries(provider, fn, spoken, voice, out)
    duration = probe_duration(out)
    if not words:
        words = _whisper_words(out, spoken) or estimate_word_timings(spoken, duration)
    audio = SceneAudio(path=str(out), duration=duration, words=words)
    meta.write_text(json.dumps(audio.model_dump(), indent=2), encoding="utf-8")
    return audio
