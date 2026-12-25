"""The studio in a browser: paste a script, look at the pictures, make the video.

    python3 make_video.py --ui
    python3 make_video.py --ui --music tracks/ --sfx effects/

A small local server (standard library only) around the same commands as the
terminal. Each button runs ``make_video.py`` as its own process, one at a time,
so everything it does can also be done, or picked up again, from the terminal.

It listens on this computer only, and because its buttons spend money it answers
only its own page: requests need the page's token and a local ``Host``.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urlsplit

from studio import (
    captions,
    characters,
    covers,
    kokoro,
    layers,
    own_picture,
    phone_copy,
    posting,
    ready,
    redo,
    run,
    script_check,
)
from studio.media import MediaError
from studio.models import Scene, VideoPlan, slugify

ROOT = Path(__file__).resolve().parent.parent
PAGE = Path(__file__).with_name("ui.html")
ASPECTS = ("9:16", "16:9", "1:1")
FINISHES = ("", "painted")
SERVED = {".png", ".jpg", ".jpeg", ".mp4"}
MAX_BODY = 1_000_000
CHOICES = "page.json"  # what was picked on the page for this video
# Only free ones: a paid service is chosen in .env, not with a stray click.
VOICES = {"": "As in your settings", "kokoro": "Storyteller, free on this computer"}
MOTIONS = {
    "": "As in your settings",
    "layers": "3D look, free on this computer",
    "kenburns": "Slow zoom, free",
}
MAX_PICTURE = 40_000_000  # an uploaded photo; everything else stays under MAX_BODY


class Problem(Exception):
    """Something to tell the person at the page."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class Job:
    """The one ``make_video.py`` run in progress, or the last one that finished."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process: Optional[subprocess.Popen[str]] = None
        self.label = ""
        self.stopping = False
        self.finishing = False  # the command is done, what follows it is not
        self.log: Deque[str] = deque(maxlen=200)

    def running(self) -> bool:
        return self.finishing or (self.process is not None and self.process.poll() is None)

    def start(self, label: str, args: List[str], then: Optional[Callable[[], None]] = None) -> None:
        with self.lock:
            if self.running():
                raise Problem("Something is still being made. Wait for it, or stop it first.", 409)
            self.label, self.stopping = label, False
            self.log.clear()
            self.process = subprocess.Popen(
                [sys.executable, "-u", str(ROOT / "make_video.py"), *args],
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.finishing = then is not None
            threading.Thread(target=self._read, args=(self.process, then), daemon=True).start()

    def _read(self, process: subprocess.Popen[str], then: Optional[Callable[[], None]]) -> None:
        assert process.stdout is not None
        try:
            for line in process.stdout:
                if line.strip():
                    self.log.append(line.rstrip())
            if process.wait() == 0 and then:
                then()
        finally:
            self.finishing = False

    def stop(self) -> None:
        """Ctrl-C: scenes already paid for are finished and kept, the rest never start."""
        if self.process is not None and self.process.poll() is None:
            self.stopping = True
            self.process.send_signal(signal.SIGINT)

    def state(self) -> Dict[str, Any]:
        code = self.process.poll() if self.process else None
        return {
            "label": self.label,
            "running": self.running(),
            "stopping": self.stopping and self.running(),
            "stopped": self.stopping and not self.running() and bool(code),
            "failed": bool(code) and not self.stopping,
            "log": list(self.log)[-40:],
        }


class Studio:
    def __init__(self, out: Path, sound: Optional[List[str]] = None):
        self.out = out.resolve()
        self.sound = sound or []  # music and effects flags for every video it renders
        self.job = Job()
        # The last look at each finished video, with the file time it was true for.
        self.checked: Dict[str, Tuple[int, Dict[str, Any]]] = {}

    # ── What the page shows ──────────────────────────────────────────────

    def folder(self, slug: str) -> Path:
        """A video's folder. Only names that are really there, so no path tricks."""
        if slugify(slug, 200) != slug or not (self.out / slug / "plan.json").is_file():
            raise Problem("There is no such video.", 404)
        return self.out / slug

    def videos(self) -> List[Dict[str, Any]]:
        plans = self.out.glob("*/plan.json") if self.out.is_dir() else []
        newest = sorted(plans, key=lambda p: p.stat().st_mtime_ns, reverse=True)
        return [v for v in (self.video(p.parent) for p in newest[:30]) if v]

    def video(self, folder: Path) -> Optional[Dict[str, Any]]:
        try:
            plan = VideoPlan.model_validate_json((folder / "plan.json").read_text("utf-8"))
        except (OSError, ValueError):
            return None
        try:
            used = redo.files_in_use(folder)
        except (OSError, ValueError):
            used = {}  # nothing made yet
        pictures = {
            s.id: self.url(folder / "assets" / _picture_name(s, used.get(s.id, {})))
            for s in plan.scenes
        }
        picked = self.picked(folder)
        estimate = run.estimate_cost(plan, _options(picked))
        drawn = all(pictures.values())
        images = estimate["by_stage"].get("images", 0.0)
        return {
            "slug": folder.name,
            "title": plan.title,
            "aspect": plan.aspect_ratio,
            "video_cost": round(estimate["full_render"] - (images if drawn else 0.0), 2),
            "unpriced": estimate["unpriced"],
            "drawn": drawn,
            "caption_look": captions.pick_look(plan.caption_look).name,
            "final": self.url(folder / "final.mp4"),
            "sample": self.url(folder / "sample" / "final.mp4"),
            "seconds": round(script_check.estimate_seconds(plan)),
            "advice": [{"scene": f.scene, "text": f.message} for f in script_check.review(plan)],
            "facts": [{"scene": n, "text": line} for n, line in script_check.claims(plan)],
            "voice": picked["voice"],
            "motion": picked["motion"],
            "check": self.last_check(folder),
            "phone": self.newer(folder, f"final{phone_copy.SUFFIX}.mp4"),
            "posting": _text(folder / posting.FILE_NAME),
            "covers": self.covers(folder),
            "cover": covers.showing(folder),
            "scenes": [
                {
                    "id": s.id,
                    "narration": s.narration,
                    "visual_prompt": s.visual_prompt,
                    "image": pictures[s.id],
                    "own": bool(s.own_picture),
                }
                for s in plan.scenes
            ],
        }

    def covers(self, folder: Path) -> List[str]:
        made = [self.url(folder / covers.FOLDER / f"cover_{n}.jpg") for n in (1, 2, 3)]
        return [url for url in made if url] if all(made) else []

    def url(self, path: Path) -> Optional[str]:
        if not path.is_file():
            return None
        # The file's time makes the browser fetch a new take instead of its cached one.
        return f"/files/{quote(path.relative_to(self.out).as_posix())}?{path.stat().st_mtime_ns}"

    def newer(self, folder: Path, name: str) -> Optional[str]:
        """A file made from ``final.mp4``, unless the video has changed since."""
        final, made = folder / "final.mp4", folder / name
        if not (final.is_file() and made.is_file()):
            return None
        return self.url(made) if made.stat().st_mtime_ns >= final.stat().st_mtime_ns else None

    def picked(self, folder: Path) -> Dict[str, str]:
        """The voice and motion picked for this video; "" follows ``.env``."""
        try:
            saved = json.loads((folder / CHOICES).read_text("utf-8"))
        except (OSError, ValueError):
            saved = {}
        saved = saved if isinstance(saved, dict) else {}
        voice, motion = str(saved.get("voice", "")), str(saved.get("motion", ""))
        return {
            "voice": voice if voice in VOICES else "",
            "motion": motion if motion in MOTIONS else "",
        }

    def last_check(self, folder: Path) -> Optional[Dict[str, Any]]:
        final = folder / "final.mp4"
        when, found = self.checked.get(folder.name, (0, None))
        return found if final.is_file() and final.stat().st_mtime_ns == when else None

    def check(self, folder: Path) -> None:
        """Watch the finished video for faults, and remember what was found."""
        final = folder / "final.mp4"
        if not final.is_file():
            return
        when = final.stat().st_mtime_ns
        try:
            report = ready.check(final)
            found = {
                "facts": report.facts,
                "problems": report.problems,
                "notes": report.notes,
            }
        except (MediaError, OSError) as exc:
            found = {"facts": "", "problems": [str(exc)], "notes": []}
        self.checked[folder.name] = (when, found)

    def check_after(self, folder: Path) -> None:
        """The same look, as the last step of making a video."""
        self.job.log.append("Watching the finished video for faults...")
        self.check(folder)
        found = self.last_check(folder)
        if found:
            bad = len(found["problems"])
            self.job.log.append(f"To fix before posting: {bad}" if bad else "Ready to post")

    def file(self, relative: str) -> Path:
        path = (self.out / relative).resolve()
        if not path.is_relative_to(self.out) or path.suffix.lower() not in SERVED:
            raise Problem("Not found", 404)
        if not path.is_file():
            raise Problem("Not found", 404)
        return path

    # ── What its buttons do ──────────────────────────────────────────────

    def act(self, action: str, body: Dict[str, Any]) -> None:
        if action == "stop":
            self.job.stop()
        elif action == "draw":
            self.draw(body)
        elif action == "look":
            self.look(self.folder(str(body.get("slug", ""))), str(body.get("look", "")))
        elif action == "pick":
            self.pick(self.folder(str(body.get("slug", ""))), body)
        elif action == "covers":
            folder = self.folder(str(body.get("slug", "")))
            words = str(body.get("words", "")).strip()
            self.job.start(
                "Drawing three covers",
                ["--covers", str(folder), *([f"--thumb-text={words}"] if words else [])],
            )
        elif action == "use_cover":
            if self.job.running():
                raise Problem("Something is still being made. Wait for it, or stop it first.", 409)
            try:
                covers.use(self.folder(str(body.get("slug", ""))), _whole(body.get("cover")))
            except (MediaError, OSError) as exc:
                raise Problem(str(exc)) from exc
        elif action in ("check", "phone", "posting"):
            self.finish(action, self.folder(str(body.get("slug", ""))))
        elif action in ("redo", "reword", "ai_picture", "pictures", "sample", "render"):
            folder = self.folder(str(body.get("slug", "")))
            plan = ["--from-plan", str(folder / "plan.json")]
            if action == "sample":
                self.job.start(
                    "Making a sample of the first scene",
                    [*plan, "--sample", "1", *self.flags(folder), *self.sound],
                )
            elif action == "render":
                self.job.start(
                    "Making the video",
                    [*plan, *self.flags(folder), *self.sound],
                    then=lambda: self.check_after(folder),
                )
            elif action == "pictures":
                self.job.start("Drawing the missing pictures", [*plan, "--storyboard"])
            else:
                scene = _whole(body.get("scene"))
                if action in ("reword", "ai_picture"):
                    prompt = str(body.get("visual_prompt", "")) if action == "reword" else None
                    self.use_ai_picture(folder, scene, prompt)
                    self.job.start(f"Drawing scene {scene}", [*plan, "--storyboard"])
                else:
                    self.job.start(
                        f"Drawing scene {scene} again",
                        [*plan, "--storyboard", "--redo", str(scene)],
                    )
        else:
            raise Problem("Not found", 404)

    def flags(self, folder: Path) -> List[str]:
        picked = self.picked(folder)
        voice = ["--tts", picked["voice"]] if picked["voice"] else []
        if voice and os.getenv("STUDIO_TTS", "auto") != picked["voice"]:
            voice.append("--voice=")  # STUDIO_VOICE names a voice of the other service
        return voice + (["--animate", picked["motion"]] if picked["motion"] else [])

    def pick(self, folder: Path, body: Dict[str, Any]) -> None:
        """Remember a voice or a motion for this video. Nothing is made until it is asked for."""
        picked = self.picked(folder)
        for key, known in (("voice", VOICES), ("motion", MOTIONS)):
            if key in body:
                if not isinstance(body[key], str) or body[key] not in known:
                    raise Problem(f"There is no such {key}.")
                picked[key] = body[key]
        (folder / CHOICES).write_text(json.dumps(picked), encoding="utf-8")

    def finish(self, action: str, folder: Path) -> None:
        """What a finished video needs before it goes up."""
        if not (folder / "final.mp4").is_file():
            raise Problem("Make the video first.")
        if self.job.running():
            raise Problem("Something is still being made. Wait for it, or stop it first.", 409)
        if action == "check":
            self.check(folder)
        elif action == "phone":
            self.job.start("Making a small copy", ["--phone-copy", str(folder)])
        else:
            self.job.start("Writing titles and captions", ["--posting-kit", str(folder)])

    def draw(self, body: Dict[str, Any]) -> None:
        script = str(body.get("script", "")).strip()
        title = " ".join(str(body.get("title", "")).split())
        aspect = str(body.get("aspect", ""))
        finish = str(body.get("finish", ""))
        if not script:
            raise Problem("Paste a script first.")
        if aspect not in ASPECTS:
            raise Problem("Pick a shape for the video.")
        if finish not in FINISHES:
            raise Problem("Pick a finish for the video.")
        if self.job.running():
            raise Problem("Something is still being made. Wait for it, or stop it first.", 409)
        scripts = self.out / ".scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        saved = scripts / f"{slugify(title or script[:60])}.txt"
        saved.write_text(script + "\n", encoding="utf-8")
        only_plan = body.get("plan_only") is True
        what = "--plan-only" if only_plan else "--storyboard"
        args = [str(saved), what, "--aspect", aspect, "--out", str(self.out)]
        if finish:
            args += ["--finish", finish]
        if title:
            args.append(f"--title={title}")
        self.job.start("Laying out the scenes" if only_plan else "Drawing the pictures", args)

    def look(self, folder: Path, look: str) -> None:
        """Remember a caption look; a finished video gets it now, which costs nothing."""
        if look not in captions.LOOKS:
            raise Problem("There is no such caption look.")
        if any((folder / film).is_file() for film in ("final.mp4", "sample/final.mp4")):
            args = ["--recaption", str(folder), "--caption-look", look]
            self.job.start("Changing the captions", args, then=lambda: self.check_after(folder))
            return
        if self.job.running():
            raise Problem("Something is still being made. Wait for it, or stop it first.", 409)
        plan = VideoPlan.model_validate_json((folder / "plan.json").read_text("utf-8"))
        plan.caption_look = look
        run.save_plan(plan, folder)

    def plan_to_edit(self, folder: Path, scene: int) -> Tuple[VideoPlan, Scene]:
        if self.job.running():
            raise Problem("Something is still being made. Wait for it, or stop it first.", 409)
        plan = VideoPlan.model_validate_json((folder / "plan.json").read_text("utf-8"))
        match = [s for s in plan.scenes if s.id == scene]
        if not match:
            raise Problem("There is no such scene.", 404)
        return plan, match[0]

    def use_ai_picture(self, folder: Path, scene: int, prompt: Optional[str] = None) -> None:
        """An AI picture for a scene, with a new description if one is given."""
        words = None if prompt is None else " ".join(prompt.split())
        if words == "":
            raise Problem("Say what the picture should show.")
        plan, chosen = self.plan_to_edit(folder, scene)
        chosen.own_picture = ""
        if characters.instead_of_picture(chosen):
            chosen.stage = None  # their set would hide the picture that was asked for
        chosen.visual_prompt = words or chosen.visual_prompt
        run.save_plan(plan, folder)

    def upload(self, where: str, data: bytes) -> None:
        """Use an uploaded picture for ``<video>/<scene>``. Nothing is drawn or paid for."""
        slug, _, scene = where.partition("/")
        folder = self.folder(slug)
        plan, chosen = self.plan_to_edit(folder, _whole(int(scene) if scene.isdecimal() else None))
        try:
            own_picture.attach(plan, chosen.id, data, folder / "assets")
        except own_picture.PictureError as exc:
            text = str(exc)
            raise Problem(text[0].upper() + text[1:] + ".") from exc
        run.save_plan(plan, folder)


