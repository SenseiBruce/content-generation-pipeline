"""Finance channel uploads add the video's own captions as its YouTube caption track."""

import json
import sys
import types
from pathlib import Path

import pytest

from agents import publisher

SRT = "1\n00:00:00,000 --> 00:00:02,000\nRBI holds the repo rate\n"


class _Call:
    def __init__(self, result):
        self.result = result

    def execute(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class _Request:
    def __init__(self, response):
        self.response = response

    def next_chunk(self):
        return None, self.response


class _YouTube:
    """Answers videos().insert, thumbnails().set and captions().list/insert."""

    def __init__(self, insert_caption=None):
        self.inserted_captions = []
        self.insert_caption = {"id": "cap1"} if insert_caption is None else insert_caption

    def videos(self):
        return types.SimpleNamespace(
            insert=lambda part, body, media_body: _Request({"id": "fin123", "kind": "v"})
        )

    def thumbnails(self):
        return types.SimpleNamespace(set=lambda videoId, media_body: _Call({}))

    def captions(self):
        yt = self

        class _Captions:
            def list(self, part, videoId):
                return _Call({"items": []})

            def insert(self, part, body, media_body):
                yt.inserted_captions.append((body, media_body))
                return _Call(yt.insert_caption)

        return _Captions()


@pytest.fixture
def fake_google(monkeypatch):
    http = types.ModuleType("googleapiclient.http")
    http.MediaFileUpload = lambda path, *a, **k: ("media", str(path))
    errors = types.ModuleType("googleapiclient.errors")

    class HttpError(Exception):
        pass

    errors.HttpError = HttpError
    pkg = types.ModuleType("googleapiclient")
    pkg.http, pkg.errors = http, errors
    monkeypatch.setitem(sys.modules, "googleapiclient", pkg)
    monkeypatch.setitem(sys.modules, "googleapiclient.http", http)
    monkeypatch.setitem(sys.modules, "googleapiclient.errors", errors)


@pytest.fixture
def youtube(monkeypatch, fake_google):
    yt = _YouTube()
    monkeypatch.setattr(publisher, "_get_youtube_client", lambda *a, **k: yt)
    monkeypatch.setattr(publisher, "_fetch_occupied_slots", lambda y: set())
    monkeypatch.delenv("UPLOAD_CAPTIONS", raising=False)
    return yt


def _render(tmp_path: Path, srt: str | None = SRT) -> Path:
    video = tmp_path / "abc123_rbi_holds_final.mp4"
    video.write_bytes(b"video")
    if srt is not None:
        video.with_suffix(".srt").write_text(srt, encoding="utf-8")
    return video


def _openlens(tmp_path: Path, video: Path, with_srt: bool = True) -> Path:
    out = video.with_name(f"{video.stem}_openlens")
    out.mkdir()
    cut = out / "final.mp4"
    cut.write_bytes(b"cut video")
    files = {"mp4": "final.mp4"}
    if with_srt:
        (out / "final.srt").write_text(SRT, encoding="utf-8")
        files["srt"] = "final.srt"
    (out / "summary.json").write_text(
        json.dumps({"files": files, "kept_duration": 20.0, "removed_duration": 3.0}),
        encoding="utf-8",
    )
    return cut


SCRIPT = {"title": "RBI holds the repo rate", "project_name": "rbi_holds", "tags": ["RBI"]}


# ── Which subtitles belong to the video ──────────────────────────────────


def test_stitcher_srt_is_found_next_to_the_render(tmp_path):
    video = _render(tmp_path)
    assert publisher.finance_captions_for(video) == video.with_suffix(".srt")


def test_missing_or_empty_srt_gives_none(tmp_path):
    assert publisher.finance_captions_for(_render(tmp_path, srt=None)) is None
    other = tmp_path / "other"
    other.mkdir()
    assert publisher.finance_captions_for(_render(other, srt="")) is None


def test_openlens_cut_uses_openlens_subtitles(tmp_path):
    video = _render(tmp_path)
    cut = _openlens(tmp_path, video)
    assert publisher.finance_captions_for(cut) == cut.parent / "final.srt"


def test_openlens_cut_without_subtitles_never_takes_the_stitcher_srt(tmp_path):
    video = _render(tmp_path)
    cut = _openlens(tmp_path, video, with_srt=False)
    # The stitcher's timings run ahead of the cut video, so no captions at all.
    assert publisher.finance_captions_for(cut) is None


# ── upload_video sends them ──────────────────────────────────────────────


def test_upload_adds_the_render_srt_as_caption_track(tmp_path, youtube):
    video = _render(tmp_path)
    assert publisher.upload_video(video, SCRIPT) == "fin123"
    assert len(youtube.inserted_captions) == 1
    body, media = youtube.inserted_captions[0]
    assert body["snippet"]["videoId"] == "fin123"
    assert body["snippet"]["language"] == "en"
    assert media == ("media", str(video.with_suffix(".srt")))


def test_upload_of_openlens_cut_sends_openlens_subtitles(tmp_path, youtube):
    cut = _openlens(tmp_path, _render(tmp_path))
    assert publisher.upload_video(cut, SCRIPT) == "fin123"
    assert youtube.inserted_captions[0][1] == ("media", str(cut.parent / "final.srt"))


def test_upload_without_srt_still_succeeds(tmp_path, youtube):
    assert publisher.upload_video(_render(tmp_path, srt=None), SCRIPT) == "fin123"
    assert youtube.inserted_captions == []


def test_upload_captions_off(tmp_path, youtube, monkeypatch):
    monkeypatch.setenv("UPLOAD_CAPTIONS", "0")
    assert publisher.upload_video(_render(tmp_path), SCRIPT) == "fin123"
    assert youtube.inserted_captions == []


def test_refused_caption_track_never_fails_the_upload(tmp_path, youtube):
    youtube.insert_caption = RuntimeError("403 forbidden")
    assert publisher.upload_video(_render(tmp_path), SCRIPT) == "fin123"
    assert len(youtube.inserted_captions) == 1
