"""Desktop entry point and Windows release smoke check."""

import os
import subprocess
import sys
import tempfile
import threading
import traceback
import webbrowser
from pathlib import Path
from urllib.request import urlopen


def pick(kind):
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    if kind == "csv":
        path = filedialog.asksaveasfilename(
            parent=root,
            title="导出报告，请使用新文件名",
            defaultextension=".csv",
            filetypes=[("检测报告", "*.csv")],
        )
    elif kind == "model":
        path = filedialog.askopenfilename(
            parent=root, title="选择本地模型", filetypes=[("人脸检测模型", "*.onnx *.zip")]
        )
    else:
        path = filedialog.askdirectory(parent=root, title="选择文件夹", mustexist=True)
    root.destroy()
    Path(sys.argv[3]).write_text(path or "", encoding="utf8")


def window(url, home):
    if os.name == "nt":
        for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            edge = Path(os.environ.get(base, "")) / "Microsoft/Edge/Application/msedge.exe"
            if edge.is_absolute() and edge.is_file():
                from facekeeper.lifetime import EdgeWindow

                process = subprocess.Popen(
                    [
                        str(edge),
                        "--app=" + url,
                        "--user-data-dir=" + str(home / "window"),
                        "--no-first-run",
                        "--disable-sync",
                        "--disable-background-networking",
                        "--disable-background-timer-throttling",
                        "--disable-backgrounding-occluded-windows",
                        "--window-size=1280,850",
                    ]
                )
                return EdgeWindow(process)
    if not webbrowser.open(url):
        raise RuntimeError("无法打开窗口。请安装 Microsoft Edge 或设置默认浏览器。")


def instance(home):
    # Prevent independent processes from recovering each other's running transactions.
    f = (home / "session.lock").open("a+b")
    f.seek(0)
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise RuntimeError("留颜已在运行。若刚关闭窗口，请稍等片刻再打开。") from None
    return f


def run(home, mode):
    from facekeeper.app import App
    from facekeeper.server import Server

    home.mkdir(exist_ok=True, parents=True)
    with instance(home):
        app = App(home)
        if os.name == "nt" and mode not in ("--self-test", "--serve", "--browser"):
            from facekeeper.desktop import run_window

            choice = None
            try:
                if run_window(app, home):
                    return
                if mode == "--native":
                    raise RuntimeError("无法启动 WebView2 窗口")
                import ctypes

                choice = ctypes.windll.user32.MessageBoxW(
                    0,
                    "无法启动内置窗口，请检查解压是否完整或安装 Microsoft Edge WebView2 运行时。"
                    "\n\n是否临时使用浏览器兼容模式？该模式会在本机启动临时服务。",
                    "留颜 · 窗口启动失败",
                    0x124,  # MB_YESNO, warning question, default No
                )
                if choice != 6:
                    return
            finally:
                if choice != 6:
                    app.close()
        with Server(app) as server:
            threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True).start()
            try:
                if mode == "--self-test":
                    import onnxruntime as ort

                    from facekeeper.detect import detect

                    ort.disable_telemetry_events()
                    assert "CPUExecutionProvider" in ort.get_available_providers()
                    with urlopen(server.url, timeout=5) as r:
                        assert b"FaceKeeper" in r.read()
                    from facekeeper.server import STATIC

                    assert all(
                        (STATIC / asset).stat().st_size > 200
                        for asset in ("app.js", "style.css", "mark.svg")
                    )
                    from facekeeper import scrfd

                    assert (
                        detect(sys.argv[2], {"mode": "fine", "device": "cpu", "engine": "yunet"})[
                            "status"
                        ]
                        == "face"
                    )
                    if "--expect-scrfd" in sys.argv:
                        assert scrfd.info()["bundled"]
                        result = detect(sys.argv[2], {"mode": "quick", "engine": "scrfd"})
                        assert result["status"] == "face", result
                    else:
                        assert not scrfd.BUNDLED.exists()
                    from PIL import Image

                    blank = home / "无脸.jpg"
                    Image.new("RGB", (240, 320)).save(blank)
                    result = detect(blank, {"mode": "extreme", "device": "cpu"})
                    assert result["status"] == "none", result
                    import tkinter

                    root = tkinter.Tk()
                    root.withdraw()
                    root.destroy()
                    return
                edge = None
                if mode == "--serve":
                    if url_file := os.environ.get("FACEKEEPER_TEST_URL_FILE"):
                        with open(url_file, "x", encoding="utf8") as output:
                            output.write(server.url)
                    else:
                        print(server.url, flush=True)
                else:
                    edge = window(server.url, home)
                while not server.closed.wait(0.5):
                    alive = edge.alive() if edge else None
                    if server.lifetime.expired(alive):
                        break
            finally:
                server.closed.set()
                server.shutdown()
                app.close()


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        if mode == "--pick":
            pick(sys.argv[2])
        elif mode == "--self-test":
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["FACEKEEPER_HOME"] = tmp
                run(Path(tmp), mode)
        else:
            run(Path(os.environ.get("FACEKEEPER_HOME") or Path.home() / ".facekeeper"), mode)
    except Exception as exc:
        if mode == "--self-test":
            Path("self-test-error.txt").write_text(traceback.format_exc(), encoding="utf8")
        elif os.name == "nt" and mode not in ("--serve", "--native"):
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, str(exc), "留颜 · 无法启动", 16)
        if sys.stderr is not None:
            traceback.print_exc()
        sys.exit(1)
