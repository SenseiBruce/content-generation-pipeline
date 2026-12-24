"""The free Kokoro voice, with a stand-in for the engine (no model, no network)."""

import hashlib
import json
import wave

import pytest

import make_video
from studio import costs, doctor, kokoro, local_models, run, voice


class Samples(list):
    """The two numpy calls the studio makes, without needing numpy here."""

    def clip(self, low, high):
        return Samples(min(max(x, low), high) for x in self)

    def __mul__(self, by):
        return Samples(x * by for x in self)

    def astype(self, kind):
        assert kind == "<i2"
        return self

    def tobytes(self):
        return b"".join(int(x).to_bytes(2, "little", signed=True) for x in self)


class Engine:
    def __init__(self):
        self.tokenizer = self
        self.said = []

    def phonemize(self, text, lang):
        return f"<{text.strip()}|{lang}>"

    def get_voices(self):
        return ["bm_george", "hm_omega", "zf_xiaobei"]

    def create(self, text, voice, speed, is_phonemes):
        assert is_phonemes
        self.said.append((text, voice, speed))
        return Samples([0.0, 2.0, -0.5] * 4000), 24000


@pytest.fixture
def engine(monkeypatch):
    for name in ("STUDIO_VOICE_RATE", "STUDIO_PRONOUNCE", "STUDIO_VOICE"):
        monkeypatch.delenv(name, raising=False)
    fake = Engine()
    monkeypatch.setattr(kokoro, "_load", lambda: fake)
    monkeypatch.setattr(voice, "_whisper_words", lambda *a: None)
    monkeypatch.setattr(voice, "probe_duration", lambda p: 0.5)
    return fake


def test_a_scene_is_spoken_and_timed(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_VOICE_RATE", "-8%")
    audio = voice.synthesize("The light never sleeps.", 1, tmp_path, "kokoro")
    assert engine.said == [("<The light never sleeps.|en-gb>", "bm_george", 0.92)]
    assert [w.text for w in audio.words] == ["The", "light", "never", "sleeps."]
    with wave.open(audio.path) as fh:
        assert (fh.getframerate(), fh.getnframes()) == (24000, 12000)
        assert fh.readframes(2)[2:] == (32767).to_bytes(2, "little")  # too loud: held, not wrapped


def test_names_are_said_right_and_captions_keep_the_spelling(engine, tmp_path, monkeypatch):
    mine = tmp_path / "names.json"
    mine.write_text(json.dumps({"Goycochea": "Goy-co-chay-ah"}), encoding="utf-8")
    monkeypatch.setenv("STUDIO_PRONOUNCE", str(mine))
    audio = voice.synthesize("Goycochea saw Di María, twice.", 1, tmp_path, "kokoro")
    assert engine.said[0][0] == "<Goy-co-chay-ah|en-gb> <saw|en-gb> di məɹˈiːə <, twice.|en-gb>"
    assert audio.words[0].text == "Goycochea"


def test_a_name_inside_another_word_is_left_alone():
    said = kokoro.phonemes("Romero and Rom.", "es", Engine(), {"Rom": "/x/"})
    assert said == "<Romero and|es> x."


def test_only_scenes_with_a_changed_name_are_voiced_again(engine, tmp_path, monkeypatch):
    for text in ("Kane shoots.", "He misses."):
        voice.synthesize(text, 1, tmp_path, "kokoro")
    mine = tmp_path / "names.json"
    mine.write_text('{"Kane": "Cane"}', encoding="utf-8")
    monkeypatch.setenv("STUDIO_PRONOUNCE", str(mine))
    for text in ("Kane shoots.", "He misses."):
        voice.synthesize(text, 1, tmp_path, "kokoro")
    assert len(engine.said) == 3


@pytest.mark.parametrize("bad", ["JBFqnCBsd6RMkjVDRZzb", "zf_xiaobei", "bm_nobody"])
def test_a_voice_it_does_not_have_fails_once_and_says_so(engine, tmp_path, monkeypatch, bad):
    monkeypatch.setattr(voice.time, "sleep", lambda s: pytest.fail("tried again"))
    with pytest.raises(kokoro.KokoroError, match="bm_george"):
        voice.synthesize("hi", 1, tmp_path, "kokoro", bad)


@pytest.mark.parametrize("text", ["not json", "[1]", '{"a": 1}'])
def test_a_broken_names_file_is_named(tmp_path, monkeypatch, text):
    mine = tmp_path / "names.json"
    mine.write_text(text, encoding="utf-8")
    monkeypatch.setenv("STUDIO_PRONOUNCE", str(mine))
    with pytest.raises(kokoro.KokoroError, match="names.json"):
        kokoro.pronunciations()


def test_it_is_free_and_on_the_command_line():
    item = costs.voice_item("kokoro", 1, 5000, 60, costs.load_rates())
    assert item.cost == 0
    assert make_video.parse_args(["s.txt", "--tts", "kokoro"]).tts == "kokoro"


def test_setup_check(monkeypatch, tmp_path):
    monkeypatch.delenv("STUDIO_VOICE", raising=False)
    monkeypatch.setenv("STUDIO_MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(kokoro, "installed", lambda: False)
    assert not doctor._kokoro().ok and "requirements-kokoro.txt" in doctor._kokoro().detail
    monkeypatch.setattr(kokoro, "installed", lambda: True)
    assert doctor._kokoro().ok and "downloads 353 MB" in doctor._kokoro().detail
    monkeypatch.setenv("STUDIO_VOICE", "JBFqnCBsd6RMkjVDRZzb")
    assert not doctor._kokoro().ok


class Reply:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        yield self.body[:3]
        yield self.body[3:]


def test_a_model_is_downloaded_once_and_checked(monkeypatch, tmp_path):
    monkeypatch.setenv("STUDIO_MODELS_DIR", str(tmp_path / "models"))
    body, asked = b"a model", []
    good = local_models.ModelFile("m", "https://x/m", len(body), hashlib.sha256(body).hexdigest())

    def get(url, **kwargs):
        asked.append(url)
        return Reply(body)

    monkeypatch.setattr(local_models.http_client, "get", get)
    assert local_models.fetch(good).read_bytes() == body
    local_models.fetch(good)
    assert asked == ["https://x/m"]

    other = local_models.ModelFile("n", "https://x/n", len(body), "0" * 64)
    with pytest.raises(local_models.ModelError, match="damaged"):
        local_models.fetch(other)
    assert [p.name for p in (tmp_path / "models").iterdir()] == ["m"]


def test_a_missing_install_stops_before_any_picture_is_paid_for(monkeypatch, tmp_path):
    monkeypatch.setattr(kokoro, "installed", lambda: False)
    monkeypatch.setattr(run.visuals, "generate_image", lambda *a, **k: pytest.fail("paid"))
    plan = run.plan_from_script("The light never sleeps.", use_llm=False)
    with pytest.raises(run.MediaError, match="requirements-kokoro.txt"):
        run.render(plan, tmp_path / "v", run.Options(tts="kokoro", images="placeholder"))
