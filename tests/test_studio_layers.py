"""Moving layers, with a stand-in for the cut-out model (no download)."""

import json
import shutil
import subprocess

import pytest
from PIL import Image, ImageDraw

import make_video
from studio import costs, doctor, layers, run, story, underline, visuals
from studio.media import short_hash

SIZE = (270, 480)
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def picture(path, box=(100, 200, 170, 480)):
    """A red person on a blue wall."""
    img = Image.new("RGB", SIZE, (20, 40, 200))
    ImageDraw.Draw(img).rectangle(box, fill=(220, 30, 30))
    img.save(path)
    return path


def red_is_front(image):
    red, _, _ = image.split()
    return red.point(lambda v: 255 if v > 120 else 0)


@pytest.fixture
def cut(monkeypatch):
    pytest.importorskip("numpy")
    made = []

    def fake(image):
        made.append(image.size)
        return red_is_front(image)

    monkeypatch.setattr(layers, "cutout", fake)
    monkeypatch.setattr(layers, "ready", lambda: None)
    return made


def test_the_front_is_cut_out_and_the_wall_closes_behind_it(cut, tmp_path):
    back, front = layers.split(picture(tmp_path / "a.png"), SIZE, tmp_path)
    with Image.open(front) as f:
        assert f.mode == "RGBA"
        assert f.getpixel((135, 350)) == (220, 30, 30, 255)
        assert f.getpixel((20, 100))[3] == 0
    with Image.open(back) as b:
        for spot in ((135, 350), (135, 210), (101, 400), (20, 100)):
            r, g, blue = b.getpixel(spot)
            assert abs(r - 20) < 12 and abs(blue - 200) < 12, spot  # no red left behind


@pytest.mark.parametrize("box", [(0, 0, 8, 8), (0, 0, 270, 470)])
def test_a_picture_with_no_clear_front_is_refused(cut, tmp_path, box):
    with pytest.raises(layers.NoSubject):
        layers.split(picture(tmp_path / "a.png", box), SIZE, tmp_path)


def _find(clip, at):
    """Left edge and width of the red front, in the frame at ``at`` seconds."""
    shot = clip.with_suffix(f".{at}.png")
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-ss", str(at), "-i", str(clip)]
    subprocess.run([*cmd, "-frames:v", "1", str(shot)], check=True)
    with Image.open(shot) as img:
        left, _, right, _ = red_is_front(img.convert("RGB")).getbbox()
    return left, right - left


@needs_ffmpeg
def test_the_clip_has_the_right_length_and_the_front_comes_closer(cut, tmp_path):
    from studio.media import probe_duration

    image = picture(tmp_path / "a.png")
    clip = layers.animate(image, 1.0, 1, SIZE, tmp_path)
    assert abs(probe_duration(clip) - 1.0) < 0.05
    (_, before), (_, after) = _find(clip, 0), _find(clip, 0.95)
    assert after > before * 1.05

    stamp = clip.stat().st_mtime_ns
    assert layers.animate(image, 1.0, 1, SIZE, tmp_path) == clip
    assert clip.stat().st_mtime_ns == stamp and len(cut) == 1  # reused
    picture(image, (60, 200, 170, 480))  # another take, same file name
    assert layers.animate(image, 1.0, 1, SIZE, tmp_path) != clip


