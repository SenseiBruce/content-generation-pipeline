"""Chord reels: glowing lines, one per note, that glide from chord to chord.

Each line is one voice of the harmony. Its height is its pitch, and where it crosses the
white playhead is what you hear at that moment: the picture and the sound are made from the
same curve, so a line that bends is a note that slides.

Chords are written as names, ``D Em Bm G``. ``D*2`` lasts twice as long and ``G/B`` puts B in
the bass. ``Em=E2,E4,G4,B4,E5`` sets the notes yourself, bass first. Otherwise the notes are
chosen so that every voice moves as little as possible, which is what makes the lines flow.

Everything is made on this computer and costs nothing.
"""

from __future__ import annotations

import base64
import itertools
import math
import re
import subprocess
import tempfile
import wave
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from studio import characters
from studio.media import MediaError, ffmpeg_bin, measure_loudness, run_ffmpeg

PAGE = Path(__file__).resolve().parent / "chord_stage" / "lines.html"
FPS = 30
SIZE = (1080, 1920)
RATE = 44100
LOUDNESS = -14.0
PEAK = -1.5
INSTALL = (
    "chord reels are made with numpy and drawn in a browser on this computer: "
    "pip install -r requirements-chords.txt, and have Google Chrome installed "
    "(or run: playwright install chromium)"
)

VOICES = 5  # the bass and four above it
BASS = (36, 52)  # C2 to E3
UPPER = (59, 77)  # B3 to F5
OPENING = 84  # C6: every line starts here and falls to the first chord
MAX_CHORDS = 64

LETTERS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
# Semitones above the root, each with its scale step so F# in a D chord isn't called Gb.
QUALITIES: Dict[str, List[Tuple[int, int]]] = {
    "": [(0, 1), (4, 3), (7, 5)],
    "m": [(0, 1), (3, 3), (7, 5)],
    "5": [(0, 1), (7, 5)],
    "6": [(0, 1), (4, 3), (7, 5), (9, 6)],
    "m6": [(0, 1), (3, 3), (7, 5), (9, 6)],
    "7": [(0, 1), (4, 3), (7, 5), (10, 7)],
    "m7": [(0, 1), (3, 3), (7, 5), (10, 7)],
    "maj7": [(0, 1), (4, 3), (7, 5), (11, 7)],
    "mmaj7": [(0, 1), (3, 3), (7, 5), (11, 7)],
    "9": [(0, 1), (4, 3), (10, 7), (14, 2)],
    "m9": [(0, 1), (3, 3), (10, 7), (14, 2)],
    "maj9": [(0, 1), (4, 3), (11, 7), (14, 2)],
    "add9": [(0, 1), (4, 3), (7, 5), (14, 2)],
    "madd9": [(0, 1), (3, 3), (7, 5), (14, 2)],
    "sus2": [(0, 1), (2, 2), (7, 5)],
    "sus4": [(0, 1), (5, 4), (7, 5)],
    "7sus4": [(0, 1), (5, 4), (7, 5), (10, 7)],
    "dim": [(0, 1), (3, 3), (6, 5)],
    "dim7": [(0, 1), (3, 3), (6, 5), (9, 7)],
    "m7b5": [(0, 1), (3, 3), (6, 5), (10, 7)],
    "aug": [(0, 1), (4, 3), (8, 5)],
}
OTHER_NAMES = {"M": "", "maj": "", "min": "m", "-": "m", "M7": "maj7", "min7": "m7", "sus": "sus4"}
OTHER_NAMES |= {"°": "dim", "+": "aug", "ø": "m7b5", "2": "add9", "M9": "maj9"}

