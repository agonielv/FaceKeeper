"""Check a disposable copy in its actual WebView2 window, without any test port."""

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

HERE = Path(__file__).resolve().parent


def main(exe):
    with TemporaryDirectory(prefix="留颜 # ", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        home, photos, batch = root / "library", root / "人像测试", root / "暂停测试"
        photos.mkdir()
        batch.mkdir()
        shutil.copyfile(HERE.parent / "tests/fixtures/astronaut.png", photos / "人像.png")
        Image.new("RGB", (480, 320), "#306964").save(photos / "空白.jpg")
        for i in range(42):
            shutil.copyfile(photos / "空白.jpg", batch / f"{i}.jpg")
        original = {p: p.read_bytes() for folder in (photos, batch) for p in folder.iterdir()}
        package = root / "FaceKeeper"
        shutil.copytree(exe.resolve(strict=True).parent, package)
        app = package / "_internal/facekeeper"
        web = app / "web"
        needs_scrfd = (
            os.getenv("FACEKEEPER_EXPECT_SCRFD") == "1" or (app / "models/det_10g.onnx").is_file()
        )
        model = "SCRFD-10G" if needs_scrfd else "YuNet"
        fixture = {"photos": str(photos), "batch": str(batch), "model": model}
        script = "window.fixture = " + json.dumps(fixture) + ";\n"
        script += (HERE / "check_native.js").read_text(encoding="utf8")
        (web / "exercise.js").write_text(script, encoding="utf8")
        index = web / "index.html"
        index.write_text(
            index.read_text(encoding="utf8").replace(
                "</body>", '<script src="exercise.js"></script></body>'
            ),
            encoding="utf8",
        )
        env = {**os.environ, "FACEKEEPER_HOME": str(home), "FACEKEEPER_WINDOW_TEST": "1"}
        print(f"Testing native window, expected model {model}", flush=True)
        try:
            code = subprocess.call([str(package / exe.name), "--native"], env=env, timeout=100)
        finally:
            log = home / "window-startup.log"
            if log.is_file():
                print(log.read_text(encoding="utf8", errors="replace")[:800], flush=True)
            state = home / "settings.json"
            status = json.loads(state.read_text(encoding="utf8")) if state.exists() else {}
            print("Last desktop check:", status, flush=True)
        assert code == 0 and status.get("step") == "passed", (code, status)
        db = home / "library.sqlite"
        assert db.is_file()
        with closing(sqlite3.connect(db)) as con:
            assert not con.execute("SELECT 1 FROM tasks LIMIT 1").fetchone()
            assert not con.execute("SELECT 1 FROM photos LIMIT 1").fetchone()
            assert con.execute("SELECT last_id FROM scan_ids WHERE kind='tasks'").fetchone()[0] == 2
        assert original == {
            p: p.read_bytes() for folder in (photos, batch) for p in folder.iterdir()
        }
        print("WebView2 offline checks passed. Clean exit, empty history, originals unchanged.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    main(parser.parse_args().exe)
