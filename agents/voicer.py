"""
agents/voicer.py

Generates male Indian accent TTS voiceover audio using Coqui TTS (local, free).
One WAV file per scene, saved to data/media/<story_hash>/voice_<scene_id>.wav

Voice Engine: Jamie Pine's "Voicebox" (Qwen3-TTS)
Requires the standalone Voicebox server running at http://localhost:8000
Set VOICEBOX_PROFILE_ID in your .env file to target your custom voice profile.
"""

import json
import os
import re
import time
from pathlib import Path
from typing import Dict, Optional

from dotenv import load_dotenv

from pipeline import http_client
from pipeline.http_client import RequestException
from pipeline.logger import get_logger

log = get_logger("voicer")

# Load environment variables
load_dotenv(Path(__file__).parent.parent / ".env")

VOICEBOX_API_URL = os.getenv("VOICEBOX_API_URL", "http://localhost:8000")
VOICEBOX_PROFILE_ID = os.getenv("VOICEBOX_PROFILE_ID", "")

MEDIA_DIR = Path(__file__).parent.parent / "data" / "media"

# A Voicebox call that fails for a passing reason (server busy, model still
# loading, a dropped connection) is tried again before the scene, and with it
# the whole video, is given up. VOICEBOX_RETRIES and VOICEBOX_RETRY_DELAY change this.
RETRY_ATTEMPTS = 3
RETRY_DELAY = 5.0  # seconds before the second try; doubles after each failure


class _TryAgain(Exception):
    """A Voicebox failure that may pass: the next try can succeed."""


def _voicebox_once(text: str, output_path: Path) -> None:
    """
    One Voicebox request: generate, then download the audio to ``output_path``.

    Raises ``_TryAgain`` for a failure worth another try and ``RuntimeError``
    for one that would fail the same way again.
    """
    url = f"{VOICEBOX_API_URL}/generate"
    payload = {
        "profile_id": VOICEBOX_PROFILE_ID,
        "text": text,
        "language": "en",
    }
    try:
        response = http_client.post(url, json=payload, timeout=120)
        if response.status_code == 202:
            raise _TryAgain("Voicebox is still loading its model")
        status = response.status_code
        if status >= 500 or status in (408, 429):
            raise _TryAgain(f"Voicebox answered {status}")
        response.raise_for_status()

        gen_data = response.json()
        generation_id = gen_data.get("id") if isinstance(gen_data, dict) else None
        if not generation_id:
            raise RuntimeError(f"Voicebox API did not return a generation ID: {gen_data}")

        download_url = f"{VOICEBOX_API_URL}/audio/{generation_id}"
        audio_response = http_client.get(download_url, timeout=60)
        if audio_response.status_code >= 500 or audio_response.status_code in (408, 429):
            raise _TryAgain(f"Voicebox audio download answered {audio_response.status_code}")
        audio_response.raise_for_status()

        with open(output_path, "wb") as f:
            for chunk in audio_response.iter_content(chunk_size=8192):
                f.write(chunk)
    except RequestException as e:
        refused = getattr(getattr(e, "response", None), "status_code", None)
        if isinstance(refused, int) and 400 <= refused < 500:
            raise RuntimeError(f"Voicebox refused the request: {e}") from e
        raise _TryAgain(f"could not reach Voicebox at {VOICEBOX_API_URL}: {e}") from e
    except (json.JSONDecodeError, ValueError, KeyError) as e:
        raise RuntimeError(f"Voicebox API error: {e}") from e

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise _TryAgain("Voicebox returned no audio")


def _env_number(name: str, default: float, low: float) -> float:
    raw = os.getenv(name, "")
    if not raw.strip():
        return default
    try:
        return max(float(raw), low)
    except ValueError:
        log.warning("Ignoring %s=%r (not a number)", name, raw)
        return default


def _synthesize_with_voicebox(text: str, output_path: Path) -> bool:
    """
    Send generation request to the standalone Voicebox API.
    Voicebox handles all MLX/GPU model loading internally.

    A busy or loading server and dropped connections are tried again (3 tries,
    waiting 5 s then 10 s by default). The audio is written to a temporary file
    and moved into place only when complete, so a cut-off download is never
    reused from the cache on the next run.

    Returns True on success.
    """
    if not VOICEBOX_PROFILE_ID:
        log.error("VOICEBOX_PROFILE_ID is not set in .env")
        log.error("Please create a profile in the Voicebox Web UI and add its ID to .env")
        return False

    attempts = int(_env_number("VOICEBOX_RETRIES", RETRY_ATTEMPTS, 1))
    delay = _env_number("VOICEBOX_RETRY_DELAY", RETRY_DELAY, 0)
    partial = output_path.with_name(output_path.name + ".part")

    for attempt in range(1, attempts + 1):
        try:
            _voicebox_once(text, partial)
        except _TryAgain as e:
            partial.unlink(missing_ok=True)
            if attempt >= attempts:
                log.error("Voicebox failed %d time(s); giving up: %s", attempts, e)
                return False
            wait = delay * 2 ** (attempt - 1)
            log.warning("Voicebox: %s; try %d of %d in %.0fs", e, attempt + 1, attempts, wait)
            time.sleep(wait)
            continue
        except (RuntimeError, OSError) as e:
            partial.unlink(missing_ok=True)
            log.error("%s", e)
            return False
        partial.replace(output_path)
        log.debug("Voicebox generated: %s", output_path)
        return True
    return False  # pragma: no cover - the loop always returns