@needs_ffmpeg
def test_a_video_uses_it_and_names_the_scene_it_could_not_split(cut, tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    takes = iter([(100, 200, 170, 480), (0, 0, 5, 5)])
    monkeypatch.setitem(
        visuals.IMAGE_PROVIDERS, "placeholder", lambda p, a, out: picture(out, next(takes))
    )
    monkeypatch.setattr(visuals, "RESOLUTIONS", {"9:16": SIZE})
    plan = run.plan_from_script("A man waits.\n\nThe sea is empty.", use_llm=False)
    assert len(plan.scenes) == 2
    opts = run.Options(tts="silent", images="placeholder", animate="layers", use_llm=False)
    opts.workers, opts.captions, opts.thumbnail = 1, False, False
    result = run.render(plan, tmp_path / "v", opts)
    assert result.final.exists()
    assert [(s["scene"], s["used"]) for s in result.stand_ins] == [(2, "kenburns")]
    timeline = json.loads(result.timeline.read_text())
    assert "motion" in timeline["scenes"][0]["assets"]
    assert result.cost["full_render"] == 0 and not result.cost["unpriced"]


def test_a_missing_install_stops_before_any_picture_is_paid_for(monkeypatch, tmp_path):
    monkeypatch.setattr(layers, "installed", lambda: False)
    monkeypatch.setattr(run.visuals, "generate_image", lambda *a, **k: pytest.fail("paid"))
    plan = run.plan_from_script("The light never sleeps.", use_llm=False)
    opts = run.Options(tts="silent", images="placeholder", animate="layers")
    with pytest.raises(run.MediaError, match="requirements-layers.txt"):
        run.render(plan, tmp_path / "v", opts)
    assert not doctor._layers().ok


def test_it_is_free_and_on_the_command_line():
    assert costs.motion_item("layers", 1, 5.0, costs.load_rates()).cost == 0
    assert make_video.parse_args(["s.txt", "--animate", "layers"]).animate == "layers"


def test_the_real_model_finds_a_person_shape():
    """Runs in CI's ``voice`` job, where the model may be downloaded."""
    pytest.importorskip("onnxruntime")
    pytest.importorskip("numpy")
    from studio import local_models

    if not local_models.have(local_models.CUTOUT_MODEL):
        pytest.skip("the cut-out model isn't downloaded")
    img = Image.new("RGB", (540, 960), (60, 90, 60))
    draw = ImageDraw.Draw(img)
    draw.ellipse((210, 200, 330, 340), fill=(230, 180, 150))
    draw.rounded_rectangle((170, 340, 370, 700), 40, fill=(200, 30, 30))
    draw.rectangle((190, 700, 350, 940), fill=(240, 240, 240))
    mask = layers.cutout(img)
    assert mask.getpixel((270, 500)) > 200 and mask.getpixel((40, 100)) < 30


def _chalk_pixels(img, x0, y0, x1, y1):
    rgb = img.convert("RGB")
    return [
        (x, y)
        for y in range(y0, y1)
        for x in range(x0, x1)
        if rgb.getpixel((x, y))[1] > 150 and rgb.getpixel((x, y))[2] > 150
    ]


@needs_ffmpeg
def test_underline_sits_behind_the_front_and_draws_on(tmp_path):
    back = tmp_path / "back.png"
    front = tmp_path / "front.png"
    Image.new("RGB", SIZE, (0, 0, 0)).save(back)
    cutout_img = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    ImageDraw.Draw(cutout_img).rectangle((115, 0, 155, SIZE[1]), fill=(220, 30, 30, 255))
    cutout_img.save(front)

    behind = story.big_type("1971", SIZE, tmp_path)
    under = underline.picture("1971", SIZE, "on", tmp_path)
    x0, y0, x1, y1 = underline.layout("1971", SIZE)
    clip = layers.film(back, front, 1.2, 0, SIZE, tmp_path / "line.mp4", behind, under, "1971")

    def frame(at):
        shot = tmp_path / f"frame_{at}.png"
        cmd = ["ffmpeg", "-loglevel", "error", "-y", "-ss", str(at), "-i", str(clip)]
        subprocess.run([*cmd, "-frames:v", "1", str(shot)], check=True)
        with Image.open(shot) as img:
            return img.convert("RGB")

    start_frame = frame(0.1)
    assert _chalk_pixels(start_frame, x0, y0, x1, y1) == []

    end_frame = frame(1.0)
    beside = [(x, y) for x, y in _chalk_pixels(end_frame, x0, y0, x1, y1) if x < 105 or x > 165]
    assert beside
    assert _chalk_pixels(end_frame, 125, y0, 145, y1) == []
    assert end_frame.getpixel((135, (y0 + y1) // 2))[0] > 150


def test_cache_key_without_underline_is_unchanged(tmp_path, monkeypatch):
    image = picture(tmp_path / "a.png")
    expected = short_hash("layers", layers.VERSION, layers._mark(image), 1.0, *SIZE, "1971")
    expected_clip = tmp_path / f"motion_01_{expected}.mp4"
    expected_clip.write_bytes(b"x" * 2000)
    assert layers.animate(image, 1.0, 1, SIZE, tmp_path, big_text="1971") == expected_clip

    plain = short_hash("layers", layers.VERSION, layers._mark(image), 1.0, *SIZE)
    plain_clip = tmp_path / f"motion_01_{plain}.mp4"
    plain_clip.write_bytes(b"x" * 2000)
    assert layers.animate(image, 1.0, 1, SIZE, tmp_path, underline="gold") == plain_clip

    monkeypatch.setattr(layers, "ready", lambda: None)
    monkeypatch.setattr(layers, "split", lambda *a: (image, image))
    monkeypatch.setattr(story, "big_type", lambda *a: image)
    monkeypatch.setattr(underline, "picture", lambda *a: image)
    monkeypatch.setattr(layers, "film", lambda back, front, length, idx, size, out, *a: out)
    with_on = layers.animate(image, 1.0, 1, SIZE, tmp_path, big_text="1971", underline="on")
    with_gold = layers.animate(image, 1.0, 1, SIZE, tmp_path, big_text="1971", underline="gold")
    assert with_on != expected_clip
    assert with_gold != expected_clip
    assert with_on != with_gold
