"""Task integration tests. These use real images, the bundled model and a disk DB."""
import csv
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest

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
            time.sleep(.03)
        self.fail("scan did not finish")

    def test_recurse_exclude_deduplicate_and_page_results(self):
        self.image("子目录/a.PNG")
        bad = self.root / "损坏.jpg"
        bad.write_bytes(b"broken")
        self.image("跳过/b.jpg")
        (self.root / "ignore.txt").write_text("other")
        job = self.tasks.create([str(self.root), str(self.root / "子目录")],
                                [str(self.root / "跳过")], self.options)
        state = self.wait(job)
        self.assertEqual((state["total"], state["processed"], state["none"], state["error"]),
                         (2, 2, 1, 1))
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
