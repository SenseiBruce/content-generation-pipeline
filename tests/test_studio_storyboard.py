"""``--storyboard``: pictures only, on one page, reused by the render. Needs no FFmpeg."""

import json
from pathlib import Path

import pytest

import make_video
from studio import visuals

SCRIPT = """Title: Gold <Rush>
Scene 1
Voiceover: Gold hit a "record" & rose.
SFX: coins

Scene 2
Voiceover: Here is why.
"""


@pytest.fixture
def board(tmp_path: Path, monkeypatch):
    state = {"calls": 0, "fail": False}

    def draw(prompt, aspect, out):
        if state["fail"]:
            raise RuntimeError("no credit")
        state["calls"] += 1
        out.write_bytes(bytes([state["calls"]]) * 4000)

    def forbidden(*args, **kwargs):
        raise AssertionError("a storyboard makes pictures only")

    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setitem(visuals.IMAGE_PROVIDERS, "gemini", draw)
    monkeypatch.setitem(
        visuals.IMAGE_PROVIDERS, "pollinations", lambda p, a, out: out.write_bytes(b"x" * 4000)
    )
    monkeypatch.setattr("studio.voice.synthesize", forbidden)
    monkeypatch.setattr("studio.visuals.animate_image", forbidden)
    script = tmp_path / "s.txt"
    script.write_text(SCRIPT, encoding="utf-8")

    def make(*extra):
        argv = [str(script), "--storyboard", "--images", "gemini", "--tts", "silent", "--no-llm"]
        return make_video.main([*argv, "--out", str(tmp_path), *extra])

    def redo(*extra):
        argv = ["--from-plan", str(tmp_path / "gold-rush" / "plan.json"), "--storyboard"]
        return make_video.main([*argv, "--images", "gemini", "--no-llm", *extra])

    return make, redo, state, tmp_path / "gold-rush"


def test_pictures_page_and_reuse(board, capsys):
    make, _, state, folder = board
    assert make() == 0
    page = (folder / "storyboard.html").read_text()
    assert "Gold &lt;Rush&gt;" in page and "<Rush>" not in page
    assert "Gold hit a &quot;record&quot; &amp; rose." in page and "SFX: coins" in page
    images = list((folder / "assets").glob("image_*.png"))
    assert len(images) == 2 and all(f"assets/{p.name}?" in page for p in images)
    assert "Cost: $0.08 this run" in capsys.readouterr().out
    assert make() == 0
    assert state["calls"] == 2 and "Cost: $0.00 this run" in capsys.readouterr().out


def test_redo_one_picture(board):
    make, redo, state, folder = board
    make()
    before = {p.name: p.read_bytes() for p in (folder / "assets").glob("*.png")}
    assert redo("--redo", "2") == 0
    after = {p.name: p.read_bytes() for p in (folder / "assets").glob("*.png")}
    assert state["calls"] == 3
    assert [n for n in before if before[n] != after[n]] == [
        json.loads((folder / "storyboard.json").read_text())["scenes"][1]["assets"]["image"]
    ]


def test_stand_ins_are_marked(board, capsys):
    make, _, state, folder = board
    state["fail"] = True
    assert make() == 0
    assert "Stand-in from pollinations" in (folder / "storyboard.html").read_text()
    assert "no credit" in capsys.readouterr().out


def test_cost_limit_counts_only_the_pictures(board):
    make, _, state, _ = board
    assert make("--max-cost", "0.05") == 3 and state["calls"] == 0
    assert make("--max-cost", "0.10") == 0