def _picture_name(scene: Scene, used: Dict[str, str]) -> str:
    """The file a scene shows now: yours, else the last one drawn, else none ("-")."""
    if scene.own_picture:
        return Path(scene.own_picture).name
    drawn = used.get("image") or "-"
    return "-" if drawn.startswith(own_picture.PREFIX) else drawn


def _text(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None


def _options(picked: Dict[str, str]) -> run.Options:
    """The providers the commands will use, from the page or ``.env``, so the prices match."""
    return run.Options(
        tts=picked["voice"] or os.getenv("STUDIO_TTS", "auto"),
        images=os.getenv("STUDIO_IMAGES", "auto"),
        animate=picked["motion"] or os.getenv("STUDIO_ANIMATE", "auto"),
    )


def _choices(known: Dict[str, str]) -> List[Dict[str, str]]:
    missing = {
        name
        for name, tool in (("kokoro", kokoro), ("layers", layers))
        if name in known and not tool.installed()
    }
    return [
        {"name": name, "label": label + (" (not installed yet)" if name in missing else "")}
        for name, label in known.items()
    ]


def _whole(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise Problem("There is no such scene.", 404)
    return value


def make_handler(studio: Studio, token: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def handle_safely(self, work: Any) -> None:
            try:
                # A web page elsewhere can point its own name at 127.0.0.1; it can't fake Host.
                host = self.headers.get("Host", "").rsplit(":", 1)[0]
                if host not in ("127.0.0.1", "localhost"):
                    raise Problem("Open this page on 127.0.0.1", 403)
                work()
            except Problem as exc:
                self.close_connection = True  # the body may not have been read
                self.send_json({"error": str(exc)}, exc.status)
            except (
                ValueError,
                captions.LookError,
            ) as exc:  # a wrong setting in .env, such as an unknown provider
                self.close_connection = True
                self.send_json({"error": str(exc)}, 500)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

        def do_GET(self) -> None:
            self.handle_safely(self.get)

        def do_POST(self) -> None:
            self.handle_safely(self.post)

        def get(self) -> None:
            path = urlsplit(self.path).path
            if path == "/":
                page = PAGE.read_text(encoding="utf-8").replace("__TOKEN__", token)
                page = page.replace("__MAX_PICTURE__", str(MAX_PICTURE))
                self.send_body(page.encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/api/state":
                self.check_token()
                looks = [{"name": k.name, "label": k.label} for k in captions.LOOKS.values()]
                state = {"job": studio.job.state(), "videos": studio.videos(), "looks": looks}
                state |= {"voices": _choices(VOICES), "motions": _choices(MOTIONS)}
                self.send_json(state)
            elif path.startswith("/files/"):
                self.send_file(studio.file(unquote(path[len("/files/") :])))
            else:
                raise Problem("Not found", 404)

        def post(self) -> None:
            length = self.headers.get("Content-Length", "")
            path = urlsplit(self.path).path
            if path.startswith("/api/picture/"):
                self.check_token()  # before a large body is read
                if not length.isdigit() or int(length) > MAX_PICTURE:
                    raise Problem(f"That picture is too big (over {MAX_PICTURE // 10**6} MB).", 413)
                where = unquote(path[len("/api/picture/") :])
                studio.upload(where, self.rfile.read(int(length)))
                self.send_json({"job": studio.job.state()})
                return
            if not length.isdigit() or int(length) > MAX_BODY:
                self.close_connection = True
                raise Problem("That is too long.", 413)
            raw = self.rfile.read(int(length))
            self.check_token()
            if not path.startswith("/api/"):
                raise Problem("Not found", 404)
            try:
                body = json.loads(raw or b"{}")
            except ValueError as exc:
                raise Problem("Bad request") from exc
            if not isinstance(body, dict):
                raise Problem("Bad request")
            studio.act(path[len("/api/") :], body)
            self.send_json({"job": studio.job.state()})

        def check_token(self) -> None:
            if not secrets.compare_digest(self.headers.get("X-Studio-Token", ""), token):
                raise Problem("Reload the page.", 403)

        def send_json(self, data: Dict[str, Any], status: int = 200) -> None:
            self.send_body(json.dumps(data).encode("utf-8"), "application/json", status)

        def send_body(self, body: bytes, kind: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def send_file(self, path: Path) -> None:
            """The file, or the part a video player asks for so that seeking works."""
            size = path.stat().st_size
            start, end, status = 0, size - 1, 200
            asked = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if asked and any(asked.groups()):
                first, last = asked.groups()
                if first:
                    start, end = int(first), min(int(last or end), end)
                else:
                    start = max(size - int(last), 0)
                if start > end:
                    raise Problem("Bad range", 416)
                status = 206
            self.send_response(status)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "video/mp4")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("X-Content-Type-Options", "nosniff")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            with path.open("rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0 and (chunk := fh.read(min(left, 1 << 16))):
                    self.wfile.write(chunk)
                    left -= len(chunk)

    return Handler


def serve(
    out: Path, port: int = 8765, open_browser: bool = True, sound: Optional[List[str]] = None
) -> int:
    studio = Studio(out, sound)
    handler = make_handler(studio, secrets.token_urlsafe(24))
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    except OSError as exc:
        print(f"error: port {port} is taken ({exc}); try --port {port + 1}", file=sys.stderr)
        return 1
    server.daemon_threads = True
    address = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"Studio: {address}  (Ctrl-C here closes it)")
    if open_browser and not os.getenv("SSH_CONNECTION"):
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        if studio.job.running() and studio.job.process is not None:
            # Ctrl-C in a terminal reaches the running job too; let it finish cleanly.
            print("\nWaiting for the scenes in progress...")
            studio.job.process.wait()
    finally:
        server.server_close()
    return 0