# Background middle and edge, then the lines from the top voice down to the bass.
PALETTES: Dict[str, Dict[str, Any]] = {
    "midnight": {
        "back": ["#0d2a52", "#030814"],
        "lines": ["#ffd166", "#ff7a90", "#5ef2c2", "#4cc9ff", "#6f7dff"],
    },
    "violet": {
        "back": ["#3f0850", "#12001a"],
        "lines": ["#ff4d5e", "#d63bd6", "#ff8a1f", "#4fe3ff", "#7d4bff"],
    },
    "ember": {
        "back": ["#4a1410", "#120304"],
        "lines": ["#fff0a8", "#ffc145", "#ff8a3c", "#ff5470", "#c04bff"],
    },
    "forest": {
        "back": ["#0b3b34", "#020f0e"],
        "lines": ["#f4ff8a", "#9dff7a", "#3df5b0", "#35d4ff", "#5a8bff"],
    },
}


class ChordError(ValueError):
    """The chords can't be read as written."""


@dataclass(frozen=True)
class Note:
    midi: int
    name: str  # "F#4"


@dataclass(frozen=True)
class Chord:
    name: str
    notes: Tuple[Note, ...]  # bass first, then upwards
    length: float  # in chords: 1 is the usual length


@dataclass(frozen=True)
class Move:
    """From ``start`` to ``land`` a voice slides from one pitch to the next."""

    start: float
    land: float
    before: int
    after: int


@dataclass(frozen=True)
class Reel:
    chords: List[Chord]
    lands: List[float]  # when each chord arrives, in seconds
    voices: List[List[Move]]  # bass first
    seconds: float


# ── Reading the chords ───────────────────────────────────────────────────


def _pitch(name: str) -> int:
    """Semitones above C of a note name without its octave; may be below 0 or above 11."""
    return LETTERS[name[0]] + name.count("#") - name.count("b")


def note(text: str) -> Note:
    match = re.fullmatch(r"([A-G](?:#|b)?)(-?\d)", text.strip())
    if not match:
        raise ChordError(f"'{text}' is not a note; write it like F#4 or Bb2")
    return Note(12 * (int(match[2]) + 1) + _pitch(match[1]), text.strip())


def _spell(root: str, semitones: int, step: int) -> str:
    """The note's name on the right letter: the third of D is F#, never Gb."""
    letters = "CDEFGAB"
    letter = letters[(letters.index(root[0]) + step - 1) % 7]
    off = (_pitch(root) + semitones - LETTERS[letter] + 6) % 12 - 6
    return letter + ("#" * off if off > 0 else "b" * -off)


def _named(name: str, midi: int) -> Note:
    return Note(midi, f"{name}{(midi - _pitch(name)) // 12 - 1}")


def _read(name: str) -> Tuple[Dict[int, str], str]:
    """The note names of a chord by semitone above C, and the name of its bass note."""
    match = re.fullmatch(r"([A-G](?:#|b)?)(.*?)(?:/([A-G](?:#|b)?))?", name)
    quality = OTHER_NAMES.get(match[2], match[2]) if match else None
    if match is None or quality not in QUALITIES:
        known = ", ".join(q for q in QUALITIES if q)
        raise ChordError(f"don't know the chord '{name}'; after the letter you can use: {known}")
    names = [_spell(match[1], *tone) for tone in QUALITIES[quality]]
    return {_pitch(n) % 12: n for n in names}, match[3] or match[1]


def _upper(tones: Dict[int, str], last: Optional[Sequence[int]]) -> List[int]:
    """Four notes that hold the whole chord and are the shortest way from the last four."""
    low, high = UPPER
    if len(tones) < 3:  # a power chord repeats its two notes over more octaves
        low, high = low - 7, high + 4
    choices = [m for m in range(low, high + 1) if m % 12 in tones]
    best: List[int] = []
    best_cost = math.inf
    for pick in itertools.combinations(choices, 4):
        if len({m % 12 for m in pick}) < len(tones):
            continue
        # Lines closer than three semitones are hard to tell apart.
        crowded = sum(max(0, 3 - (b - a)) for a, b in zip(pick, pick[1:]))
        wide = max(0, pick[3] - pick[0] - 12)
        near = last or (62, 66, 69, 74)
        cost = sum(abs(a - b) for a, b in zip(pick, near)) + 2 * crowded + wide
        if cost < best_cost:
            best, best_cost = list(pick), cost
    return best


