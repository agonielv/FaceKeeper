"""Task integration tests. These use real images, the bundled model and a disk DB."""

import csv
import sqlite3
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from facekeeper.tasks import Tasks


class ScanTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.root = self.folder / "相册 #1"
        self.root.mkdir()
        self.db = str(self.folder / "tasks.db")
        self.tasks = Tasks(self.db)
        self.addCleanup(self.tasks.close)
        self.options = {"workers": 2, "mode": "quick"}

    def image(self, name):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        Image.new("RGB", (125, 140), "blue").save(path)
        return path

    def wait(self, job):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            state = next(s for s in self.tasks.list() if s["id"] == job)
            if state["state"] in ("done", "error"):
                self.assertEqual(state["state"], "done", state["message"])
                return state
            time.sleep(0.03)
        self.fail("scan did not finish")

    def test_recurse_exclude_deduplicate_and_page_results(self):
        self.image("子目录/a.PNG")
        bad = self.root / "损坏.jpg"
        bad.write_bytes(b"broken")
        self.image("跳过/b.jpg")
        (self.root / "ignore.txt").write_text("other")
        job = self.tasks.create(
            [str(self.root), str(self.root / "子目录")], [str(self.root / "跳过")], self.options
        )
        state = self.wait(job)
        self.assertEqual(
            (state["total"], state["processed"], state["none"], state["error"]), (2, 2, 1, 1)
        )
        page = self.tasks.items(job, "all", 2, 1)
        self.assertEqual(page["total"], 2)
        self.assertEqual(len(page["items"]), 1)
        self.assertEqual(self.tasks.items(job, "error")["items"][0]["path"], str(bad))
        self.assertEqual(bad.read_bytes(), b"broken")

    def test_shutdown_pauses_and_errors_cannot_be_moved_by_reclassification(self):
        (self.root / "broken.png").write_bytes(b"broken")
        job = self.tasks.create([str(self.root)], [], self.options)
        self.tasks.close()
        self.tasks = Tasks(self.db)
        self.addCleanup(self.tasks.close)
        if self.tasks.list()[0]["state"] == "paused":
            self.tasks.control(job, "resume")
        self.assertEqual(self.wait(job)["error"], 1)
        item = self.tasks.items(job)["items"][0]
        with self.assertRaises(ValueError):
            self.tasks.review(job, [item["id"]], "none")
        self.assertEqual(list(self.tasks.selected(job, "none", None)), [])

    def test_cache_requires_same_bytes_metadata_and_mode(self):
        path = self.image("cache.jpg")

        def run(mode="quick"):
            return self.wait(self.tasks.create([str(self.root)], [], {"mode": mode}))

        self.assertEqual(run()["cached"], 0)
        self.assertEqual(run()["cached"], 1)
        self.assertEqual(run("standard")["cached"], 0)
        path.write_bytes(b"corrupt")
        self.assertEqual(run()["error"], 1)

    def test_manual_review_retry_scoping_and_report(self):
        self.image("1.png")
        a, b = [self.tasks.create([str(self.root)], [], self.options) for _ in range(2)]
        self.wait(a)
        self.wait(b)
        item = next(iter(self.tasks.selected(a, "none", None)))
        ids = [item["id"]]
        self.assertEqual(list(self.tasks.selected(b, "all", ids)), [])
        self.tasks.review(a, ids, "face")
        self.assertEqual(self.tasks.get(item["id"])["status"], "face")
        self.assertEqual(self.wait(a)["face"], 1)
        self.assertEqual(self.wait(b)["none"], 1)
        path = self.folder / "report.csv"
        self.tasks.export(a, str(path))
        with path.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.reader(file))
        self.assertIn(item["path"], rows[1])
        with self.assertRaises(FileExistsError):
            self.tasks.export(b, str(path))
        self.tasks.retry(a, ids)
        self.assertEqual(self.wait(a)["none"], 1)

    def test_pause_stop_and_recover_interrupted_task(self):
        for i in range(36):
            self.image(f"{i}.jpg")
        job = self.tasks.create([str(self.root)], [], {"mode": "standard", "workers": 1})
        self.tasks.control(job, "pause")
        self.assertEqual(self.tasks.list()[0]["state"], "paused")
        self.tasks.control(job, "resume")
        self.tasks.control(job, "stop")
        self.assertEqual(self.tasks.list()[0]["state"], "stopped")
        self.tasks.control(job, "resume")
        self.assertEqual(self.wait(job)["processed"], 36)
        self.tasks.close()
        conn = sqlite3.connect(self.db)
        with conn:
            conn.execute("UPDATE tasks SET state='running' WHERE id=?", (job,))
        conn.close()
        self.tasks = Tasks(self.db)
        self.addCleanup(self.tasks.close)
        self.assertEqual(self.tasks.list()[0]["state"], "paused")
        self.tasks.control(job, "resume")
        self.assertEqual(self.wait(job)["processed"], 36)


def test_cancel_abandons_incomplete_detection_before_next_rotation(tmp_path, monkeypatch):
    from concurrent.futures import CancelledError
    from threading import Event

    import pytest

    from facekeeper import detect

    cancel = Event()
    calls = []
    real_infer = detect._infer

    def request_pause(*args):
        result = real_infer(*args)
        calls.append(1)
        cancel.set()
        return result

    image = tmp_path / "large.png"
    Image.new("RGB", (1400, 960), "blue").save(image)
    monkeypatch.setattr(detect, "_infer", request_pause)
    with pytest.raises(CancelledError):
        detect.detect(image, {"mode": "extreme", "engine": "yunet", "device": "cpu"}, cancel=cancel)
    assert len(calls) == 1


def test_close_releases_blocked_scan_and_resume_retries_pending(tmp_path, monkeypatch):
    from threading import Event

    from facekeeper import detect

    entered, release = Event(), Event()
    real_infer = detect._infer

    def stalled_driver(*args):
        result = real_infer(*args)
        entered.set()
        release.wait(6)
        return result

    image = tmp_path / "blank.png"
    Image.new("RGB", (200, 200), "blue").save(image)
    db = str(tmp_path / "test.sqlite")
    tasks = Tasks(db)
    monkeypatch.setattr(detect, "_infer", stalled_driver)
    job = tasks.create([str(tmp_path)], [], {"mode": "fine", "engine": "yunet", "device": "cpu"})
    try:
        assert entered.wait(10)
        start = time.monotonic()
        tasks.close()
        assert time.monotonic() - start < 3
        state = tasks.list()[0]
        assert (state["state"], state["processed"]) == ("paused", 0)
    finally:
        release.set()
        tasks.close()
    resumed = Tasks(db)
    try:
        resumed.control(job, "resume")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and resumed.list()[0]["state"] == "running":
            time.sleep(0.03)
        state = resumed.list()[0]
        assert (state["state"], state["none"], state["error"]) == ("done", 1, 0)
    finally:
        resumed.close()
