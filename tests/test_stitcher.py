from pathlib import Path

from agents.stitcher import _create_caption_image, _ffprobe_duration


def test_create_caption_image_writes_nonzero_file(tmp_path: Path):
    out = tmp_path / "caption.png"
    ok = _create_caption_image("RBI hikes repo rate today", out)
    assert ok is True
    assert out.exists()
    assert out.stat().st_size > 0


def test_ffprobe_duration_defaults_when_file_missing(tmp_path: Path):
    missing = tmp_path / "missing.wav"
    assert _ffprobe_duration(missing) == 3.0


def test_caption_font_is_full_size_even_without_helvetica(monkeypatch):
    from agents import stitcher

    monkeypatch.setattr(
        stitcher,
        "CAPTION_FONT_CANDIDATES",
        ["/nonexistent/Helvetica.ttc", *stitcher.CAPTION_FONT_CANDIDATES[1:]],
    )
    monkeypatch.delenv("CAPTION_FONT_FILE", raising=False)
    font = stitcher._caption_font(56)
    # Pillow's old fallback was a fixed ~10px bitmap font: unreadable on a 1080x1920 frame.
    assert getattr(font, "size", 0) == 56


def test_caption_font_falls_back_to_a_scalable_builtin(monkeypatch):
    from agents import stitcher

    monkeypatch.setattr(stitcher, "CAPTION_FONT_CANDIDATES", ["/nonexistent/font.ttf"])
    monkeypatch.delenv("CAPTION_FONT_FILE", raising=False)
    assert getattr(stitcher._caption_font(48), "size", 0) == 48


def test_long_caption_lines_are_shrunk_to_fit_the_frame(monkeypatch, tmp_path: Path):
    from PIL import Image

    from agents import stitcher

    seen: list[int] = []
    real = stitcher._caption_font

    def spy(size):
        seen.append(size)
        return real(size)

    monkeypatch.setattr(stitcher, "_caption_font", spy)
    out = tmp_path / "caption.png"
    assert _create_caption_image("MMMM MMMM MMMM MMMM MMMM MM", out)
    assert seen[-1] < stitcher.CAPTION_FONT_SIZE
    # Nothing is drawn in the outer 20px on either side.
    alpha = Image.open(out).getchannel("A")
    assert alpha.crop((0, 0, 20, 1920)).getextrema() == (0, 0)
    assert alpha.crop((1060, 0, 1080, 1920)).getextrema() == (0, 0)


def _srt_cues(srt: str) -> list[tuple[str, str, str]]:
    cues = []
    for block in srt.strip().split("\n\n"):
        _num, times, text = block.split("\n", 2)
        start, end = times.split(" --> ")
        cues.append((start, end, text))
    return cues


def test_narration_srt_keeps_each_scene_inside_its_own_time():
    from agents.stitcher import build_narration_srt

    srt = build_narration_srt(
        [
            {"id": 1, "voice_over": "RBI kept the repo rate at 6.5% today, surprising markets."},
            {"id": 2, "voice_over": "Your ₹50 lakh home loan EMI stays the same."},
        ],
        [4.0, 3.5],
    )
    cues = _srt_cues(srt)
    text = " ".join(c[2] for c in cues)
    assert text.startswith("RBI kept the repo rate")
    assert "₹50 lakh" in text  # captions show what viewers read, not the spoken form
    second = next(c for c in cues if c[2].startswith("Your"))
    assert second[0] >= "00:00:04,000"  # scene 2 starts after scene 1's 4 seconds
    assert cues[-1][1] <= "00:00:07,500"
    assert all(len(c[2].split()) <= 6 for c in cues)


def test_narration_srt_is_empty_without_narration():
    from agents.stitcher import build_narration_srt

    assert build_narration_srt([{"id": 1, "voice_over": ""}], [3.0]) == ""


def test_stitch_video_writes_captions_next_to_the_video(monkeypatch, tmp_path: Path):
    from agents import stitcher

    monkeypatch.setattr(stitcher, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(stitcher, "MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(stitcher, "_render_scene_clip", lambda scene, img, aud, out: True)
    durations = {"a1.wav": 2.0, "a2.wav": 3.0}
    monkeypatch.setattr(stitcher, "_ffprobe_duration", lambda p: durations[Path(p).name])

    def fake_concat(clips, out: Path) -> bool:
        out.write_bytes(b"mp4")
        return True

    monkeypatch.setattr(stitcher, "_concatenate_clips", fake_concat)
    script = {
        "project_name": "Repo rate",
        "metadata": {"story_hash": "h1"},
        "scenes": [
            {"id": 1, "voice_over": "First scene words."},
            {"id": 2, "voice_over": "Second scene words here."},
        ],
    }
    final = stitcher.stitch_video(
        script,
        {1: tmp_path / "i1.png", 2: tmp_path / "i2.png"},
        {1: tmp_path / "a1.wav", 2: tmp_path / "a2.wav"},
    )
    assert final is not None
    srt = final.with_suffix(".srt")
    assert srt.name == "h1_Repo_rate_final.srt"
    cues = _srt_cues(srt.read_text(encoding="utf-8"))
    assert cues[0][2] == "First scene words."
    assert cues[-1][2] == "Second scene words here."
    assert cues[-1][0] >= "00:00:02,000" and cues[-1][1] <= "00:00:05,000"


def test_a_captions_failure_never_stops_the_video(monkeypatch, tmp_path: Path):
    from agents import stitcher

    def boom(scenes, durations):
        raise ValueError("bad timing")

    monkeypatch.setattr(stitcher, "build_narration_srt", boom)
    assert stitcher._write_narration_srt([], [], tmp_path / "x.srt") is None
    assert not (tmp_path / "x.srt").exists()
