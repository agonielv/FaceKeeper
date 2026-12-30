"""Optional real-browser smoke test. Requires Playwright and an installed Chromium browser.

Run from the repository root with a Python environment containing the app dependencies:
    python tools/check_ui.py
The process uses a disposable library and disposable copies of public-domain test data.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
from playwright.sync_api import sync_playwright


def verify(page, folder, output):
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
    click("开始扫描")
    page.get_by_text("已完成", exact=True).first.wait_for()
    click("审核全部图片")
    page.locator(".photo .face").first.click()
    page.wait_for_selector(".box")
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
    click("退出程序")


def main():
    with TemporaryDirectory() as tmp, sync_playwright() as playwright:
        root = Path(tmp)
        folder, output = root / "小鹿", root / "output"
        folder.mkdir()
        output.mkdir()
        shutil.copyfile("tests/fixtures/astronaut.png", folder / "人像.png")
        Image.new("RGB", (480, 320), "#306964").save(folder / "空白.jpg")
        kwargs = (
            {"channel": "msedge"}
            if sys.platform == "win32"
            else {"executable_path": shutil.which("chromium")}
        )
        browser = playwright.chromium.launch(**kwargs)
        server = subprocess.Popen(
            [sys.executable, "launcher.py", "--serve"],
            env={**os.environ, "FACEKEEPER_HOME": str(root / "library")},
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            page = browser.new_page(viewport={"width": 1200, "height": 790})
            page.set_default_timeout(15000)
            page.goto(server.stdout.readline().strip(), wait_until="networkidle")
            verify(page, folder, output)
            assert server.wait(timeout=10) == 0
        finally:
            browser.close()
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=10)
        print("FaceKeeper browser checks passed")


if __name__ == "__main__":
    main()
