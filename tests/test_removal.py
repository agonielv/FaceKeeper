"""Removing scan records must never mutate photos or break file operation undo."""

import time
from threading import Event

import pytest
from PIL import Image

from facekeeper.app import App


@pytest.fixture
def app(tmp_path):
    service = App(tmp_path / "library")
    try:
        yield service
    finally:
        service.close()


def finish(app, task=None):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if task is None:
            state = app.call("operation", {})
        else:
            state = next(t for t in app.call("list", {}) if t["id"] == task)
        if state["state"] == "done":
            return state
        assert state["state"] in ("running", "indexing"), state
        time.sleep(0.02)
    pytest.fail("Operation timed out")


def test_delete_preserves_photos_cache_and_undo_and_rejects_old_ids(app, tmp_path):
    folder = tmp_path / "写真"
    folder.mkdir()
    image = folder / "空白.jpg"
    Image.new("RGB", (160, 120), "green").save(image)
    original = image.read_bytes()
    output = tmp_path / "output"
    output.mkdir()
    params = {"roots": [str(folder)], "excludes": [], "options": {"engine": "yunet", "mode": "quick"}}
    task = app.call("create", params)
    assert finish(app, task)["none"] == 1
    old_photo = app.tasks.items(task)["items"][0]["id"]
    batch = app.call("prepare", {"task": task, "action": "copy", "dest": str(output)})
    app.call("commit", {"token": batch["token"]})
    assert finish(app)["done"] == 1
    duplicate = output / folder.name / image.name
    plan = app.call("prepare", {"task": task, "action": "move", "dest": str(output)})

    assert app.call("deleteTask", {"task": task}) == {"removed": 1}
    assert app.call("list", {}) == []
    assert app.tasks.items(task)["total"] == 0
    assert image.read_bytes() == duplicate.read_bytes() == original
    with pytest.raises(ValueError):
        app.call("commit", {"token": plan["token"]})

    app.close()
    reopened = App(app.home)
    try:
        job = reopened.call("create", params)
        assert job > task and finish(reopened, job)["cached"] == 1
        assert reopened.tasks.items(job)["items"][0]["id"] > old_photo
        with pytest.raises(ValueError):
            reopened.tasks.get(old_photo)
        with pytest.raises(ValueError):
            reopened.call("deleteTask", {"task": task})
        assert reopened.call("history", {})[0]["remaining"] == 1
        reopened.call("undo", {"batch": batch["token"]})
        assert finish(reopened)["done"] == 1
        assert not duplicate.exists() and image.read_bytes() == original
    finally:
        reopened.close()


def test_clear_removes_only_finished_and_stopped_rows(app):
    states = ["done", "stopped", "error", "paused", "running", "indexing"]
    with app.tasks._db() as db:
        for i, state in enumerate(states, start=1):
            db.execute(
                "INSERT INTO tasks(id,state,roots,excludes,options) VALUES(?,?,'[]','[]','{}')",
                (i, state),
            )
            db.execute("INSERT INTO photos(task,path) VALUES(?,?)", (i, str(i)))
    for task in (None, True, 5, 6):
        with pytest.raises(ValueError):
            app.call("deleteTask", {"task": task})
    assert app.call("clearHistory", {}) == {"removed": 3}
    assert app.call("clearHistory", {}) == {"removed": 0}
    assert [t["state"] for t in app.tasks.list()] == ["indexing", "running", "paused"]
    with app.tasks._db() as db:
        assert [r[0] for r in db.execute("SELECT task FROM photos ORDER BY task")] == [4, 5, 6]


def test_pause_and_remove_during_inference_cannot_revive_old_task(app, tmp_path, monkeypatch):
    from facekeeper import detect

    entered, release = Event(), Event()
    real_detect = detect.detect

    def delayed(*args, **kwargs):
        entered.set()
        release.wait(10)
        return real_detect(*args, **kwargs)

    monkeypatch.setattr(detect, "detect", delayed)
    Image.new("RGB", (200, 200)).save(tmp_path / "photo.jpg")
    task = app.call("create", {"roots": [str(tmp_path)], "excludes": [], "options": {}})
    try:
        assert entered.wait(10)
        assert app.call("clearHistory", {}) == {"removed": 0}
        with pytest.raises(ValueError):
            app.call("deleteTask", {"task": task})
        app.call("control", {"task": task, "action": "pause"})
        assert app.call("deleteTask", {"task": task}) == {"removed": 1}
    finally:
        release.set()
    app.tasks.close()
    assert not app.tasks.list()
    with app.tasks._db() as db:
        assert db.execute("SELECT COUNT(*) FROM photos").fetchone()[0] == 0


def test_legacy_library_clear_then_rescan_uses_fresh_identifiers(app, tmp_path):
    # Old releases only used INTEGER PRIMARY KEY and reused deleted row numbers.
    app.close()
    with app.tasks._db() as db:
        db.execute("DROP TABLE scan_ids")
        db.execute(
            "INSERT INTO tasks(id,state,roots,excludes,options) VALUES(99,'done','[]','[]','{}')"
        )
        db.execute("INSERT INTO photos(id,task,path) VALUES(313,99,'old.png')")
    reopened = App(app.home)
    try:
        assert reopened.call("clearHistory", {}) == {"removed": 1}
        Image.new("RGB", (180, 160), "navy").save(tmp_path / "new.png")
        job = reopened.call(
            "create", {"roots": [str(tmp_path)], "excludes": [], "options": {"mode": "quick"}}
        )
        assert job > 99
        assert finish(reopened, job)["processed"] == 1
        assert reopened.tasks.items(job)["items"][0]["id"] > 313
    finally:
        reopened.close()
