"""The ``--ui`` server: what it answers, what it refuses, which commands it runs."""

import json
from io import BytesIO
from pathlib import Path

import pytest

from studio import run, ui
from studio.models import Scene, VideoPlan

TOKEN = "t0ken"


class FakeSocket:
    """One request in, the raw reply out, so no real port is needed."""

    def __init__(self, raw: bytes):
        self.raw, self.sent = raw, b""

    def makefile(self, *args, **kwargs):
        return BytesIO(self.raw)

    def sendall(self, data):
        self.sent += bytes(data)


@pytest.fixture
def site(tmp_path: Path, monkeypatch):
    studio = ui.Studio(tmp_path / "videos")
    started: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(studio.job, "start", lambda label, args: started.append((label, args)))
    handler = ui.make_handler(studio, TOKEN)

    def ask(method, path, body=None, host="127.0.0.1:8765", token=TOKEN, extra=()):
        data = b"" if body is None else json.dumps(body).encode()
        lines = [f"{method} {path} HTTP/1.1", f"Host: {host}", "Connection: close"]
        lines += [f"X-Studio-Token: {token}", f"Content-Length: {len(data)}", *extra]
        sock = FakeSocket("\r\n".join(lines).encode() + b"\r\n\r\n" + data)
        handler(sock, ("127.0.0.1", 1), None)
        head, _, payload = sock.sent.partition(b"\r\n\r\n")
        return int(head.split()[1]), head.decode(), payload

    plan = VideoPlan(
        title="Gold",
        scenes=[Scene(id=1, narration="Gold rose.", visual_prompt="v", motion_prompt="m")],
    )
    folder = studio.out / "gold"
    run.save_plan(plan, folder)
    (folder / "assets").mkdir()
    (folder / "assets" / "image_01_a.png").write_bytes(b"0123456789")
    record = {"scenes": [{"id": 1, "assets": {"image": "image_01_a.png"}}]}
    (folder / "storyboard.json").write_text(json.dumps(record))
    return ask, started, folder


def test_page_and_state(site):
    ask, _, _ = site
    status, _, page = ask("GET", "/")
    assert status == 200 and TOKEN.encode() in page
    status, _, body = ask("GET", "/api/state")
    video = json.loads(body)["videos"][0]
    assert status == 200 and video["title"] == "Gold" and video["drawn"]
    assert video["scenes"][0]["image"].startswith("/files/gold/assets/image_01_a.png?")
    assert video["final"] is None


def test_a_video_made_without_a_storyboard_shows_its_pictures(site):
    ask, _, folder = site
    (folder / "storyboard.json").rename(folder / "timeline.json")
    video = json.loads(ask("GET", "/api/state")[2])["videos"][0]
    assert video["drawn"] and video["scenes"][0]["image"]
    (folder / "timeline.json").unlink()
    video = json.loads(ask("GET", "/api/state")[2])["videos"][0]
    assert not video["drawn"] and video["scenes"][0]["image"] is None


def test_a_wrong_setting_is_said_on_the_page(site, monkeypatch):
    ask, _, _ = site
    monkeypatch.setenv("STUDIO_IMAGES", "nope")
    status, _, body = ask("GET", "/api/state")
    assert status == 500 and "nope" in json.loads(body)["error"]


def test_only_its_own_page_may_ask(site):
    ask, started, _ = site
    assert ask("GET", "/", host="evil.example:8765")[0] == 403
    assert ask("GET", "/api/state", token="wrong")[0] == 403
    assert ask("POST", "/api/render", {"slug": "gold"}, token="wrong")[0] == 403
    assert started == []


@pytest.mark.parametrize(
    "path", ["../secret.png", "%2e%2e/secret.png", "gold/plan.json", "gold/nope.png"]
)
def test_files_stay_inside_the_videos_folder(site, path):
    ask, _, folder = site
    (folder.parent.parent / "secret.png").write_bytes(b"x")
    assert ask("GET", f"/files/{path}")[0] == 404


