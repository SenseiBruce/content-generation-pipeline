"""3D characters: what a plan may say, what is chosen from the words, and the film itself.

The tests that draw need Playwright and a browser, like test_studio_page_browser.py; without
Playwright they are skipped. ``STUDIO_BROWSER`` names a browser to use.
"""

import base64
import json
import re

import pytest
from PIL import Image
from pydantic import ValidationError

import make_video
from studio import characters, costs, run
from studio.characters import HERE, wardrobe
from studio.media import MediaError, probe_duration
from studio.models import Scene, VideoPlan

FOOTBALL = [
    "Argentina are two goals down in the final.",
    "Messi strikes the ball.",
    "The keeper dives and saves it.",
    "Egypt lost it in the last minute.",
]


def _plan(lines, **more):
    scenes = [Scene(id=i, narration=t) for i, t in enumerate(lines, 1)]
    return VideoPlan(title="A story", scenes=scenes, **more)


# ── The plan ─────────────────────────────────────────────────────────────


def test_moves_kits_and_place_come_from_the_words():
    plan = characters.apply(_plan(FOOTBALL), "all")
    people = [s.stage.cast[0] for s in plan.scenes]
    assert [p.move for p in people][1:] == ["kick", "save", "despair"]
    assert [p.kit for p in people] == ["argentina", "argentina", "keeper", "egypt"]
    assert {s.stage.set for s in plan.scenes} == {"pitch"}


def test_a_story_without_football_stays_off_the_pitch():
    plan = characters.apply(_plan(["The market crashed today.", "She took a shot at it."]), "all")
    assert plan.scenes[0].stage.cast[0].move == "despair"
    for scene in plan.scenes:
        assert scene.stage.set == "studio" and scene.stage.cast[0].kit == "casual"
        assert scene.stage.cast[0].move not in characters.ON_THE_PITCH


def test_only_the_chosen_scenes_and_your_edits_are_kept():
    plan = characters.apply(_plan(FOOTBALL), "2,4")
    assert [bool(s.stage) for s in plan.scenes] == [False, True, False, True]
    plan.scenes[1].stage.cast[0].move = "wave"
    again = characters.apply(plan, "all")
    assert again.scenes[1].stage.cast[0].move == "wave" and again.scenes[0].stage
    assert not any(s.stage for s in characters.apply(again, "off").scenes)


@pytest.mark.parametrize("choice", ["9", "two", ","])
def test_scenes_that_are_not_there(choice):
    with pytest.raises(characters.StageError):
        characters.apply(_plan(FOOTBALL), choice)


@pytest.mark.parametrize(
    "stage, words",
    [
        ({"cast": [{"move": "fly"}]}, "no move 'fly'; choose stand"),
        ({"cast": [{"kit": "mars"}]}, "no kit 'mars'"),
        ({"cast": [{"hair": "long"}]}, "no hair for a man 'long'"),
        ({"cast": [{"colour": "red"}]}, "Extra inputs"),
        ({"cast": []}, "at least 1"),
        ({"cast": [{}], "set": "moon"}, "no set 'moon'"),
    ],
)
def test_a_mistake_in_the_plan_says_what_is_allowed(stage, words):
    with pytest.raises(ValidationError, match=words):
        Scene(id=1, narration="x", stage=stage)


def test_old_plans_have_no_characters():
    assert Scene.model_validate({"id": 1, "narration": "x"}).stage is None


def test_characters_cost_nothing_and_need_no_provider():
    plan = characters.apply(_plan(FOOTBALL), "1,2,3")
    items = costs.estimate(plan, {"tts": "edge", "images": "kling", "animate": "kling"})
    paid = {i.scene for i in items if i.cost}
    assert paid == {4}
    assert all(i.price is not None for i in items)
    plan.scenes[0].stage.set = "picture"  # its picture is still drawn; its motion is not
    items = costs.estimate(plan, {"tts": "edge", "images": "kling", "animate": "kling"})
    assert [i.stage for i in items if i.cost and i.scene == 1] == ["images"]


def test_a_changed_script_keeps_characters_where_the_words_are_the_same(tmp_path):
    script = "\n\n".join(f"Scene {i}\nVoiceover: {t}" for i, t in enumerate(FOOTBALL, 1))
    plan, _ = run.plan_for_script(script, tmp_path, title="Same", use_llm=False)
    run.save_plan(characters.apply(plan, "2"), tmp_path / plan.slug)
    new, reused = run.plan_for_script(
        script.replace("two goals", "three goals"), tmp_path, title="Same", use_llm=False
    )
    assert not reused
    assert [bool(s.stage) for s in new.scenes] == [False, True, False, False]


def test_redo_says_that_a_stage_always_looks_the_same():
    plan = characters.apply(_plan(FOOTBALL), "1")
    with pytest.raises(characters.StageError, match="scene 1 has 3D characters"):
        characters.refuse_redo(plan, [1], "picture")
    characters.refuse_redo(plan, [2], "picture")
    plan.scenes[0].stage.set = "picture"
    characters.refuse_redo(plan, [1], "picture")


