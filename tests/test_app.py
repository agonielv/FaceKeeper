"""Exercise the actual desktop HTTP boundary with real photos and a private library."""

import json
import time
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
from threading import Thread

import pytest
from PIL import Image

from facekeeper.app import App
from facekeeper.server import Handler, Server


@pytest.mark.parametrize("fail_on", [1, 2])
def test_disconnected_window_does_not_trigger_second_response(fail_on):
    handler = object.__new__(Handler)
    handler.request_version = "HTTP/1.1"
    handler.requestline = "POST /detach HTTP/1.1"
    handler.close_connection = False
    writes = []

    class ClosingSocket:
        def write(self, data):
            writes.append(data)
            if len(writes) == fail_on:
                raise BrokenPipeError

    handler.wfile = ClosingSocket()
    handler.reply(True)
    assert handler.close_connection and len(writes) == fail_on


@pytest.fixture
def server(tmp_path):
    app = App(tmp_path / "library")
    with Server(app) as http:
        worker = Thread(target=http.serve_forever, args=(0.02,))
        worker.start()
        try:
            yield http
        finally:
            http.shutdown()
            worker.join()
            app.tasks.close()
            app.files.close()


def request(server, path, data=None, status=200, **overrides):
    headers = {"Origin": "http://" + server.host, "X-Session": server.token}
    conn = HTTPConnection(server.host, timeout=10)
    try:
        body = json.dumps(data) if data is not None else None
        conn.request("POST" if body else "GET", "/" + path, body, headers | overrides)
        response = conn.getresponse()
        payload = response.read()
        assert response.status == status, payload[:300]
        return json.loads(payload) if body else payload
    finally:
        conn.close()


def wait(server, scanning=False):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        state = request(server, "list", {})[0] if scanning else request(server, "operation", {})
        if state["state"] == "done":
            return state
        assert state["state"] in ("running", "indexing"), state
        time.sleep(0.03)
    pytest.fail("Background operation timed out")


def test_api_rejects_foreign_origin_host_and_missing_token(server):
    for headers in ({"Origin": "https://example.org"}, {"Host": "example.org"}, {"X-Session": ""}):
        request(server, "list", {}, 403, **headers)


def test_scan_preview_rename_move_and_undo(server, tmp_path):
    root = tmp_path / "写真"
    folder = root / "昵称"
    folder.mkdir(parents=True)
    output = tmp_path / "output"
    output.mkdir()
    portrait = folder / "原图.png"
    original = (Path(__file__).parent / "fixtures" / "astronaut.png").read_bytes()
    portrait.write_bytes(original)
    blank = folder / "无脸.jpg"
    Image.new("RGB", (400, 400), "gray").save(blank)
    jpg = blank.read_bytes()
    bad = folder / "坏图.jpg"
    bad.write_bytes(b"corrupt")
    task = request(
        server,
        "create",
        {"roots": [str(root)], "excludes": [], "options": {"mode": "quick", "engine": "yunet"}},
    )
    state = wait(server, scanning=True)
    assert (state["face"], state["none"], state["error"]) == (1, 1, 1)
    face = request(server, "items", {"task": task, "status": "face", "page": 1})["items"][0]
    assert face["boxes"]
    ident = face["id"]
    request(server, f"wrong/full/{ident}", status=404)
    for kind, width in [("thumb", 380), ("full", 512)]:
        data = request(server, f"{server.token}/{kind}/{ident}")
        with Image.open(BytesIO(data)) as preview:
            preview.load()
            assert preview.width == width

    request(server, "prepare", {"action": "move", "task": task, "dest": str(folder)}, 400)
    cases = [
        (
            {"action": "rename", "nickname": "", "start": 1, "digits": 4},
            portrait,
            folder / "昵称_0001.png",
            original,
        ),
        ({"action": "move", "dest": str(output)}, blank, output / blank.relative_to(tmp_path), jpg),
    ]
    for params, src, dst, contents in cases:
        plan = request(server, "prepare", {"task": task, **params})
        assert plan["count"] == 1 and not dst.exists() and src.exists()
        request(server, "commit", {"token": plan["token"]})
        assert wait(server)["done"] == 1
        assert not src.exists() and dst.read_bytes() == contents
        request(server, "commit", {"token": plan["token"]}, 400)
        batch = request(server, "history", {})[0]
        assert batch["remaining"] == 1
        request(server, "undo", {"batch": batch["batch"]})
        assert wait(server)["done"] == 1
        assert src.read_bytes() == contents and not dst.exists()
        assert bad.read_bytes() == b"corrupt"

    portrait.write_bytes(b"changed")
    request(server, f"{server.token}/full/{ident}", status=404)


def test_folder_numbering_skips_post_preview_changes(server, tmp_path):
    folder = tmp_path / "小白"
    folder.mkdir()
    first, last = folder / "2.png", folder / "10.png"
    for path in (first, last):
        Image.new("RGB", (24, 24), "blue").save(path)
    original = first.read_bytes()
    plan = request(
        server,
        "prepare",
        {
            "action": "rename",
            "folderMode": True,
            "folder": str(folder),
            "nickname": "新昵称",
            "start": 7,
            "digits": 3,
        },
    )
    assert plan["count"] == 2
    last.write_bytes(b"replaced after preview")
    request(server, "commit", {"token": plan["token"]})
    result = wait(server)
    assert (result["done"], result["failed"]) == (1, 1)
    assert (folder / "新昵称_007.png").read_bytes() == original
    assert not (folder / "新昵称_008.png").exists()
    assert last.read_bytes() == b"replaced after preview"


def test_launch_url_works_without_fragment_and_requires_private_path(server):
    from urllib.parse import urlsplit

    url = urlsplit(server.url)
    assert not url.fragment
    document = request(server, url.path[1:])
    assert b'<script nonce="' in document and b"function init()" in document
    assert b'id="startup"' in document
    assert "启动链接无效".encode() in request(server, "", status=403)
    assert b"function init()" not in request(server, "open-invalid", status=403)


def test_models_does_not_probe_graphics_driver_on_start(server, monkeypatch):
    def unexpected_probe():
        pytest.fail("OpenCL must be probed only during inference")

    monkeypatch.setattr("facekeeper.detect._gpu", unexpected_probe)
    assert request(server, "models", {})["yunet"]["ready"]
