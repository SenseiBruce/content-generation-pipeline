"""Posting kit: titles, captions and hashtags for a finished video."""

import json

import pytest

import make_video
from studio import posting
from studio.media import MediaError

SPOKEN = ["In 1983 India were 17 for 5.", "Then Kapil Dev walked in."]


@pytest.fixture
def folder(tmp_path, monkeypatch):
    for name in ("OPENROUTER_API_KEY", "STUDIO_POST_LANGUAGES", "STUDIO_DIRECTOR_MODEL"):
        monkeypatch.delenv(name, raising=False)

    def write(**timeline):
        plan = {
            "title": "Kapil's 175",
            "scenes": [{"id": i, "narration": n} for i, n in enumerate(SPOKEN, 1)],
        }
        (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        data = {
            "duration": 40.0,
            "providers": {"images": "gemini"},
            "scenes": [{"narration": n} for n in SPOKEN],
            **timeline,
        }
        (tmp_path / "timeline.json").write_text(json.dumps(data), encoding="utf-8")
        return tmp_path

    write()
    return write


def answer(monkeypatch, posts):
    """Make the LLM reply with ``posts``; returns what was sent to it."""
    sent = {}

    class Reply:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": json.dumps({"posts": posts})}}]}

    def post(url, **kwargs):
        sent.update(kwargs["json"])
        return Reply()

    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr("pipeline.http_client.post", post)
    return sent


EN = {
    "language": "en",
    "titles": ["17 for 5. Then Kapil.", "Second", "Third", "Fourth"],
    "caption": "India were 17 for 5.\nWhere were you?",
    "hashtags": ["#KapilDev", "#Kapil Dev", "1983", "World-Cup", "#India", "#Cricket", "#More"],
}
HI = {"language": "hi", "titles": ["कपिल की पारी"], "caption": "१९८३", "hashtags": ["#क्रिकेट"]}


def test_writes_each_language_from_the_narration(folder, monkeypatch):
    sent = answer(monkeypatch, [HI, EN])
    page = posting.make(folder()).read_text(encoding="utf-8")
    ask = json.loads(sent["messages"][1]["content"])
    assert ask["narration"] == SPOKEN
    assert [x["code"] for x in ask["languages"]] == ["en", "hi"]
    assert page.index("## English") < page.index("## Hindi")
    assert "1. 17 for 5. Then Kapil." in page
    assert "Fourth" not in page
    # Duplicates and bare numbers go, five are kept, and Hindi keeps its vowel signs.
    assert "#KapilDev #WorldCup #India #Cricket #More" in page
    assert "#क्रिकेट" in page
    assert "Not written" not in page


def test_a_number_the_script_lacks_is_flagged(folder, monkeypatch):
    answer(monkeypatch, [{**EN, "caption": "He made 175 not out, at 1,200 a minute in 1983."}])
    page = posting.make(folder(), "en").read_text(encoding="utf-8")
    check = next(line for line in page.splitlines() if "does not write in digits" in line)
    assert "1200" in check and "1983" not in check
    assert "175" not in check  # it is in the title


def test_hindi_digits_count_as_the_same_number(folder, monkeypatch):
    answer(monkeypatch, [HI])
    assert "in digits" not in posting.make(folder(), "hi").read_text(encoding="utf-8")


def test_a_language_the_model_left_out_is_named(folder, monkeypatch):
    answer(monkeypatch, [EN, {"language": "hi", "titles": []}, "junk"])
    page = posting.make(folder()).read_text(encoding="utf-8")
    assert "Not written: Hindi (the model left it out" in page


@pytest.mark.parametrize("posts", [[], [{"language": "fr", "titles": ["Non"]}]])
def test_a_useless_reply_falls_back_to_the_script(folder, monkeypatch, posts):
    answer(monkeypatch, posts)
    page = posting.make(folder()).read_text(encoding="utf-8")
    assert "## From the script" in page
    assert "Kapil's 175" in page and SPOKEN[1] in page


def test_without_a_key_or_with_no_llm_nothing_is_sent(folder, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("no call expected")

    monkeypatch.setattr("pipeline.http_client.post", refuse)
    assert "Not written: English, Hindi" in posting.make(folder()).read_text(encoding="utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    posting.make(folder(), use_llm=False)


@pytest.mark.parametrize(
    "timeline, said, unsaid",
    [
        ({"duration": 60.0}, "turn on the AI label", "It runs"),
        ({"duration": 63.0}, "do not add a famous song", "ordinary"),
        ({"duration": 181.0}, "ordinary video", "famous song"),
        ({"providers": {"images": "placeholder"}}, "Posting kit", "AI label"),
        ({"music": {"file": "drum.mp3", "mood": ""}}, "drum.mp3", "It runs"),
        ({"stand_ins": [{"scene": 2, "stage": "voice"}]}, "part of scene 2", "It runs"),
    ],
)
def test_what_to_check_first(folder, timeline, said, unsaid):
    page = posting.make(folder(**timeline)).read_text(encoding="utf-8")
    assert said in page
    assert unsaid not in page


def test_unknown_language_and_missing_video(folder, tmp_path):
    with pytest.raises(ValueError, match="unknown language xx"):
        posting.make(folder(), "en,xx")
    with pytest.raises(MediaError, match="no finished video"):
        posting.make(tmp_path / "nothing")


def test_command_line(folder, capsys):
    out = folder()
    assert make_video.main(["--posting-kit", str(out), "--no-llm", "--languages", "en"]) == 0
    assert (out / "posting.md").is_file()
    assert "Saved in" in capsys.readouterr().out
    assert make_video.main(["--posting-kit", str(out), "--languages", "xx"]) == 1
    assert "unknown language xx" in capsys.readouterr().err
