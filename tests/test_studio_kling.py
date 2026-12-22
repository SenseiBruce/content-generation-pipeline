"""Kling when things go wrong: busy, flaky network, interrupted runs, refusals."""

from pathlib import Path

import pytest
import requests

import make_video
from studio import kling, run, visuals
from studio.models import Scene, VideoPlan


class Reply:
    def __init__(self, payload=None, status=200, content=b""):
        self.payload, self.status_code, self.content = payload, status, content

    def json(self):
        if self.payload is None:
            raise ValueError("not JSON")
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class FakeKling:
    """Plays back scripted replies; ``None`` stands for a dropped connection."""

    def __init__(self, submits=(), polls=()):
        self.submits, self.polls = list(submits), list(polls)
        self.started: list[str] = []
        self.asked: list[str] = []
        self.slept: list[float] = []

    def post(self, url, **kwargs):
        reply = self.submits.pop(0) if self.submits else _started(f"t{len(self.started) + 1}")
        if reply is None:
            raise requests.ReadTimeout("no answer")
        if reply.payload["code"] == 0:
            self.started.append(reply.payload["data"]["id"])
        return reply

    def get(self, url, **kwargs):
        if not url.endswith("/tasks"):
            return Reply(content=b"\x01" * 4000)
        self.asked.append(kwargs["params"]["task_ids"])
        reply = self.polls.pop(0) if self.polls else _done()
        if reply is None:
            raise requests.ConnectionError("reset")
        return reply


def _started(task_id):
    return Reply({"code": 0, "data": {"id": task_id}})


def _error(code, status):
    return Reply({"code": code, "message": f"code {code}"}, status)


def _task(status, **extra):
    return Reply({"code": 0, "data": [{"status": status, **extra}]})


def _done():
    return _task("succeeded", outputs=[{"type": "image", "url": "https://k/x.png"}])


@pytest.fixture
def fake(monkeypatch):
    def install(**kwargs):
        server = FakeKling(**kwargs)
        monkeypatch.setenv("KLING_API_KEY", "k")
        monkeypatch.delenv("KLING_BUSY_WAIT", raising=False)
        monkeypatch.setattr("pipeline.http_client.post", server.post)
        monkeypatch.setattr("pipeline.http_client.get", server.get)
        monkeypatch.setattr("time.sleep", server.slept.append)
        return server

    return install


def _image(folder: Path) -> Path:
    return visuals.generate_image("a vault", 1, "9:16", folder, "kling")


def test_busy_waits_for_a_slot(fake, tmp_path):
    server = fake(submits=[_error(1303, 429), _error(5001, 503)])
    assert _image(tmp_path).stat().st_size == 4000
    assert server.started == ["t1"]
    assert server.slept[:2] == [10.0, 15.0]


def test_busy_wait_has_a_limit(fake, tmp_path, monkeypatch):
    server = fake(submits=[_error(1303, 429)] * 5)
    monkeypatch.setenv("KLING_BUSY_WAIT", "5")
    with pytest.raises(kling.KlingError):
        kling.submit("image-generation/kling-3.0", {})
    assert server.slept == []


@pytest.mark.parametrize("code, status", [(1102, 429), (1002, 401), (1301, 400)])
def test_refusals_are_not_repeated(fake, tmp_path, code, status):
    server = fake(submits=[_error(code, status)] * 3)
    with pytest.raises(RuntimeError, match=str(code)):
        _image(tmp_path)
    assert len(server.submits) == 2  # asked once


def test_dropped_status_checks_keep_the_task(fake, tmp_path):
    server = fake(polls=[None, Reply(None, 502), _task("processing"), _done()])
    _image(tmp_path)
    assert server.started == ["t1"] and server.asked == ["t1"] * 4
    assert not list(tmp_path.glob("*.task"))


def test_interrupted_task_is_picked_up_not_paid_again(fake, tmp_path, monkeypatch):
    server = fake()

    def stop(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(kling, "wait", stop)
    with pytest.raises(KeyboardInterrupt):
        _image(tmp_path)
    assert [p.read_text() for p in tmp_path.glob("*.task")] == ["t1"]
    monkeypatch.undo()
    server2 = fake()
    assert _image(tmp_path).exists()
    assert server.started == ["t1"] and server2.started == [] and server2.asked == ["t1"]
    assert not list(tmp_path.glob("*.task"))


@pytest.mark.parametrize("stale", [_error(1203, 404), _task("failed", message="x")])
def test_a_task_that_is_gone_or_failed_is_started_again(fake, tmp_path, monkeypatch, stale):
    monkeypatch.setattr(kling, "MAX_HICCUPS", 0)
    server = fake(polls=[stale])
    (tmp_path / "x.png.task").write_text("old")
    kling.generate_image("a vault", "9:16", tmp_path / "x.png")
    assert server.asked == ["old", "t1"] and server.started == ["t1"]


def test_failed_scenes_are_named_with_the_reason(fake, tmp_path, monkeypatch):
    fake(submits=[_error(1102, 429)])

    def free(prompt, aspect, out):
        out.write_bytes(b"\x02" * 4000)

    monkeypatch.setitem(visuals.IMAGE_PROVIDERS, "pollinations", free)
    plan = VideoPlan(title="Gold", scenes=[Scene(id=7, narration="Gold hit a record.")])
    path, used, why = run._make_image(plan, 0, tmp_path, "kling")
    assert path.exists() and used == "pollinations" and "1102" in why
    text = make_video.describe_stand_ins(
        [{"scene": 7, "stage": "image", "wanted": "kling", "used": used, "reason": why}],
        tmp_path / "plan.json",
    )
    assert "scene 7 image: pollinations instead of kling" in text and "1102" in text
    assert f"--from-plan {tmp_path / 'plan.json'}" in text