def test_a_player_can_seek(site):
    ask, _, _ = site
    url = "/files/gold/assets/image_01_a.png?1"
    assert ask("GET", url)[2] == b"0123456789"
    status, head, part = ask("GET", url, extra=["Range: bytes=2-4"])
    assert status == 206 and part == b"234" and "bytes 2-4/10" in head
    assert ask("GET", url, extra=["Range: bytes=-3"])[2] == b"789"
    assert ask("GET", url, extra=["Range: bytes=50-"])[0] == 416


def test_buttons_run_the_same_commands(site):
    ask, started, folder = site
    plan = ["--from-plan", str(folder / "plan.json")]
    draw = {"script": "Gold rose.", "title": "--check", "aspect": "16:9"}
    assert ask("POST", "/api/draw", draw)[0] == 200
    args = started[-1][1]
    assert Path(args[0]).read_text() == "Gold rose.\n" and "--title=--check" in args
    assert args[1:4] == ["--storyboard", "--aspect", "16:9"]
    ask("POST", "/api/redo", {"slug": "gold", "scene": 1})
    assert started[-1][1] == [*plan, "--storyboard", "--redo", "1"]
    ask("POST", "/api/sample", {"slug": "gold"})
    assert started[-1][1] == [*plan, "--sample", "1"]
    ask("POST", "/api/render", {"slug": "gold"})
    assert started[-1][1] == plan


def test_rewording_changes_only_that_prompt(site):
    ask, started, folder = site
    body = {"slug": "gold", "scene": 1, "visual_prompt": " a gold\nbar "}
    assert ask("POST", "/api/reword", body)[0] == 200
    scene = json.loads((folder / "plan.json").read_text())["scenes"][0]
    assert scene["visual_prompt"] == "a gold bar" and scene["motion_prompt"] == "m"
    assert started[-1][1][-1] == "--storyboard"


@pytest.mark.parametrize(
    "path, body, status",
    [
        ("draw", {"script": " ", "aspect": "9:16"}, 400),
        ("draw", {"script": "x", "aspect": "4:3"}, 400),
        ("render", {"slug": "../gold"}, 404),
        ("redo", {"slug": "gold", "scene": "1; rm"}, 404),
        ("reword", {"slug": "gold", "scene": 9, "visual_prompt": "x"}, 404),
        ("nope", {}, 404),
    ],
)
def test_bad_requests_start_nothing(site, path, body, status):
    ask, started, _ = site
    assert ask("POST", f"/api/{path}", body)[0] == status and started == []


def test_choosing_a_caption_look(site):
    ask, started, folder = site
    state = json.loads(ask("GET", "/api/state")[2])
    assert state["videos"][0]["caption_look"] == "classic"
    assert "boxed" in [look["name"] for look in state["looks"]]
    # Nothing made yet: the choice is only remembered.
    body = {"slug": "gold", "look": "boxed"}
    assert ask("POST", "/api/look", body)[0] == 200 and started == []
    assert json.loads(ask("GET", "/api/state")[2])["videos"][0]["caption_look"] == "boxed"
    # A finished video gets it at once.
    (folder / "final.mp4").write_bytes(b"x")
    ask("POST", "/api/look", {"slug": "gold", "look": "calm"})
    assert started[-1][1] == ["--recaption", str(folder), "--caption-look", "calm"]
    assert ask("POST", "/api/look", {"slug": "gold", "look": "--check"})[0] == 400
    assert ask("POST", "/api/look", {"slug": "../gold", "look": "calm"})[0] == 404
    assert len(started) == 1


def test_stopping_does_not_start_waiting_scenes():
    import threading

    begun, go = [], threading.Event()

    def work(i):
        begun.append(i)
        go.wait(5)

    with pytest.raises(KeyboardInterrupt):
        with run.worker_pool(1) as pool:
            for i in range(5):
                pool.submit(work, i)
            while not begun:
                pass
            threading.Timer(0.1, go.set).start()
            raise KeyboardInterrupt
    assert begun == [0]
