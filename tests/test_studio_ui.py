"""The ``--ui`` server: what it answers, what it refuses, which commands it runs."""

import json
import os
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from studio import covers, run, ui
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
    monkeypatch.setattr(
        studio.job, "start", lambda label, args, then=None: started.append((label, args))
    )
    handler = ui.make_handler(studio, TOKEN)

    def ask(method, path, body=None, host="127.0.0.1:8765", token=TOKEN, extra=()):
        data = (
            b"" if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
        )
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


def _photo(colour="red") -> bytes:
    out = BytesIO()
    Image.new("RGB", (90, 160), colour).save(out, "PNG")
    return out.getvalue()


def _scene(ask):
    return json.loads(ask("GET", "/api/state")[2])["videos"][0]["scenes"][0]


def test_your_own_picture_can_be_added_and_taken_off(site, monkeypatch):
    ask, started, folder = site
    monkeypatch.setenv("STUDIO_IMAGES", "openai")
    assert not _scene(ask)["own"]
    assert ask("POST", "/api/picture/gold/1", _photo())[0] == 200
    scene = _scene(ask)
    assert scene["own"] and "/assets/own_01_" in scene["image"]
    assert started == []  # nothing is drawn, so nothing is paid for
    assert ask("GET", scene["image"])[0] == 200
    assert ask("POST", "/api/ai_picture", {"slug": "gold", "scene": 1})[0] == 200
    assert not _scene(ask)["own"] and started[-1][1][-1] == "--storyboard"


def test_your_own_picture_is_not_in_the_price(site, monkeypatch):
    ask, _, folder = site
    monkeypatch.setenv("STUDIO_IMAGES", "openai")
    monkeypatch.setenv("STUDIO_TTS", "silent")
    monkeypatch.setenv("STUDIO_ANIMATE", "kenburns")
    (folder / "storyboard.json").unlink()
    price = lambda: json.loads(ask("GET", "/api/state")[2])["videos"][0]["video_cost"]  # noqa: E731
    assert price() == 0.06
    ask("POST", "/api/picture/gold/1", _photo())
    assert price() == 0


def test_describing_a_picture_goes_back_to_ai(site):
    ask, _, _ = site
    ask("POST", "/api/picture/gold/1", _photo())
    ask("POST", "/api/reword", {"slug": "gold", "scene": 1, "visual_prompt": "a gold bar"})
    assert not _scene(ask)["own"]


def test_uploads_are_as_guarded_as_the_rest(site, monkeypatch):
    ask, started, folder = site
    before = (folder / "plan.json").read_text()
    url = "/api/picture/gold/1"
    assert ask("POST", url, _photo(), token="wrong")[0] == 403
    assert ask("POST", url, _photo(), host="evil.example")[0] == 403
    for path in ("..%2Fgold/1", "%2e%2e/1", "gold/9", "gold/x", "gold/-1", "gold", "gold/1/2"):
        assert ask("POST", f"/api/picture/{path}", _photo())[0] == 404
    status, _, body = ask("POST", url, b"%PDF-1.7")
    assert status == 400 and "not a picture" in json.loads(body)["error"]
    monkeypatch.setattr(ui.Job, "running", lambda self: True)
    assert ask("POST", url, _photo())[0] == 409
    assert (folder / "plan.json").read_text() == before and started == []


def test_only_uploads_may_be_large_and_only_with_the_token(site):
    ask, _, _ = site
    assert ask("POST", "/api/render", b" " * (ui.MAX_BODY + 1))[0] == 413
    big = b"x" * (ui.MAX_BODY + 1)
    assert ask("POST", "/api/picture/gold/1", big)[0] == 400  # read, but not a picture
    assert ask("POST", "/api/picture/gold/1", big, token="wrong")[0] == 403


def test_an_upload_over_the_limit_is_refused(site, monkeypatch):
    ask, _, _ = site
    monkeypatch.setattr(ui, "MAX_PICTURE", 100)
    status, _, body = ask("POST", "/api/picture/gold/1", _photo())
    assert status == 413 and "too big" in json.loads(body)["error"]


