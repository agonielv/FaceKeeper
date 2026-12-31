"""Exercise the packaged Windows WebView2 UI and real offline inference.

From the repository root run python tools/check_native.py --exe dist/FaceKeeper/FaceKeeper.exe
"""

import argparse
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import ProxyHandler, build_opener

from PIL import Image
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect, sync_playwright

APP_URL = "https://facekeeper.invalid/index.html"
PORTRAIT = Path(__file__).resolve().parents[1] / "tests/fixtures/astronaut.png"


def connect(playwright, process, endpoint):
    # Wait for our exact application page, not a blank startup target or a
    # browser elsewhere on the machine. Do not use a system proxy for CDP.
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + 60
    detail = "no response"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Launcher exited during WebView2 startup ({process.returncode})")
        try:
            with opener.open(endpoint + "/json/list", timeout=1) as response:
                targets = json.load(response)
            pages = [t["url"] for t in targets if t.get("type") in ("page", "webview")]
            if pages == [APP_URL]:
                break
            detail = f"{len(pages)} pages, no unique FaceKeeper target"
        except (OSError, ValueError) as error:
            detail = str(error)
        time.sleep(0.2)
    else:
        raise RuntimeError(f"WebView2 CDP unavailable after 60s ({detail})")

    browser = playwright.chromium.connect_over_cdp(endpoint, timeout=15000)
    matches = [p for ctx in browser.contexts for p in ctx.pages if p.url == APP_URL]
    if len(matches) != 1:
        raise RuntimeError(f"Unexpected FaceKeeper page count: {len(matches)}")
    return matches[0]


def check_ui(page, photos, batch, expected):
    page.set_default_timeout(20000)
    expect(page.locator("#nav button")).to_have_count(9, timeout=30000)
    expect(page.locator("#content .hero")).to_be_visible()
    # Leave the already-loaded virtual document in place. All subsequent
    # control messages, real detector output and images must work offline.
    channel = page.context.new_cdp_session(page)
    channel.send("Network.enable")
    channel.send(
        "Network.emulateNetworkConditions",
        {
            "offline": True,
            "latency": 0,
            "downloadThroughput": 0,
            "uploadThroughput": 0,
        },
    )
    assert page.evaluate("!navigator.onLine"), "WebView2 did not enter offline mode"

    def click(action, value=None):
        selector = f'[data-do="{action}"]'
        if value is not None:
            selector += f'[data-v="{value}"]'
        page.locator(selector).first.click()

    def start(folder):
        page.locator('#nav [data-v="new"]').click()
        page.locator("#roots").fill(str(folder))
        expect(page.locator("#main-model")).to_have_text(expected, timeout=30000)
        click("start")

    def image_ready(selector):
        image = page.locator(selector).first
        # Native thumbnails arrive asynchronously over IPC. An <img> can
        # be visible before its src is assigned, so await decoded pixels.
        expect(image).to_have_attribute("src", re.compile("^data:image/jpeg"), timeout=20000)
        expect(image).to_be_visible()
        assert image.evaluate(
            "async img => { await img.decode(); return img.naturalWidth > 1; }"
        ), selector

    print(f"WebView2 offline, scanning with {expected}", flush=True)
    start(photos)
    page.locator("#content .badge.done").wait_for(timeout=60000)
    expect(page.locator("#content .face")).to_have_text("1")
    expect(page.locator("#content .none")).to_have_text("1")
    expect(page.locator("#content")).to_contain_text(expected)
    click("filter", "all")
    image_ready(".photo:has(.face) img")
    image_ready(".photo:has(.none) img")
    page.locator(".photo .face").click()
    image_ready(".preview img")
    expect(page.locator(".preview .box").first).to_be_visible()
    page.keyboard.press("Escape")
    print("Portrait, blank control, thumbnails and face preview passed", flush=True)

    start(batch)
    click("control", "pause")
    expect(page.locator("#content .badge.paused")).to_be_visible(timeout=30000)
    click("deleteTask")
    click("confirmDelete")
    expect(page.locator("#content .record")).to_have_count(1)
    expect(page.locator("#content .record")).to_contain_text(photos.name)
    click("clearHistory")
    click("confirmClear")
    expect(page.locator("#content .record")).to_have_count(0)
    print("Paused task removed and completed history cleared", flush=True)

    # Native WebView2 confirmations can block unattended Windows runners.
    # Schedule the real button click so closing the window cannot race the
    # evaluation reply. The launcher exit status is checked by the parent.
    page.evaluate("""() => {
        window.confirm = () => true;
        setTimeout(() => document.querySelector('[data-do="exit"]').click(), 50);
    }""")


def main(exe):
    with TemporaryDirectory(prefix="留颜 # ", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        home, photos, batch = root / "library", root / "人像测试", root / "暂停测试"
        photos.mkdir()
        batch.mkdir()
        shutil.copyfile(PORTRAIT, photos / "人像.png")
        Image.new("RGB", (480, 320), "#306964").save(photos / "空白.jpg")
        for i in range(42):
            shutil.copyfile(photos / "空白.jpg", batch / f"{i}.jpg")
        original = {p: p.read_bytes() for folder in (photos, batch) for p in folder.iterdir()}
        bundled = exe.parent / "_internal/facekeeper/models/det_10g.onnx"
        requires_scrfd = os.environ.get("FACEKEEPER_EXPECT_SCRFD") == "1" or bundled.is_file()
        expected = "SCRFD-10G" if requires_scrfd else "YuNet"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {
            **os.environ,
            "FACEKEEPER_HOME": str(home),
            "FACEKEEPER_WINDOW_TEST": "1",
            "WEBVIEW2_USER_DATA_FOLDER": str(root / "profile"),
            "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": f"--remote-debugging-port={port} --remote-debugging-address=127.0.0.1",
        }
        print(f"Starting WebView2 desktop test, expected model {expected}", flush=True)
        process = subprocess.Popen([str(exe.resolve(strict=True)), "--native"], env=env)
        try:
            with sync_playwright() as playwright:
                try:
                    page = connect(playwright, process, f"http://127.0.0.1:{port}")
                except (PlaywrightError, RuntimeError) as error:
                    print(f"Could not attach to native window: {error}", flush=True)
                    if (home / "window-startup.log").is_file():
                        print((home / "window-startup.log").read_text(encoding="utf8"), flush=True)
                    raise
                page.on("pageerror", lambda error: print(f"JavaScript: {error}", flush=True))
                try:
                    check_ui(page, photos, batch, expected)
                    if process.wait(timeout=25):
                        raise RuntimeError(f"Launcher exit code {process.returncode}")
                except (PlaywrightError, AssertionError, subprocess.TimeoutExpired) as error:
                    print(f"Native UI failed: {error}", flush=True)
                    if not page.is_closed():
                        try:
                            print(page.locator("body").inner_text(timeout=1500)[:850], flush=True)
                        except PlaywrightError:
                            pass
                    raise
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)

        db = home / "library.sqlite"
        assert db.is_file(), "No application library created"
        with closing(sqlite3.connect(db)) as connection:
            for table in ("tasks", "photos"):
                assert not connection.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone(), table
        assert original == {
            p: p.read_bytes() for folder in (photos, batch) for p in folder.iterdir()
        }
        print("WebView2 offline test passed. Clean exit, empty history, originals unchanged.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    main(parser.parse_args().exe)