def _basses(options: List[List[int]]) -> List[int]:
    """One bass for each chord, so that the whole line moves as little as it can."""
    # For every note the bass could be on now: the distance so far and the way there.
    # Of two equal ways the higher start wins, which leaves the line room to fall.
    ways: Dict[int, Tuple[int, List[int]]] = {m: (0, [m]) for m in options[0]}
    for choices in options[1:]:
        ways = {
            m: min(
                ((far + abs(m - at), path + [m]) for at, (far, path) in ways.items()),
                key=lambda way: (way[0], -way[1][0]),
            )
            for m in choices
        }
    return min(ways.values(), key=lambda way: (way[0], -way[1][0]))[1]


def _own_notes(word: str, text: str) -> List[Note]:
    notes = [note(n) for n in text.split(",")]
    if len(notes) != VOICES or sorted(n.midi for n in notes) != [n.midi for n in notes]:
        raise ChordError(f"'{word}' needs {VOICES} notes, lowest first")
    if notes[0].midi < 24 or notes[-1].midi > OPENING:
        raise ChordError(f"'{word}': notes can go from C1 to C6")
    return notes


def parse(text: str) -> List[Chord]:
    """``D Em*2 G/B`` as chords with their notes chosen."""
    words: List[Tuple[str, float, List[Note]]] = []
    options: List[List[int]] = []  # where the bass of each chord could be
    for word in re.split(r"[\s|]+", text.strip()):
        if not word:
            continue
        match = re.fullmatch(r"([^*=]+)(?:=([^*]+))?(?:\*(\d+(?:\.\d+)?))?", word)
        if not match:
            raise ChordError(f"can't read '{word}'; write D, D*2, G/B or Em=E2,E4,G4,B4,E5")
        length = float(match[3] or 1)
        if not 0.25 <= length <= 8:
            raise ChordError(f"'{word}': a chord can last from 0.25 to 8 times the usual length")
        own = _own_notes(word, match[2]) if match[2] else []
        if own:
            options.append([own[0].midi])
        else:
            bass = _pitch(_read(match[1])[1]) % 12
            options.append([m for m in range(BASS[0], BASS[1] + 1) if m % 12 == bass])
        words.append((match[1], length, own))
    if not words:
        raise ChordError("no chords given; write some, such as: D Em Bm G")
    if len(words) > MAX_CHORDS:
        raise ChordError(f"{len(words)} chords is too many for a reel; {MAX_CHORDS} at most")
    chords: List[Chord] = []
    for (name, length, notes), deep in zip(words, _basses(options)):
        if not notes:
            tones, bass_name = _read(name)
            last = [n.midi for n in chords[-1].notes[1:]] if chords else None
            upper = _upper(tones, last)
            notes = [_named(bass_name, deep)] + [_named(tones[m % 12], m) for m in upper]
        chords.append(Chord(name, tuple(notes), length))
    return chords


def arrange(chords: List[Chord], bpm: float = 65, beats: float = 4) -> Reel:
    """When every chord lands and how every voice gets there."""
    if not 30 <= bpm <= 240:
        raise ChordError(f"{bpm:g} beats a minute is outside 30 to 240")
    if not 1 <= beats <= 16:
        raise ChordError(f"{beats:g} beats a chord is outside 1 to 16")
    usual = beats * 60 / bpm
    clock = usual  # the opening fall takes one chord
    lands = []
    voices: List[List[Move]] = [[] for _ in range(VOICES)]
    room = usual
    for i, chord in enumerate(chords):
        lands.append(clock)
        slide = clock if i == 0 else min(0.9, room * 0.4)
        for v, moves in enumerate(voices):
            before = chords[i - 1].notes[v].midi if i else OPENING
            moves.append(Move(clock - slide, clock, before, chord.notes[v].midi))
        room = chord.length * usual
        clock += room
    return Reel(chords, lands, voices, clock)


