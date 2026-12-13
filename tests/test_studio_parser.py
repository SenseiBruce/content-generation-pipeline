import json

import pytest

from studio.parser import chunk_narration, parse_script, split_sentences

LABELED = """**Title: Why Gold Keeps Rising**

**[Scene 1 – Hook]**
**Visual:** A vault door swinging open, gold glowing inside.
**Voiceover:** "Gold just hit a record high. And it's not slowing down."
**SFX:** heavy vault door creak

**[Scene 2]**
Visual: Central bank buildings around the world, stacks of gold bars.
Voiceover: Central banks bought more gold last year than ever. (pause) They're hedging.
Text on screen: "1,000+ tonnes"

---
**Scene 3 – CTA**
VO: Follow for more money stories that actually matter.
"""


def test_labeled_chatgpt_script():
    plan = parse_script(LABELED)
    assert plan.title == "Why Gold Keeps Rising"
    assert [s.id for s in plan.scenes] == [1, 2, 3]
    one, two, three = plan.scenes
    assert one.narration == "Gold just hit a record high. And it's not slowing down."
    assert one.visual_prompt.startswith("A vault door")
    assert one.sfx == ["heavy vault door creak"]
    # Delivery notes like (pause) are never read aloud.
    assert "(pause)" not in two.narration
    assert two.narration.endswith("They're hedging.")
    assert two.on_screen_text == "1,000+ tonnes"
    assert three.narration.startswith("Follow for more")


def test_plain_prose_is_split_into_scenes_and_directions_removed():
    text = (
        "Have you ever wondered why you can't stop scrolling? "
        "[Cut to a phone screen glowing in a dark room] Your brain is wired for novelty.\n\n"
        "Scientists call it a variable reward schedule. It's the same trick slot machines use."
    )
    plan = parse_script(text, title="Scroll Trap")
    assert plan.title == "Scroll Trap"
    assert len(plan.scenes) == 2
    assert "[" not in plan.scenes[0].narration
    assert plan.scenes[0].visual_prompt == "Cut to a phone screen glowing in a dark room"


def test_markdown_table():
    text = """Title: Dabbawalas
| Time | Visual | Voiceover |
|---|---|---|
| 0-5s | Sunrise over Mumbai | Mumbai wakes up before the sun. |
| 5-10s | Dabbawalas on bicycles | **Two hundred thousand lunches**, delivered on time. |
"""
    plan = parse_script(text)
    assert plan.title == "Dabbawalas"
    assert [s.visual_prompt for s in plan.scenes] == [
        "Sunrise over Mumbai",
        "Dabbawalas on bicycles",
    ]
    assert plan.scenes[1].narration == "Two hundred thousand lunches, delivered on time."


def test_json_formats_from_other_repos():
    video_studio = {
        "title": "Mind Hack",
        "scenes": [
            {"time": "0-10s", "text": "Your brain is Play-Doh.", "imagePrompt": "glowing brain"}
        ],
    }
    plan = parse_script(json.dumps(video_studio))
    assert plan.scenes[0].narration == "Your brain is Play-Doh."
    assert plan.scenes[0].visual_prompt == "glowing brain"

    news = {
        "project_name": "RBI",
        "scenes": [{"id": 1, "voice_over": "Rates went up.", "image_prompt": "vault"}],
    }
    assert parse_script(json.dumps(news)).title == "RBI"


def test_long_narration_is_chunked_on_sentence_boundaries():
    sentence = "This sentence has exactly eight words in it."
    chunks = chunk_narration(" ".join([sentence] * 10))
    assert len(chunks) > 1
    assert all(c.endswith(".") for c in chunks)
    assert " ".join(chunks).count(sentence) == 10


def test_empty_script_is_rejected():
    with pytest.raises(ValueError):
        parse_script("   ")
    with pytest.raises(ValueError):
        parse_script("Visual: only a picture here")


def test_json_narration_has_directions_removed():
    data = {"scenes": [{"narration": "Hello. (pause) [cut to the door] Come in. (SFX: knock)"}]}
    scene = parse_script(json.dumps(data)).scenes[0]
    assert scene.narration == "Hello. Come in."
    assert scene.visual_prompt == "cut to the door"
    assert scene.sfx == ["knock"]


def test_closing_quotes_stay_with_their_sentence():
    text = "Stay there. Say, 'I respect you.' Do this daily. They yell, “Go!” Then rest."
    assert split_sentences(text) == [
        "Stay there.",
        "Say, 'I respect you.'",
        "Do this daily.",
        "They yell, “Go!”",
        "Then rest.",
    ]
