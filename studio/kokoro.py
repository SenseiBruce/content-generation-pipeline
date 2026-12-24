"""Kokoro: a free storyteller voice that runs on your own computer.

No key, no account, no limit and nothing sent anywhere. Kokoro-82M is Apache 2.0,
so its voice may be used in videos that earn money. The model (about 350 MB) is
downloaded on first use; see ``studio/local_models.py``.

Kokoro guesses how to say foreign names, often badly. ``pronounce.json`` beside
this file fixes some; ``STUDIO_PRONOUNCE`` names your own file in the same shape,
laid over it: ``{"Goycochea": "Goy-co-chay-ah", "Di María": "/di məɹˈiːə/"}``.
A value between slashes is phonetic (IPA); anything else is read as it is spelled.
Captions always keep the script's spelling.
"""

from __future__ import annotations

import json
import os
import re
import threading
import wave
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict

from studio import local_models

INSTALL_HELP = "the kokoro voice needs one install: pip install -r requirements-kokoro.txt"
PRONOUNCE_FILE = Path(__file__).resolve().parent / "pronounce.json"

# The first letter of a voice's name is its language. Japanese and Chinese voices
# exist too, but need another package to read their scripts.
LANGUAGES = {
    "a": "en-us",
    "b": "en-gb",
    "e": "es",
    "f": "fr-fr",
    "h": "hi",
    "i": "it",
    "p": "pt-br",
}
_speaking = threading.Lock()  # the phonemizer underneath is not safe to share between threads


class KokoroError(ValueError):
    """A setting Kokoro can't work with. Trying again won't help."""


def language(voice: str) -> str:
    lang = LANGUAGES.get(voice[:1])
    if not lang or voice[2:3] != "_":
        raise KokoroError(
            f"'{voice}' is not a Kokoro voice this studio can use; try bm_george (British man), "
            "am_michael (American man), bf_emma (British woman) or hm_omega (Hindi man)"
        )
    return lang


def speed(rate: str) -> float:
    """``STUDIO_VOICE_RATE`` such as ``-8%`` as Kokoro's speed, 0.92."""
    match = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)\s*%?\s*", rate or "0")
    if not match:
        raise KokoroError(f"STUDIO_VOICE_RATE must look like -8% or +5%, got '{rate}'")
    return min(max(1 + float(match.group(1)) / 100, 0.5), 2.0)


def pronunciations() -> Dict[str, str]:
    names: Dict[str, str] = json.loads(PRONOUNCE_FILE.read_text(encoding="utf-8"))
    own = os.getenv("STUDIO_PRONOUNCE", "").strip()
    if own:
        try:
            extra = json.loads(Path(own).expanduser().read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise KokoroError(f"STUDIO_PRONOUNCE file {own} can't be read: {exc}") from exc
        if not isinstance(extra, dict) or not all(isinstance(v, str) for v in extra.values()):
            raise KokoroError(f'STUDIO_PRONOUNCE file {own} must look like {{"Name": "nayme"}}')
        names.update(extra)
    return {name: say for name, say in names.items() if name.strip() and say.strip("/ ")}


def phonemes(text: str, lang: str, tokenizer: Any, names: Dict[str, str]) -> str:
    """The text as Kokoro's phonemes, with ``names`` said the way they are written there."""
    if not names:
        return str(tokenizer.phonemize(text, lang))
    longest_first = sorted(names, key=len, reverse=True)
    pattern = r"(?<!\w)(" + "|".join(re.escape(n) for n in longest_first) + r")(?!\w)"
    out = []
    for i, part in enumerate(re.split(pattern, text)):
        if i % 2:  # a name
            say = names[part].strip()
            ipa = len(say) > 2 and say[0] == say[-1] == "/"
            out.append(say[1:-1] if ipa else tokenizer.phonemize(say, lang))
        elif re.search(r"\w", part):
            out.append(tokenizer.phonemize(part, lang))
        else:
            out.append(part)
    joined = " ".join(piece.strip() for piece in out if piece.strip())
    return re.sub(r"\s+([.,!?;:])", r"\1", joined)


@lru_cache(maxsize=1)
def _load() -> Any:
    try:
        from kokoro_onnx import Kokoro  # type: ignore[import-not-found,unused-ignore]
    except ImportError as exc:
        raise ImportError(INSTALL_HELP) from exc
    model = local_models.fetch(local_models.KOKORO_MODEL)
    voices = local_models.fetch(local_models.KOKORO_VOICES)
    return Kokoro(str(model), str(voices))


def installed() -> bool:
    from importlib.util import find_spec

    return find_spec("kokoro_onnx") is not None


def ready(voice: str) -> None:
    """Raise :class:`KokoroError` for a setup that would only fail once the pictures are paid for."""
    if not installed():
        raise KokoroError(INSTALL_HELP)
    language(voice)
    speed(os.getenv("STUDIO_VOICE_RATE", ""))
    pronunciations()


def cache_key(text: str) -> str:
    """How the names in ``text`` are said: what besides text, voice and rate changes the sound."""
    used = {name: say for name, say in pronunciations().items() if name in text}
    return json.dumps(used, sort_keys=True, ensure_ascii=False)


def speak(text: str, voice: str, out: Path) -> None:
    lang = language(voice)
    pace = speed(os.getenv("STUDIO_VOICE_RATE", ""))
    names = pronunciations()
    with _speaking:
        engine = _load()
        if voice not in engine.get_voices():
            some = ", ".join(v for v in engine.get_voices() if v[0] in LANGUAGES)
            raise KokoroError(f"Kokoro has no voice '{voice}'; choose one of: {some}")
        said = phonemes(text, lang, engine.tokenizer, names)
        samples, rate = engine.create(said, voice=voice, speed=pace, is_phonemes=True)
    pcm = (samples.clip(-1, 1) * 32767).astype("<i2")
    with wave.open(str(out), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(rate)
        fh.writeframes(pcm.tobytes())
