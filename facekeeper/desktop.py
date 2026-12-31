"""Windows WebView2 host. The only transport is the child process's private pipes."""

import base64
import os
import json
import subprocess
import threading
from pathlib import Path

WINDOW = Path(__file__).resolve().parent / "window" / "FaceKeeper.Window.exe"


def dispatch(app, name, data):
    if name == "picture":
        jpeg = app.picture(int(data["id"]), data["full"] is True)
        return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
    if name == "exit":
        if app.busy_files():
            raise ValueError("正在处理文件，请稍后退出")
        return True
    return app.call(name, data)


def serve_window(app, incoming, outgoing):
    # Directory pickers, slow disks and thumbnail decoding must never hold up
    # independent actions. Serialize only writes, not application work.
    lock = threading.Lock()
    closed = threading.Event()

    def handle(message):
        response = {"id": message["id"]}
        try:
            response["value"] = dispatch(app, message["name"], message["data"])
        except Exception as exc:  # noqa: BLE001 - return individual command failures to the UI
            response["error"] = str(exc)
        line = json.dumps(response, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"
        if message["name"] == "exit" and "value" in response:
            line += b"quit\n"
        with lock:
            if not closed.is_set():
                try:
                    outgoing.write(line)
                    outgoing.flush()
                except (OSError, ValueError):
                    closed.set()

    try:
        for raw in incoming:
            if closed.is_set():
                break
            message = json.loads(raw)
            threading.Thread(target=handle, args=(message,), daemon=True).start()
    finally:
        closed.set()


def run_window(app, home):
    """Return false only if the native UI could not initialize."""
    if not WINDOW.is_file():
        return False
    # Never let diagnostics fill an unread pipe and block the window.
    if os.getenv("FACEKEEPER_WINDOW_TEST") == "1":
        with (home / "window-startup.log").open("wb") as log:
            return _launch(app, home, log)
    return _launch(app, home, subprocess.DEVNULL)


def _launch(app, home, diagnostics):
    try:
        child = subprocess.Popen(
            [str(WINDOW), str(home / "webview")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=diagnostics,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except OSError:
        return False

    with child:
        # Bound only startup. An idle or minimized window has no time limit.
        startup = threading.Timer(40, child.kill)
        startup.daemon = True
        startup.start()
        try:
            ready = child.stdout.readline().strip() == b"ready"
        finally:
            startup.cancel()
        try:
            if ready:
                serve_window(app, child.stdout, child.stdin)
        finally:
            if child.poll() is None:
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
        return ready
