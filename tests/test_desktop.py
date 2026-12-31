"""Exercise private window messages even on non-Windows test runners."""

import json
import queue
import threading

import pytest

from facekeeper.app import App
from facekeeper.desktop import serve_window


@pytest.fixture
def bridge(tmp_path):
    app = App(tmp_path)
    requests = queue.Queue()
    responses = queue.Queue()

    class Output:
        def write(self, data):
            for line in data.splitlines():
                responses.put(line)

        def flush(self):
            pass

    def request(ident, name, **data):
        message = {"id": ident, "name": name, "data": data}
        requests.put(json.dumps(message, ensure_ascii=False).encode("utf8") + b"\r\n")

    worker = threading.Thread(target=serve_window, args=(app, iter(requests.get, None), Output()))
    worker.start()
    try:
        yield app, request, lambda: responses.get(timeout=5)
    finally:
        requests.put(None)
        worker.join(5)
        assert not worker.is_alive()
        app.close()


def test_messages_preserve_unicode_and_do_not_replay_mutations(bridge):
    _, send, receive = bridge
    prefs = {"label": "留颜🌿\n任务 1"}
    send(1, "settings", save=prefs)
    assert json.loads(receive()) == {"id": 1, "value": prefs}
    send(2, "deleteTask", task=1)
    assert "不存在" in json.loads(receive())["error"]
    send(3, "settings")
    assert json.loads(receive()) == {"id": 3, "value": prefs}
    send(4, "exit")
    assert json.loads(receive()) == {"id": 4, "value": True}
    assert receive() == b"quit"


def test_blocked_image_does_not_block_controls(bridge, monkeypatch):
    app, send, receive = bridge
    started, release = threading.Event(), threading.Event()

    def blocked_picture(ident, full):
        started.set()
        assert release.wait(10)
        raise ValueError("文件已移动")

    monkeypatch.setattr(app, "picture", blocked_picture)
    send(1, "picture", id=11, full=False)
    try:
        assert started.wait(5)
        send(2, "list")
        assert json.loads(receive()) == {"id": 2, "value": []}
    finally:
        release.set()
    assert json.loads(receive()) == {"id": 1, "error": "文件已移动"}


def test_window_cannot_quit_during_file_operations(bridge, monkeypatch):
    app, send, receive = bridge
    monkeypatch.setattr(app, "busy_files", lambda: True)
    send(1, "exit")
    assert "处理文件" in json.loads(receive())["error"]
    send(2, "operation")
    assert json.loads(receive())["value"]["state"] == "idle"
