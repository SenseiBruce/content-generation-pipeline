"""Three covers from a video's own pictures: which picture, which layout, what is kept."""

import json

import pytest
from PIL import Image, ImageChops

import make_video
from studio import covers, run
from studio.media import MediaError
from studio.models import Scene, VideoPlan

COLOURS = [(90, 90, 90), (30, 60, 30), (40, 40, 160), (120, 120, 120)]


def _video(folder, bigs=("", "", "", ""), aspect="9:16", title="Argentina beat England"):
    scenes = [
        Scene(id=i + 1, narration=f"Line {i}.", visual_prompt="v", motion_prompt="m", big_text=big)
        for i, big in enumerate(bigs)
    ]
    run.save_plan(VideoPlan(title=title, aspect_ratio=aspect, scenes=scenes), folder)
    (folder / "assets").mkdir()
    rows = []
    for scene, colour in zip(scenes, COLOURS):
        name = f"image_{scene.id:02d}.png"
        Image.new("RGB", (360, 640), colour).save(folder / "assets" / name)
        rows.append({"id": scene.id, "assets": {"image": name}})
    (folder / "storyboard.json").write_text(json.dumps({"scenes": rows}))
    return folder


def _notes(folder):
    return json.loads((folder / "covers" / "covers.json").read_text(encoding="utf-8"))


def test_three_covers_with_three_different_pictures(tmp_path):
    folder = _video(tmp_path / "v", bigs=("", "1971", "", "4-1"))
    made = covers.make(folder)
    assert [Image.open(p).size for p in made] == [(720, 1280)] * 3
    # The opening, the last huge number, and the one that stands out from both.
    assert [(n["scene"], n["layout"]) for n in _notes(folder)] == [
        (1, "top"),
        (4, "number"),
        (3, "base"),
    ]


def test_words_stay_in_the_part_a_profile_shows(tmp_path):
    folder = _video(tmp_path / "v", bigs=("", "1971", "", "4-1"))
    left, top, right, bottom = covers.safe_box((720, 1280))
    assert top >= 160 and bottom <= 1120  # 3:4 of a 720 wide cover is 960 tall
    plain = Image.new("RGB", (720, 1280), COLOURS[0])
    for layout in ("top", "number"):
        drawn = covers.draw(
            folder / "assets" / "image_01.png",
            layout,
            "GOALKEEPER SAVES EVERYTHING",
            "",
            (720, 1280),
        )
        changed = ImageChops.difference(drawn, plain).convert("L").point(lambda v: 255 * (v > 40))
        box = changed.getbbox()
        assert box and box[0] >= 0 and box[1] >= 160 and box[2] <= 720 and box[3] <= 1120


@pytest.mark.parametrize(
    "title, words",
    [
        ("Argentina beat England 4-1, fifteen years before Maradona", "Argentina beat England 4-1"),
        ("Gold, silver and bronze", "Gold, silver and bronze"),
        (
            "Why nobody in the whole stadium believed him",
            "Why nobody in the whole stadium believed him",
        ),
    ],
)
def test_cover_words(title, words):
    assert covers.short_words(title) == words


def test_the_big_number_is_not_said_twice():
    assert covers._without("Argentina beat England 4-1", "4-1") == "Argentina beat England"
    assert covers._without("Score 4-1", "4-1") == "Score 4-1"


def test_one_picture_is_enough_and_none_is_refused(tmp_path):
    folder = _video(tmp_path / "v", bigs=("",))
    assert len(covers.make(folder)) == 3
    (folder / "assets" / "image_01.png").unlink()
    with pytest.raises(MediaError, match="no pictures yet"):
        covers.make(folder)


def test_a_picked_cover_survives_making_the_video_again(tmp_path):
    folder = _video(tmp_path / "v")
    covers.make(folder)
    assert covers.picked(folder) == 0
    chosen = covers.use(folder, 2).read_bytes()
    plan = VideoPlan.model_validate_json((folder / "plan.json").read_text())
    picture, opts = folder / "assets" / "image_01.png", run.Options(use_llm=False)
    assert run._make_thumbnail(plan, picture, folder, opts).read_bytes() == chosen
    assert covers.showing(folder) == 2
    covers.make(folder, "Other words")  # new covers: the old choice is still the thumbnail
    assert covers.showing(folder) == 0 and covers.picked(folder) == 2
    # Asking for certain words is asking for a new thumbnail.
    opts.thumb_text = "New words"
    run._make_thumbnail(plan, picture, folder, opts)
    assert covers.picked(folder) == 0


def test_from_the_terminal(tmp_path, capsys):
    folder = _video(tmp_path / "v")
    assert make_video.main(["--covers", str(folder), "--use-cover", "1"]) == 1
    assert "make them with --covers first" in capsys.readouterr().err
    assert make_video.main(["--covers", str(folder), "--thumb-text", "Four goals"]) == 0
    assert _notes(folder)[0]["text"] == "Four goals"
    assert make_video.main(["--covers", str(folder), "--use-cover", "3"]) == 0
    assert (folder / "thumbnail.jpg").read_bytes() == (folder / "covers/cover_3.jpg").read_bytes()
    assert make_video.main(["--covers", str(tmp_path)]) == 1
