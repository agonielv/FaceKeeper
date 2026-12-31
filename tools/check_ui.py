"""Optional real-browser smoke test. Requires Playwright and an installed Chromium browser.

Run from the repository root with a Python environment containing the app dependencies:
    python tools/check_ui.py
    python tools/check_ui.py --exe dist/FaceKeeper/FaceKeeper.exe
The process uses a disposable library and disposable copies of public-domain test data.
"""

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright


def wait_until(page, expression):
    # Poll from the driver. Re-evaluating a predicate inside a page timer can
    # violate the app's strict script policy if the first check isn't ready.
    deadline = time.monotonic() + 15
    while not page.evaluate(expression):
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Timed out waiting for {expression}")
        page.wait_for_timeout(100)


def verify(page, folder, output, pending_models):
    def command(name, value):
        page.locator(f'[data-do="{name}"][data-v="{value}"]').first.click()

    def click(label):
        page.get_by_role("button", name=label, exact=True).first.click()

    def restore():
        command("go", "restore")
        click("撤销本批")
        click("知道了")

    original = {p.name: p.read_bytes() for p in folder.iterdir()}
    page.on("dialog", lambda dialog: dialog.accept())
    command("go", "new")
    page.fill("#roots", str(folder))
    # Reproduce a fast click before model verification has returned.
    assert page.inner_text("#main-model") == "自动选择"
    pending_models.pop().continue_()
    page.unroute("**/models")
    wait_until(page, "models?.yunet?.ready === true")
    if os.environ.get("FACEKEEPER_EXPECT_SCRFD"):
        assert page.evaluate("models.scrfd.bundled")
    expected = "SCRFD-10G" if page.evaluate("models.scrfd.ready") else "YuNet"
    assert page.inner_text("#main-model") == expected
    assert page.input_value("#roots") == str(folder)
    click("开始扫描")
    page.get_by_text("已完成", exact=True).first.wait_for(timeout=60000)
    assert page.evaluate("task().options.engine") == (
        "scrfd" if expected == "SCRFD-10G" else "yunet"
    )
    click("审核全部图片")
    page.locator(".photo .face").first.click()
    page.wait_for_selector(".box")
    page.wait_for_selector('.preview img[src*="/full/"]')
    assert page.locator(".preview img").evaluate(
        "async img => { await img.decode(); return img.naturalWidth; }"
    )
    page.keyboard.press("Escape")
    command("filter", "none")
    click("整理未检出图片")
    page.fill("#dest", str(output))
    click("预览移动")
    click("确认移动 1 张")
    click("知道了")
    assert (output / folder.name / "空白.jpg").read_bytes() == original["空白.jpg"]
    assert not (folder / "空白.jpg").exists()
    restore()
    command("go", "rename")
    page.fill("#folder", str(folder))
    click("预览重命名")
    click("确认重命名 2 张")
    click("知道了")
    assert (folder / "小鹿_0001.png").read_bytes() == original["人像.png"]
    restore()
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == original
    command("go", "settings")
    click("保存设置")
    command("go", "models")
    page.click("#theme")
    page.set_viewport_size({"width": 880, "height": 650})
    command("go", "home")
    page.wait_for_selector(".hero")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    command("go", "history")
    click("查看")
    command("go", "home")
    click("删除记录")
    click("取消")
    page.locator(".record").first.wait_for()
    click("清除记录")
    click("确认清除")
    page.get_by_text("还没有扫描记录", exact=True).wait_for()
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == original
    click("退出程序")


def session_token(url):
    parsed = urlsplit(url)
    return parsed.path[6:] if parsed.path.startswith("/open-") else parsed.fragment


def private_url(server, path):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"Launcher exited before startup (code {server.returncode})")
        try:
            url = path.read_text(encoding="utf8").strip()
        except (FileNotFoundError, PermissionError):
            url = ""
        if url.startswith("http://127.0.0.1:") and session_token(url):
            return url
        time.sleep(0.1)
    raise RuntimeError("Launcher failed to publish the loopback session in 60 seconds")


def check_startup_recovery(page, url):
    # A failed model status request used to hide all controls indefinitely.
    def unavailable(route):
        route.fulfill(status=503, json={"error": "暂时无法读取模型信息"})

    page.route("**/models", unavailable)
    try:
        page.goto(url, wait_until="domcontentloaded")
        page.get_by_text("部分功能未能启动", exact=True).wait_for()
        assert page.locator("#nav button").count() == 9
        page.locator("#nav button[data-v=new]").click()
        page.locator("#roots").wait_for()
        page.locator("#startup a").wait_for()
    finally:
        page.unroute("**/models", unavailable)