def test_the_command_line_writes_the_stage(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    script = tmp_path / "s.txt"
    script.write_text("Title: Final\n\n" + "\n\n".join(FOOTBALL))
    args = [str(script), "--out", str(tmp_path), "--plan-only", "--no-llm"]
    assert make_video.main([*args, "--characters", "all"]) == 0
    saved = json.loads((tmp_path / "final" / "plan.json").read_text())
    assert all(s["stage"]["cast"] for s in saved["scenes"])
    assert make_video.main([*args, "--characters", "44"]) == 2
    assert "no scene 44" in capsys.readouterr().err


def test_a_missing_browser_stops_the_render_before_anything_is_made(tmp_path, monkeypatch):
    def none(plan):
        raise MediaError(characters.INSTALL)

    monkeypatch.setattr(characters, "check", none)
    opts = run.Options(tts="silent", images="placeholder", animate="kenburns", use_llm=False)
    with pytest.raises(MediaError, match="requirements-characters.txt"):
        run.render(characters.apply(_plan(FOOTBALL), "all"), tmp_path / "v", opts)
    assert not (tmp_path / "v" / "assets").exists()


# ── The page and the lists agree ─────────────────────────────────────────


def test_every_move_and_shot_on_the_list_exists_in_the_page():
    moves = (HERE / "moves.js").read_text(encoding="utf-8")
    listed = moves[moves.index("export const MOVES") :]
    assert all(re.search(rf"\b{name}\b", listed) for name in wardrobe()["moves"])
    stage = (HERE / "stage.js").read_text(encoding="utf-8")
    shots = {m["shot"] for m in wardrobe()["moves"].values()} | set(wardrobe()["shots"])
    assert all(re.search(rf"^  {name}: \{{ height", stage, re.M) for name in shots - {"auto"})


def test_every_recorded_move_is_in_the_file():
    file = json.loads((HERE / "models" / "moves.json").read_text(encoding="utf-8"))
    used = re.findall(r"recorded\('(\w+)'", (HERE / "moves.js").read_text(encoding="utf-8"))
    assert set(used) == set(file["clips"])
    for clip in file["clips"].values():
        assert len(clip["hips"]) == 3 * clip["frames"]
        turns = len(base64.b64decode(clip["turns"])) // 2
        assert turns == 4 * len(file["bones"]) * clip["frames"]


def test_every_team_has_a_kit_and_every_kit_its_colours():
    assert set(characters.TEAMS) <= set(wardrobe()["kits"])
    for kit in wardrobe()["kits"].values():
        assert {"top", "trim", "bottom", "socks", "shoes", "pattern"} <= set(kit)


# ── Filming ──────────────────────────────────────────────────────────────

SMALL = (180, 320)


@pytest.fixture
def filming():
    pytest.importorskip("playwright.sync_api")
    try:
        characters.check(characters.apply(_plan(FOOTBALL), "1"))
    except MediaError as exc:
        pytest.skip(str(exc))


@pytest.mark.enable_socket  # only this computer: Playwright talks to its browser
def test_a_still_shows_the_kit_and_is_made_once(filming, tmp_path):
    scene = Scene(id=1, narration="x", stage={"cast": [{"kit": "red"}], "colour": "#2050c0"})
    path = characters.still(scene, SMALL, tmp_path)
    with Image.open(path) as image:
        assert image.size == SMALL
        r, g, b = image.convert("RGB").getpixel((90, 185))  # the shirt
    assert r > 1.5 * g and r > 1.5 * b
    stamp = path.stat().st_mtime_ns
    assert characters.still(scene, SMALL, tmp_path) == path
    assert path.stat().st_mtime_ns == stamp
    scene.stage.cast[0].kit = "blue"
    assert characters.still(scene, SMALL, tmp_path) != path


@pytest.mark.enable_socket
def test_every_move_can_be_drawn(filming, tmp_path):
    moves, seen = list(wardrobe()["moves"]), set()
    for n in range(0, len(moves), 6):
        cast = [
            {"move": m, "body": "woman" if i % 2 else "man"} for i, m in enumerate(moves[n:][:6])
        ]
        path = characters.still(
            Scene(id=1, narration="x", stage={"cast": cast, "shot": "full"}), SMALL, tmp_path
        )
        seen.add(path.read_bytes())
    assert len(seen) == -(-len(moves) // 6)


@pytest.mark.enable_socket
def test_a_clip_lasts_as_long_as_the_scene_and_uses_the_picture(filming, tmp_path):
    picture = tmp_path / "back.png"
    Image.new("RGB", (400, 300), (20, 200, 40)).save(picture)
    stage = {"cast": [{"move": "wave"}], "set": "picture"}
    scene = Scene(id=3, narration="x", stage=stage)
    clip = characters.clip(scene, 0.5, SMALL, tmp_path, picture)
    assert probe_duration(clip) == pytest.approx(16 / 30, abs=0.04)
    frame = tmp_path / "frame.png"
    from studio.media import run_ffmpeg

    run_ffmpeg(["-i", str(clip), "-frames:v", "1", str(frame)])
    with Image.open(frame) as image:
        r, g, b = image.convert("RGB").getpixel((8, 12))
    assert g > 120 and r < 90 and b < 100
    assert not list(tmp_path.glob("part_*"))
    with pytest.raises(characters.StageError):
        characters.clip(scene, 0.5, SMALL, tmp_path, None)
