"""Chord reels: reading the chords, the way each line takes, the sound and the film.

The sound needs numpy, and the film Playwright and a browser too; without them those tests
are skipped. ``STUDIO_BROWSER`` names a browser to use.
"""

import array
import wave

import pytest
from PIL import Image

import chord_reel
from studio import chords
from studio.chords import ChordError, arrange, parse
from studio.media import measure_loudness, probe_duration, run_ffmpeg

LOOK = {"palette": "midnight", "handle": "@me", "title": "A song"}


def _names(text):
    return [" ".join(n.name for n in c.notes) for c in parse(text)]


def test_every_voice_goes_the_shortest_way():
    assert _names("D Em Bm G D") == [
        "D3 D4 F#4 A4 D5",
        "E3 E4 G4 B4 E5",
        "B2 D4 F#4 B4 D5",
        "G2 D4 G4 B4 D5",
        "D2 D4 F#4 A4 D5",
    ]


def test_the_bass_looks_ahead_instead_of_leaping():
    line = [c.notes[0].midi for c in parse("Am Fmaj7 C G/B Am")]
    assert max(abs(a - b) for a, b in zip(line, line[1:])) <= 7


@pytest.mark.parametrize("root", ["C", "C#", "Db", "F#", "Bb", "B"])
@pytest.mark.parametrize("quality", list(chords.QUALITIES))
def test_every_chord_has_all_its_notes_in_order(root, quality):
    (chord,) = parse(root + quality)
    pitches = [n.midi for n in chord.notes]
    assert pitches == sorted(set(pitches))
    want = {(chords._pitch(root) + semitones) % 12 for semitones, _ in chords.QUALITIES[quality]}
    assert {p % 12 for p in pitches} == want
    for n in chord.notes:
        name = n.name.rstrip("0123456789")
        octave = int(n.name[len(name) :])
        assert 12 * (octave + 1) + chords._pitch(name) == n.midi


def test_notes_are_spelled_the_way_the_chord_is():
    assert "F#4" in _names("D")[0]
    assert "Eb" in _names("Cm")[0]
    assert _names("G/B")[0].startswith("B")


def test_length_and_your_own_notes():
    held, own = parse("D*2 Em=E2,E4,G4,B4,E5*0.5")
    assert held.length == 2
    assert own.length == 0.5
    assert [n.midi for n in own.notes] == [40, 64, 67, 71, 76]


@pytest.mark.parametrize(
    "text, says",
    [
        ("", "no chords"),
        ("H", "don't know the chord 'H'"),
        ("Dfoo", "don't know the chord 'Dfoo'"),
        ("D*99", "0.25 to 8"),
        ("D=D2,A4", "needs 5 notes"),
        ("D=D5,A4,F#4,D4,D2", "lowest first"),
        ("D=D2,A4,X4,D5,F5", "'X4' is not a note"),
        ("D " * 65, "too many"),
    ],
)
def test_what_cannot_be_read_says_why(text, says):
    with pytest.raises(ChordError, match=says):
        parse(text)


def test_timing():
    reel = arrange(parse("D Em*2 G"), bpm=60, beats=4)
    assert reel.lands == [4, 8, 16]
    assert reel.seconds == 20
    for moves in reel.voices:
        assert moves[0].before == chords.OPENING and moves[0].start == 0
        for earlier, later in zip(moves, moves[1:]):
            assert earlier.land < later.start < later.land
            assert earlier.after == later.before
    with pytest.raises(ChordError, match="beats a minute"):
        arrange(parse("D"), bpm=0)


def test_a_mistake_on_the_command_line_is_one_line(capsys):
    assert chord_reel.main(["D Hm"]) == 1
    assert "error: don't know the chord 'Hm'" in capsys.readouterr().err


def test_the_sound_plays_the_notes_that_are_drawn(tmp_path):
    np = pytest.importorskip("numpy")
    reel = arrange(parse("D Bm"), bpm=120)
    out = chords.synth(reel, tmp_path / "sound.wav")
    assert probe_duration(out) == pytest.approx(reel.seconds, abs=0.05)
    level = measure_loudness(out)
    assert level["input_i"] == pytest.approx(chords.LOUDNESS, abs=1)
    assert level["input_tp"] <= chords.PEAK
    with wave.open(str(out)) as w:
        rate = w.getframerate()
        sound = np.array(array.array("h", w.readframes(w.getnframes())))[::2]
    for chord, land in zip(reel.chords, reel.lands):
        part = sound[int((land + 0.2) * rate) : int((land + 1.1) * rate)]
        loud = np.abs(np.fft.rfft(part * np.hanning(len(part))))
        hz = np.fft.rfftfreq(len(part), 1 / rate)
        for n in chord.notes:
            near = np.abs(hz / (440 * 2 ** ((n.midi - 69) / 12)) - 1) < 0.02
            assert loud[near].max() > 10 * np.median(loud[hz < 2000]), n.name


def test_the_film_has_the_right_shape_and_the_lines_end(tmp_path):
    pytest.importorskip("numpy")
    pytest.importorskip("playwright")
    reel = arrange(parse("D Bm"), bpm=200, beats=2)
    out = chords.make(reel, tmp_path / "reel.mp4", **LOOK)
    assert probe_duration(out) == pytest.approx(reel.seconds, abs=0.1)
    assert [p.name for p in tmp_path.iterdir()] == ["reel.mp4"]
    frame = tmp_path / "last.png"
    run_ffmpeg(["-ss", str(reel.seconds - 0.1), "-i", str(out), "-frames:v", "1", str(frame)])
    image = Image.open(frame).convert("RGB")
    assert image.size == chords.SIZE
    # The top line: bright where it has been played, gone after the end.
    band = image.crop((0, 700, 1080, 1100))
    assert max(max(p) for p in band.crop((0, 0, 300, 400)).getdata()) > 200
    assert max(max(p) for p in band.crop((800, 0, 1080, 400)).getdata()) < 130


def test_unknown_colours(tmp_path):
    with pytest.raises(ChordError, match="no colours called 'pink'"):
        chords.still(arrange(parse("D")), 1, tmp_path / "a.jpg", **{**LOOK, "palette": "pink"})