def test_scenes_can_be_laid_out_before_any_picture_is_drawn(site):
    ask, started, folder = site
    draw = {"script": "Gold rose.", "title": "", "aspect": "9:16", "plan_only": True}
    assert ask("POST", "/api/draw", draw)[0] == 200
    assert "--plan-only" in started[-1][1] and "--storyboard" not in started[-1][1]
    assert ask("POST", "/api/pictures", {"slug": "gold"})[0] == 200
    assert started[-1][1] == ["--from-plan", str(folder / "plan.json"), "--storyboard"]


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


def test_sound_flags_reach_the_videos_the_page_renders(tmp_path, monkeypatch):
    import make_video

    monkeypatch.chdir(tmp_path)
    sound = make_video.ui_sound(
        make_video.parse_args(["--ui", "--music", "tracks", "--sfx", "fx", "--mood", "calm"])
    )
    assert sound[:4] == ["--music", str(tmp_path / "tracks"), "--sfx", str(tmp_path / "fx")]
    assert sound[-2:] == ["--mood", "calm"]

    folder = tmp_path / "videos" / "demo"
    folder.mkdir(parents=True)
    (folder / "plan.json").write_text("{}", encoding="utf-8")
    studio = ui.Studio(tmp_path / "videos", sound)
    started = []
    monkeypatch.setattr(studio.job, "start", lambda label, args, then=None: started.append(args))
    studio.act("render", {"slug": "demo"})
    studio.act("sample", {"slug": "demo"})
    studio.act("pictures", {"slug": "demo"})
    assert started[0][-len(sound) :] == sound
    assert started[1][-len(sound) :] == sound
    assert "--music" not in started[2]


def test_a_free_voice_and_motion_can_be_picked(site, monkeypatch):
    ask, started, folder = site
    monkeypatch.setenv("STUDIO_TTS", "elevenlabs")
    state = json.loads(ask("GET", "/api/state")[2])
    assert (state["videos"][0]["voice"], state["videos"][0]["motion"]) == ("", "")
    assert [v["name"] for v in state["voices"]] == ["", "kokoro"]
    before = state["videos"][0]["video_cost"]

    assert ask("POST", "/api/pick", {"slug": "gold", "voice": "kokoro"})[0] == 200
    assert ask("POST", "/api/pick", {"slug": "gold", "motion": "layers"})[0] == 200
    assert started == []  # only remembered
    video = json.loads(ask("GET", "/api/state")[2])["videos"][0]
    assert (video["voice"], video["motion"]) == ("kokoro", "layers")
    assert video["video_cost"] <= before

    # --voice= : a voice set up for ElevenLabs is not one Kokoro has.
    flags = ["--tts", "kokoro", "--voice=", "--animate", "layers"]
    ask("POST", "/api/render", {"slug": "gold"})
    assert started[-1][1] == ["--from-plan", str(folder / "plan.json"), *flags]
    ask("POST", "/api/sample", {"slug": "gold"})
    assert started[-1][1][-5:] == flags
    ask("POST", "/api/redo", {"slug": "gold", "scene": 1})
    assert "--tts" not in started[-1][1]

    assert ask("POST", "/api/pick", {"slug": "gold", "voice": "elevenlabs"})[0] == 400
    assert ask("POST", "/api/pick", {"slug": "gold", "motion": ["kling"]})[0] == 400
    (folder / ui.CHOICES).write_text('{"voice": "--check"}')
    assert json.loads(ask("GET", "/api/state")[2])["videos"][0]["voice"] == ""