_RUPEE_UNIT = r"(?:lakh|crore|thousand|million|billion|trillion|k|cr|L)\b"
# The unit may be compound, as in "₹1.5 lakh crore", so "rupees" goes after all of it.
_RUPEE_AMOUNT = re.compile(
    r"(?:₹|\bRs\.?|\bINR)\s*(\d[\d,]*(?:\.\d+)?)"
    r"((?:\s*" + _RUPEE_UNIT + r")(?:\s+" + _RUPEE_UNIT + r")*)?",
    re.IGNORECASE,
)

# Typography that LLM scripts are full of, written the way a voice should read it.
_SPOKEN_PUNCTUATION = {
    "\u2018": "'",  # ‘
    "\u2019": "'",  # ’
    "\u201c": '"',  # “
    "\u201d": '"',  # ”
    "\u2014": ", ",  # — a pause, not a join: "rates—and" must not become "ratesand"
    "\u2013": ", ",  # –
    "\u2026": "...",  # …
    "\u00a0": " ",  # no-break space
    "\u20b9": " rupee ",  # a ₹ that is not in front of a number: "the ₹ fell"
}

# "5–7%" and "FY2024–25" are ranges, read "5 to 7%", not "5, 7%".
_NUMBER_RANGE = re.compile(r"(?<=\d)\s*[\u2013\u2014]\s*(?=\d)")

_SHORT_UNITS = {"k": "thousand", "cr": "crore", "l": "lakh"}


def _say_rupees(match: "re.Match[str]") -> str:
    amount = match.group(1)
    units = (match.group(2) or "").split()
    if units:
        unit = " ".join(_SHORT_UNITS.get(u.lower(), u.lower()) for u in units)
        return f"{amount} {unit} rupees"
    return f"{amount} rupees"


def _sanitize_text(text: str) -> str:
    """
    Remove characters that TTS engines choke on (emojis, special punctuation).
    Keep commas and periods for natural pacing.

    Before anything is stripped, rupee amounts are written out ("₹5,000 crore"
    and "Rs 500" are read as "5,000 crore rupees" and "500 rupees") and curly
    quotes, dashes and ellipses become their plain forms, so the voice neither
    drops the currency nor runs two words together.
    """
    clean = _RUPEE_AMOUNT.sub(_say_rupees, text)
    clean = _NUMBER_RANGE.sub(" to ", clean)
    for char, spoken in _SPOKEN_PUNCTUATION.items():
        clean = clean.replace(char, spoken)
    # Remove emoji and non-ASCII
    clean = re.sub(r"[^\x00-\x7F]+", "", clean)
    # Collapse multiple spaces and tidy the gaps the replacements leave
    clean = re.sub(r"\s{2,}", " ", clean)
    clean = re.sub(r"\s+([,.!?;:])", r"\1", clean)
    clean = re.sub(r",(\s*,)+", ",", clean)
    clean = re.sub(r"^[\s,]+", "", clean)
    return clean.strip()


def synthesize_scene(scene: dict, story_hash: str) -> Optional[Path]:
    """
    Synthesize audio for one scene's voice_over text.
    Returns the WAV file Path on success, None on failure.
    """
    scene_id = scene.get("id", 0)
    text = scene.get("voice_over", "").strip()

    if not text:
        log.warning("Scene %d has empty voice_over — skipping.", scene_id)
        return None

    text = _sanitize_text(text)

    story_dir = MEDIA_DIR / story_hash
    story_dir.mkdir(parents=True, exist_ok=True)
    wav_path = story_dir / f"voice_{scene_id:02d}.wav"

    # Reuse existing audio if present
    if wav_path.exists() and wav_path.stat().st_size > 100:
        log.info("Reusing cached audio for scene %d: %s", scene_id, wav_path)
        return wav_path

    log.info("Synthesizing scene %d: '%s...'", scene_id, text[:50])

    # Use Voicebox directly as the primary engine
    if _synthesize_with_voicebox(text, wav_path):
        return wav_path

    log.error("Voicebox generation failed for scene %d.", scene_id)
    return None


def synthesize_all(script: dict) -> Dict[int, Path]:
    """
    Synthesize audio for every scene in the script.
    Returns mapping of scene_id → WAV path. Stops at the first scene that fails,
    since a video with a missing voice is skipped anyway.
    """
    story_hash = script.get("metadata", {}).get("story_hash", "unknown")
    scenes = script.get("scenes", [])
    project_name = script.get("project_name", "?")

    log.info("=== Voicer: synthesizing %d scenes for '%s' ===", len(scenes), project_name)

    audio_map: Dict[int, Path] = {}
    for scene in scenes:
        wav = synthesize_scene(scene, story_hash)
        if not wav:
            # The video needs every scene's voice; don't spend the run's time budget
            # retrying the rest when this one has already failed.
            log.error("Stopping the voice step for %s at scene %s.", project_name, scene.get("id"))
            break
        audio_map[scene.get("id", 0)] = wav

    log.info("Voicer: %d/%d scenes synthesized for %s", len(audio_map), len(scenes), project_name)
    return audio_map


if __name__ == "__main__":
    import json

    approved_dir = Path(__file__).parent.parent / "data" / "approved"
    scripts = list(approved_dir.glob("approved_*.json"))
    if not scripts:
        print("No approved scripts found.")
    else:
        script = json.loads(scripts[0].read_text())
        audio_map = synthesize_all(script)
        print("Audio files:", audio_map)
