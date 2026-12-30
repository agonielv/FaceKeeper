"""Shutdown owns its picker processes, file writer, and scan thread lifetimes."""

import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from PIL import Image

from facekeeper.app import App


def plan(app, root):
    Image.new("RGB", (64, 64), "blue").save(root / "照片.jpg")
    return app.call(
        "prepare",
        {
            "folder": str(root),
            "folderMode": True,
            "action": "rename",
            "nickname": "留颜",
            "digits": 2,
            "start": 1,
        },
    )["token"]


def test_close_invalidates_preview_and_prevents_new_work(tmp_path):
    app = App(tmp_path)
    token = plan(app, tmp_path)
    app.close()
    for name, data in [("commit", {"token": token}), ("pick", {"kind": "folder"})]:
        with pytest.raises(ValueError, match="关闭"):
            app.call(name, data)
    assert (tmp_path / "照片.jpg").exists()
    assert not (tmp_path / "留颜_01.jpg").exists()


@pytest.mark.parametrize("action", ["commit", "undo"])
def test_close_waits_for_file_operations(tmp_path, monkeypatch, action):
    app = App(tmp_path)
    token = plan(app, tmp_path)
    entered, release = threading.Event(), threading.Event()
    method = "apply" if action == "commit" else "undo"
    actual = getattr(app.files, method)

    def delayed(*args):
        entered.set()
        assert release.wait(5)
        return actual(*args)

    monkeypatch.setattr(app.files, method, delayed)
    if action == "undo":
        src, dst = tmp_path / "照片.jpg", tmp_path / "留颜_01.jpg"
        stat = src.stat()
        app.files.apply(str(src), str(dst), "rename", token, stat.st_size, stat.st_mtime_ns)
    app.call(action, {"token": token, "batch": token})
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            assert entered.wait(3)
            assert app.busy_files()
            closing = pool.submit(app.close)
            with pytest.raises(TimeoutError):
                closing.result(timeout=0.1)
        finally:
            release.set()
        closing.result(timeout=3)
    assert (tmp_path / ("照片.jpg" if action == "undo" else "留颜_01.jpg")).is_file()
    assert not app.busy_files()


def test_picker_child_is_reaped_on_close(tmp_path, monkeypatch):
    app = App(tmp_path)
    popen = subprocess.Popen
    started = threading.Event()
    children = []

    def start(cmd, *args, **kwargs):
        # Substitute a real long-lived process for a native dialog in headless CI.
        assert "--pick" in cmd
        child = popen([sys.executable, "-c", "import time; time.sleep(20)"])
        children.append(child)
        started.set()
        return child

    monkeypatch.setattr(subprocess, "Popen", start)
    with ThreadPoolExecutor(max_workers=1) as pool:
        selected = pool.submit(app.call, "pick", {"kind": "folder"})
        try:
            assert started.wait(3)
            app.close()
            assert children[0].returncode is not None
            assert selected.result(timeout=2) == ""
        finally:
            for child in children:
                child.kill()
                child.wait()


def test_close_pauses_unfinished_scan_before_reopen(tmp_path):
    # Confirm persistent state before reopening, which itself repairs interrupted tasks.
    import sqlite3
    from contextlib import closing

    app = App(tmp_path)
    for i in range(16):
        Image.new("RGB", (320, 320), "navy").save(tmp_path / f"图片{i}.png")
    ident = app.call(
        "create",
        {"roots": [str(tmp_path)], "excludes": [], "options": {"engine": "yunet"}},
    )
    app.close()
    with closing(sqlite3.connect(tmp_path / "library.sqlite")) as db:
        assert db.execute("SELECT state FROM tasks WHERE id=?", (ident,)).fetchone() == ("paused",)
    assert not app.tasks.threads


def test_stalled_model_download_cannot_block_exit(tmp_path, monkeypatch):
    app = App(tmp_path)
    entered, release = threading.Event(), threading.Event()

    def stalled_download():
        entered.set()
        release.wait(5)

    monkeypatch.setattr("facekeeper.detect.download_model", stalled_download)
    app.call("model", {"engine": "yunet", "download": True})
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            assert entered.wait(3)
            assert app.busy() and not app.busy_files()
            pool.submit(app.close).result(timeout=1)
            assert app._worker.daemon
        finally:
            release.set()
            app._worker.join(timeout=1)
