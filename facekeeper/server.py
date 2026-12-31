"""Loopback-only desktop UI. Open only an authenticated launch URL, without cookies."""

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL.Image import DecompressionBombError as ImageError

from .lifetime import WindowLifetime

STATIC = Path(__file__).parent / "web"
CONTENT = {
    "style.css": "text/css",
    "mark.svg": "image/svg+xml",
}


class Server(ThreadingHTTPServer):
    request_queue_size = 64

    def __init__(self, app):
        super().__init__(("127.0.0.1", 0), Handler)
        self.app = app
        self.token = secrets.token_urlsafe(32)
        self.host = f"127.0.0.1:{self.server_port}"
        # Browser app launchers can lose fragments. Keep one random path component
        # and never send it to external origins or print it in request logs.
        self.url = f"http://{self.host}/open-{self.token}"
        self.lifetime = WindowLifetime()
        self.closed = threading.Event()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def reply(self, data, mime="application/json", code=200, nonce=None):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode("utf8")
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        scripts = f"'nonce-{nonce}'" if nonce else "'none'"
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'self'; script-src {scripts}; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        try:
            self.end_headers()
            self.wfile.write(data)
        except (ConnectionError, TimeoutError):
            # A closing window can drop the socket after sending /detach.
            # The request already completed. Never try to send a second response.
            self.close_connection = True

    def events(self):
        # A single long response is independent of setInterval and machine sleep.
        # Send a comment periodically so a browser crash also releases the lease.
        with self.server.lifetime.connected():
            self.connection.settimeout(5)
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.end_headers()
                self.wfile.write(b"retry: 1000\ndata: connected\n\n")
                while not self.server.closed.wait(1):
                    self.wfile.write(b"data: connected\n\n")
            except OSError:
                pass  # Window closed, navigated away or will reconnect.

    def do_GET(self):
        if self.headers.get("Host") != self.server.host:
            return self.reply({}, code=403)
        name = self.path[1:]
        if name.isascii() and secrets.compare_digest(name, "open-" + self.server.token):
            # Serve the script in the same response as the page. Only this bundled
            # script may execute. Never interpolate settings or user data here.
            self.server.lifetime.touch()
            nonce = secrets.token_urlsafe(24)
            page = (STATIC / "index.html").read_bytes()
            # The desktop uses a static file policy. The compatibility browser
            # instead uses the per-launch nonce and loopback policy in reply().
            page = b"\n".join(
                line for line in page.splitlines() if b'http-equiv="Content-Security-Policy"' not in line
            )
            try:
                js = (STATIC / "app.js").read_bytes()
            except OSError:
                js = b""  # Leave the built-in recovery panel visible.
            script = f'<script nonce="{nonce}">'.encode() + js + b"</script>"
            return self.reply(
                page.replace(b'<script src="app.js"></script>', script), "text/html; charset=utf-8", nonce=nonce
            )
        if not name or name.startswith("open-"):
            return self.reply(
                "启动链接无效。请关闭窗口，重新运行 FaceKeeper.exe。".encode(),
                "text/plain; charset=utf-8",
                code=403,
            )
        if name in CONTENT:
            return self.reply((STATIC / name).read_bytes(), CONTENT[name] + "; charset=utf-8")
        parts = name.split("/")
        if (
            len(parts) == 2
            and parts[1] == "events"
            and secrets.compare_digest(parts[0], self.server.token)
        ):
            return self.events()
        if len(parts) == 3 and secrets.compare_digest(parts[0], self.server.token):
            try:
                return self.reply(
                    self.server.app.picture(int(parts[2]), parts[1] == "full"), "image/jpeg"
                )
            except (ValueError, OSError, ImageError):
                pass
        self.reply({}, code=404)

    def do_POST(self):
        s = self.server
        if (
            self.headers.get("Host") != s.host
            or self.headers.get("Origin") != "http://" + s.host
            or not secrets.compare_digest(self.headers.get("X-Session", ""), s.token)
        ):
            return self.reply({}, code=403)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size < 4_000_000:
                raise ValueError("请求过大")
            p = json.loads(self.rfile.read(size))
            name = self.path[1:]
            s.lifetime.touch(leaving=name == "detach")
            if name == "detach":
                return self.reply(True)
            if name == "exit":
                if s.app.busy_files():
                    raise ValueError("正在处理文件，请稍后退出")
                try:
                    self.reply(True)
                finally:
                    s.closed.set()
                return
            result = True if name == "ping" else s.app.call(name, p)
        except Exception as exc:  # noqa: BLE001 - the RPC boundary returns errors to the UI
            return self.reply({"error": str(exc)}, code=400)
        self.reply(result)