# ── Sound ────────────────────────────────────────────────────────────────


def _numpy() -> Any:
    try:
        import numpy
    except ImportError as exc:
        raise MediaError(INSTALL) from exc
    return numpy


def _curve(np: Any, moves: List[Move], t: Any) -> Any:
    """The pitch of a voice at every moment. ``pitch`` in lines.html is the same curve."""
    out = np.full(t.shape, float(moves[0].before))
    for m in moves:
        u = np.clip((t - m.start) / (m.land - m.start), 0, 1)
        out += (m.after - m.before) * u * u * (3 - 2 * u)
    return out


def synth(reel: Reel, out: Path) -> Path:
    """A warm pad playing the lines, as a stereo WAV at posting loudness."""
    np = _numpy()
    n = int(reel.seconds * RATE)
    t = np.arange(n) / RATE
    rng = np.random.default_rng(7)
    # Brighter as the reel goes on, and again a little each time a chord lands.
    grow = t / reel.seconds
    swell = np.zeros(n)
    for land in reel.lands:
        since = t - land
        swell += np.where(since >= 0, np.exp(-np.maximum(since, 0) / 1.1), 0) * 0.5
    cutoff = 700 + 1500 * grow + 900 * np.minimum(swell, 1)

    mix = np.zeros((2, n))
    for v, moves in enumerate(reel.voices):
        hz = 440 * 2 ** ((_curve(np, moves, t) - 69) / 12)
        bass = v == 0
        side = 0.0 if bass else (v - 2.5) / 2.2  # low voices left, high voices right
        copies = (-0.02, 0.02) if bass else (-0.09, 0.0, 0.08)
        level = 0.22 if bass else 0.15
        for c, cents in enumerate(copies):
            wobble = 0.025 * np.sin(2 * np.pi * (0.21 + 0.07 * c + 0.05 * v) * t + v + 2 * c)
            f = hz * 2 ** ((cents + wobble) / 12)
            phase = 2 * np.pi * (np.cumsum(f) / RATE + rng.random())
            tone = np.zeros(n)
            for k in range(1, 15):
                tone += np.sin(k * phase) / k * np.exp(-k * f / cutoff)
            if bass:
                tone += 0.3 * np.sin(phase)
            pan = np.clip(side + (0 if bass else (c - 1) * 0.55), -1, 1)
            mix[0] += level * tone * math.cos((pan + 1) * math.pi / 4)
            mix[1] += level * tone * math.sin((pan + 1) * math.pi / 4)
        if not bass:  # a quiet bell on each landing note, an octave up
            for land, move in zip(reel.lands, moves):
                a = int((land + 0.012 * v) * RATE)
                s = t[: min(n - a, 3 * RATE)]
                ring = np.sin(2 * np.pi * 880 * 2 ** ((move.after - 69) / 12) * s)
                ring *= 0.035 * np.exp(-s / 0.7) * np.minimum(s / 0.01, 1)
                mix[0, a : a + len(s)] += ring * (1 - side) / 2
                mix[1, a : a + len(s)] += ring * (1 + side) / 2

    # A big soft room: noise that dies away, darker than white noise.
    r = np.arange(int(3.2 * RATE)) / RATE
    wet = np.zeros_like(mix)
    for ch in range(2):
        room = np.convolve(rng.standard_normal(len(r)), np.hanning(24), "same")
        room *= np.exp(-r / 0.75) * np.minimum(r / 0.02, 1)
        room /= np.sqrt((room**2).sum())
        size = 1 << (n + len(r)).bit_length()
        wet[ch] = np.fft.irfft(np.fft.rfft(mix[ch], size) * np.fft.rfft(room, size), size)[:n]
    mix += 0.45 * wet
    # In over the opening fall, and gone by the last frame so that the loop doesn't click.
    mix *= np.minimum(0.25 + 0.75 * t / reel.lands[0], 1) * np.minimum(t / 0.08, 1)
    mix *= np.clip((reel.seconds - t) / 0.6, 0, 1)
    mix *= 0.7 / np.abs(mix).max()

    raw = out.with_name("raw_" + out.name)
    try:
        with wave.open(str(raw), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes((mix.T * 32767).astype("<i2").tobytes())
        found = measure_loudness(raw, LOUDNESS, PEAK)
        gain = LOUDNESS - found["input_i"] if found else 0.0
        limit = 10 ** ((PEAK - 0.5) / 20)
        level_to = f"volume={gain:.2f}dB,alimiter=limit={limit:.3f}:level=false"
        run_ffmpeg(["-i", str(raw), "-af", level_to, "-ar", "48000", str(out)])
    finally:
        raw.unlink(missing_ok=True)
    return out


# ── Picture ──────────────────────────────────────────────────────────────


def _spec(reel: Reel, palette: str, handle: str, title: str) -> Dict[str, Any]:
    if palette not in PALETTES:
        raise ChordError(f"no colours called '{palette}'; choose {', '.join(PALETTES)}")
    return {
        "chords": [
            {"name": c.name, "land": land, "notes": [n.name for n in c.notes]}
            for c, land in zip(reel.chords, reel.lands)
        ],
        "voices": [[[m.start, m.land, m.before, m.after] for m in v] for v in reel.voices],
        "seconds": reel.seconds,
        "colours": PALETTES[palette],
        "handle": handle,
        "title": title,
        "size": SIZE,
    }


@contextmanager
def _open(spec: Dict[str, Any]) -> Iterator[Any]:
    try:
        from playwright.sync_api import Error
    except ImportError as exc:
        raise MediaError(INSTALL) from exc
    with characters._ONE, characters._browser() as browser:
        try:
            page = browser.new_page()
            page.set_content(PAGE.read_text(encoding="utf-8"))
            page.evaluate("spec => window.lines.load(spec)", spec)
            yield page
        except Error as exc:
            raise MediaError(f"drawing the lines failed: {str(exc).splitlines()[0]}") from exc


def _shoot(page: Any, seconds: float) -> bytes:
    return base64.b64decode(page.evaluate("t => window.lines.shoot(t)", seconds))


def still(reel: Reel, at: float, out: Path, **look: str) -> Path:
    """One frame, to check the look before making the whole reel."""
    with _open(_spec(reel, **look)) as page:
        out.write_bytes(_shoot(page, at))
    return out


def make(reel: Reel, out: Path, **look: str) -> Path:
    """The finished reel."""
    spec = _spec(reel, **look)
    part = out.with_name("part_" + out.name)
    with tempfile.TemporaryDirectory() as tmp:
        with _open(spec) as page:
            sound = synth(reel, Path(tmp) / "sound.wav")
            cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "image2pipe"]
            cmd += ["-c:v", "mjpeg", "-framerate", str(FPS), "-i", "-", "-i", str(sound)]
            cmd += ["-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"]
            cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "17"]
            cmd += ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
            cmd += ["-c:a", "aac", "-b:a", "256k", "-shortest", "-movflags", "+faststart"]
            try:
                film = subprocess.Popen([*cmd, str(part)], stdin=subprocess.PIPE)
                assert film.stdin is not None
                try:
                    for i in range(math.floor(reel.seconds * FPS)):
                        film.stdin.write(_shoot(page, i / FPS))
                    film.stdin.close()
                except BrokenPipeError:
                    pass  # ffmpeg stopped; its exit code says so below
                except BaseException:
                    film.kill()
                    raise
                finally:
                    code = film.wait()
                if code:
                    raise MediaError("ffmpeg could not write the reel")
                part.replace(out)
            finally:
                part.unlink(missing_ok=True)
    return out
