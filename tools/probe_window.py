"""Quick isolated initialization check for the Windows build host."""

import ctypes
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.request import build_opener, ProxyHandler

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {
        **os.environ,
        "FACEKEEPER_WINDOW_TEST": "1",
        "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": f"--remote-debugging-port={port}",
    }
    host = Path("build/window/FaceKeeper.Window.exe").resolve()
    profile = Path(tmp) / "profile"
    proc = subprocess.Popen(
        [str(host), str(profile)],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    connected = False
    try:
        for n in range(15):
            if proc.poll() is not None:
                break
            try:
                with build_opener(ProxyHandler({})).open(
                    f"http://127.0.0.1:{port}/json/list", timeout=0.5
                ) as response:
                    if b"facekeeper.invalid/index.html" in response.read():
                        connected = True
                        break
            except OSError:
                pass
            time.sleep(0.4)
        if not connected and proc.poll() is None:
            user = ctypes.windll.user32

            @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            def inspect_window(hwnd, _):
                pid = ctypes.c_uint32()
                handle = ctypes.c_void_p(hwnd)
                user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
                if proc.pid == pid.value and user.IsWindowVisible(handle):
                    title = ctypes.create_unicode_buffer(240)
                    user.GetWindowTextW(handle, title, len(title))
                    print(f"::notice::Window title {title.value}")
                return True

            user.EnumWindows(inspect_window, 0)
        try:
            out, err = proc.communicate(b"quit\n", timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate(timeout=2)
        print(
            f"::notice::Window result {proc.returncode}, test port {connected}, welcome {out.startswith(b'ready')}"
        )
        for line in err.decode(errors="replace").splitlines()[:12]:
            print("::notice::" + line)
        if not connected and not out.startswith(b"ready"):
            raise RuntimeError("The desktop window did not start")
    finally:
        if proc.poll() is None:
            proc.terminate()