def check_browser(page, server, url, folder, output):
    token = session_token(url)
    diagnostics = []
    page.on("pageerror", lambda e: diagnostics.append(f"JavaScript: {e}"))
    page.on("console", lambda m: diagnostics.append(m.text) if m.type == "error" else None)
    page.on("requestfailed", lambda r: diagnostics.append(f"{r.resource_type}: {r.failure}"))

    def response(r):
        path = urlsplit(r.url).path
        if r.status >= 400 or path in ("/app.js", "/settings", "/models", "/list"):
            diagnostics.append(f"{path} HTTP {r.status} {r.headers.get('content-type', '')}")

    page.on("response", response)
    page.set_default_timeout(20000)
    try:
        check_startup_recovery(page, url)
        pending_models = []
        page.route("**/models", pending_models.append)
        page.goto(url, wait_until="domcontentloaded")
        # Catch the static-only shell: all three require successful JS initialization.
        for selector in ("#nav button[data-v=new]", "#theme svg", "#content .hero"):
            page.locator(selector).first.wait_for(state="visible")
        verify(page, folder, output, pending_models)
        if server.wait(timeout=15):
            raise RuntimeError(f"Application exit code {server.returncode}")
    except (
        PlaywrightError,
        AssertionError,
        OSError,
        RuntimeError,
        subprocess.TimeoutExpired,
    ) as exc:
        if not page.is_closed():
            try:
                diagnostics.append(page.locator("body").inner_text(timeout=1500)[:450])
            except PlaywrightError:
                diagnostics.append("Unable to read page text")
        detail = "\n".join([f"{type(exc).__name__}: {exc}", *diagnostics[-12:]])
        raise RuntimeError("UI check failed\n" + detail.replace(token, "<session>")) from None


def check_lifetime(browser, command, folder, root, idle_seconds):
    """Keep the UI open without timer requests, then close mid-scan and check the DB."""
    import sqlite3
    from contextlib import closing

    library = root / "second-session"
    marker = root / "second-session.txt"
    server = subprocess.Popen(
        command + ["--serve"],
        env={
            **os.environ,
            "FACEKEEPER_HOME": str(library),
            "FACEKEEPER_TEST_URL_FILE": str(marker),
        },
        stdout=subprocess.DEVNULL,
    )
    page = browser.new_page()
    try:
        url = private_url(server, marker)
        page.set_default_timeout(15000)
        page.route("**/ping", lambda route: route.abort())
        page.goto(url, wait_until="domcontentloaded")
        wait_until(page, "stream && stream.readyState === 1")
        page.reload(wait_until="domcontentloaded")
        wait_until(page, "stream && stream.readyState === 1")
        page.wait_for_timeout(idle_seconds * 1000)
        assert server.poll() is None
        page.unroute("**/ping")
        page.evaluate("() => checkService()")
        page.wait_for_selector("#connection", state="hidden")
        page.locator("#nav button[data-v=new]").click()
        page.fill("#roots", str(folder))
        for n in range(42):
            shutil.copyfile(folder / "空白.jpg", folder / f"对照图{n}.jpg")
        page.get_by_role("button", name="开始扫描").click()
        page.wait_for_selector("progress")
        before = time.monotonic()
        page.close()
        code = server.wait(timeout=13)
        assert code == 0, f"Closing the scan window returned exit code {code}"
        elapsed = time.monotonic() - before
        with closing(sqlite3.connect(library / "library.sqlite")) as db:
            state, total, processed = db.execute(
                "SELECT state,total,processed FROM tasks"
            ).fetchone()
        assert state == "paused" and processed < total
        print(
            f"Stayed open for {idle_seconds}s without page pings. Scan paused, exited in {elapsed:.2f}s"
        )
    finally:
        if server.poll() is None:
            server.terminate()
            server.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, help="Packaged FaceKeeper executable")
    parser.add_argument("--idle-seconds", type=int, default=3, help="Seconds to suppress UI pings")
    args = parser.parse_args()
    exe = args.exe
    repo = Path(__file__).resolve().parents[1]
    command = [str(exe.resolve())] if exe else [sys.executable, str(repo / "launcher.py")]
    with TemporaryDirectory(prefix="留颜 # ") as tmp, sync_playwright() as playwright:
        root = Path(tmp)
        folder, output = root / "小鹿", root / "output"
        folder.mkdir()
        output.mkdir()
        shutil.copyfile(repo / "tests/fixtures/astronaut.png", folder / "人像.png")
        Image.new("RGB", (480, 320), "#306964").save(folder / "空白.jpg")
        kwargs = (
            {"channel": "msedge"}
            if sys.platform == "win32"
            else {"executable_path": shutil.which("chromium")}
        )
        browser = playwright.chromium.launch(headless=True, **kwargs)
        url_path = root / "session.txt"
        server = subprocess.Popen(
            command + ["--serve"],
            env={
                **os.environ,
                "FACEKEEPER_HOME": str(root / "library"),
                "FACEKEEPER_TEST_URL_FILE": str(url_path),
            },
            stdout=subprocess.DEVNULL,
        )
        try:
            url = private_url(server, url_path)
            page = browser.new_page(viewport={"width": 1200, "height": 790})
            check_browser(page, server, url, folder, output)
            check_lifetime(browser, command, folder, root, args.idle_seconds)
        finally:
            browser.close()
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=10)
        print("FaceKeeper browser checks passed")


if __name__ == "__main__":
    main()
