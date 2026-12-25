"""Painted stories: big type, the finish, the story captions and the Gemini voice."""

import base64
import shutil

import pytest
from PIL import Image

from studio import captions, foley, parser, sfx, story, voice
from studio.media import probe_duration, run_ffmpeg

SIZE = (270, 480)
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def test_big_lines_reach_their_scene_and_are_not_spoken():
    plan = parser.parse_script(
        "Scene 1\nBig: 1971\nVoiceover: Mexico.\n\nScene 2\nVoiceover: England."
    )
    assert [s.big_text for s in plan.scenes] == ["1971", ""]
    assert plan.scenes[0].narration == "Mexico."


def test_big_type_sits_in_the_upper_part(tmp_path):
    with Image.open(story.big_type("4-1", SIZE, tmp_path)) as page:
        box = page.getchannel("A").point(lambda v: 255 if v > 200 else 0).getbbox()
    assert box and box[3] < SIZE[1] / 2


def test_an_unknown_finish_is_refused():
    story.check_finish("painted")
    with pytest.raises(story.FinishError):
        story.check_finish("sepia")


@needs_ffmpeg
def test_a_clip_keeps_its_length_when_dressed(tmp_path):
    clip = tmp_path / "clip.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=gray:s=270x480:r=30:d=1", str(clip)])
    assert story.dress(clip, "", "", SIZE, tmp_path) == clip
    done = story.dress(clip, "1971", "painted", SIZE, tmp_path)
    assert done != clip and probe_duration(done) == pytest.approx(1.0, abs=0.05)


def test_the_story_captions_keep_normal_letters():
    assert captions.pick_look("story").uppercase is False


def test_gemini_voice_sends_the_key_in_a_header_and_saves_the_audio(monkeypatch, tmp_path):
    sent = {}
    audio = b"RIFF" + b"0" * 4000

    class Reply:
        def raise_for_status(self):
            return None

        def json(self):
            return {"steps": [{"content": [{"data": base64.b64encode(audio).decode()}]}]}

    def post(url, **kwargs):
        sent.update(kwargs, url=url)
        return Reply()

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(voice.http_client, "post", post)
    out = tmp_path / "a.wav"
    voice.PROVIDERS["gemini"][0]("Hello.", "Charon", out)
    assert out.read_bytes() == audio
    assert sent["headers"]["x-goog-api-key"] == "test-key" and "test-key" not in sent["url"]


def test_the_score_stays_until_changed_and_off_takes_it_down():
    assert story.scores(["", "1-0", "", "2-0", "off", ""]) == ["", "1-0", "1-0", "2-0", "", ""]
    plan = parser.parse_script("Scene 1\nScore: 1-0\nVoiceover: Goal.")
    assert plan.scenes[0].score == "1-0"


@needs_ffmpeg
def test_a_hit_scene_with_a_score_keeps_its_length(tmp_path):
    clip = tmp_path / "clip.mp4"
    run_ffmpeg(["-f", "lavfi", "-i", "color=c=gray:s=270x480:r=30:d=1", str(clip)])
    done = story.dress(clip, "4", "painted", SIZE, tmp_path, hit=True, score="ARG 4-1 ENG")
    assert probe_duration(done) == pytest.approx(1.0, abs=0.05)


def test_made_sounds_are_found_by_the_scripts_cues(tmp_path):
    files = sfx.library(foley.write(tmp_path / "made"))
    for cue, name in (("heartbeat", "heartbeat"), ("kick", "boot kick"), ("net", "goal net")):
        assert sfx.match(cue, files).stem == name