def test_a_finished_video_is_checked_copied_and_written_up(site, monkeypatch):
    ask, started, folder = site
    for action in ("check", "phone", "posting"):
        assert ask("POST", f"/api/{action}", {"slug": "gold"})[0] == 400  # no video yet

    final = folder / "final.mp4"
    final.write_bytes(b"x")
    report = ui.ready.Report(final, facts="1080x1920", problems=["Too quiet"], notes=[])
    monkeypatch.setattr(ui.ready, "check", lambda path: report)
    assert ask("POST", "/api/check", {"slug": "gold"})[0] == 200

    def shown():
        return json.loads(ask("GET", "/api/state")[2])["videos"][0]

    assert shown()["check"] == {"facts": "1080x1920", "problems": ["Too quiet"], "notes": []}
    ask("POST", "/api/phone", {"slug": "gold"})
    assert started[-1][1] == ["--phone-copy", str(folder)]
    ask("POST", "/api/posting", {"slug": "gold"})
    assert started[-1][1] == ["--posting-kit", str(folder)]

    copy = folder / "final_phone.mp4"
    copy.write_bytes(b"y")
    (folder / "posting.md").write_text("# Gold")
    os.utime(final, (1000, 1000))
    assert shown()["phone"].startswith("/files/gold/final_phone.mp4?")
    assert shown()["posting"] == "# Gold"
    assert shown()["check"] is None  # that look was at an older file
    os.utime(copy, (500, 500))
    assert shown()["phone"] is None  # made from an older video


def test_what_follows_a_command_counts_as_part_of_it():
    import threading

    job, go, ran = ui.Job(), threading.Event(), []

    def after():
        go.wait(10)
        ran.append(True)

    job.start("Help", ["--help"], then=after)
    job.process.wait(60)
    assert job.running() and job.state()["running"]
    with pytest.raises(ui.Problem):
        job.start("Another", ["--help"])
    go.set()
    for _ in range(200):
        if not job.running():
            break
        threading.Event().wait(0.05)
    assert ran == [True] and not job.state()["failed"]

    job.start("Fails", ["--no-such-flag"], then=lambda: ran.append(False))
    while job.running():
        threading.Event().wait(0.05)
    assert ran == [True] and job.state()["failed"]


def test_script_problems_show_before_anything_is_drawn(site):
    ask, _, folder = site
    words = "Gold rose in 1980. " + "It kept on going up and up. " * 8
    scene = Scene(id=1, narration=words, visual_prompt="v", motion_prompt="m")
    run.save_plan(VideoPlan(title="Gold", scenes=[scene]), folder)
    video = json.loads(ask("GET", "/api/state")[2])["videos"][0]
    assert any(a["scene"] == 1 and "one picture stays" in a["text"] for a in video["advice"])
    assert "--" not in json.dumps(video["advice"])  # flags are for the terminal
    assert video["facts"] == [{"scene": 1, "text": "Gold rose in 1980."}]
    assert video["seconds"] > 20


def test_covers_are_drawn_and_one_is_picked(site):
    ask, started, folder = site

    def shown():
        return json.loads(ask("GET", "/api/state")[2])["videos"][0]

    assert ask("POST", "/api/covers", {"slug": "gold", "words": " --out x"})[0] == 200
    assert started[-1][1] == ["--covers", str(folder), "--thumb-text=--out x"]
    assert ask("POST", "/api/use_cover", {"slug": "gold", "cover": 2})[0] == 400
    assert shown()["covers"] == [] and shown()["cover"] == 0

    Image.new("RGB", (72, 128)).save(folder / "assets" / "image_01_a.png")
    covers.make(folder)
    assert [url.split("?")[0] for url in shown()["covers"]] == [
        f"/files/gold/covers/cover_{n}.jpg" for n in (1, 2, 3)
    ]
    assert ask("POST", "/api/use_cover", {"slug": "gold", "cover": 2})[0] == 200
    assert shown()["cover"] == 2 and (folder / "thumbnail.jpg").is_file()
    assert ask("POST", "/api/use_cover", {"slug": "gold", "cover": 9})[0] == 400


def test_painted_look_reaches_the_command(site):
    ask, started, _ = site
    plain = {"script": "Gold rose.", "title": "", "aspect": "9:16", "finish": ""}
    assert ask("POST", "/api/draw", plain)[0] == 200
    assert "--finish" not in started[-1][1]

    painted = {"script": "Gold rose.", "title": "", "aspect": "9:16", "finish": "painted"}
    assert ask("POST", "/api/draw", painted)[0] == 200
    args = started[-1][1]
    assert args[args.index("--finish") + 1] == "painted"

    count = len(started)
    bad = {"script": "Gold rose.", "title": "", "aspect": "9:16", "finish": "--check"}
    assert ask("POST", "/api/draw", bad)[0] == 400 and len(started) == count
