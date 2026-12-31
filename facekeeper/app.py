"""Desktop application services. File mutations must consume a preview once."""

import io
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from PIL import Image, ImageOps

from . import detect, scrfd
from .files import Files, rename_plan
from .tasks import ACTIVE, EXTENSIONS, Tasks


def folder_images(folder, recursive):
    if not folder or not Path(folder).is_dir():
        raise ValueError("请先选择要编号的文件夹")

    def fail(exc):
        raise exc

    for base, dirs, names in os.walk(Path(folder).resolve(), onerror=fail):
        dirs[:] = [
            d
            for d in dirs
            if recursive and not (Path(base) / d).is_symlink() and not os.path.isjunction(Path(base) / d)
        ]
        for name in names:
            path = Path(base) / name
            if path.suffix.lower() in EXTENSIONS and not path.is_symlink() and path.is_file():
                stat = path.stat()
                yield str(path), (stat.st_size, stat.st_mtime_ns)


def inside(path, parent):
    return path == parent or parent in path.parents


class App:
    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        db = str(self.home / "library.sqlite")
        self.tasks = Tasks(db)
        self.files = Files(db)
        self.lock = threading.RLock()
        self.previews = threading.Semaphore(2)
        self.plan = None
        self.operation = {"state": "idle"}

        self._closing = False
        self._pickers = set()
        self._worker = None

    def _check_open(self):
        if self._closing:
            raise ValueError("留颜正在关闭")

    def _pick(self, kind):
        # Tk owns a separate main thread. Register each child under the same
        # lock used for shutdown, then wait without blocking the shutdown path.
        cmd = [sys.executable]
        if not getattr(sys, "frozen", False):
            cmd.append(str(Path(__file__).resolve().parent.parent / "launcher.py"))
        with tempfile.TemporaryDirectory() as tmp:
            result = Path(tmp) / "path.txt"
            with self.lock:
                self._check_open()
                child = subprocess.Popen(cmd + ["--pick", kind, str(result)])
                self._pickers.add(child)
            try:
                code = child.wait(timeout=600)
                if self._closing:
                    return ""
                if code:
                    raise ValueError("无法打开选择窗口，请重试")
                return result.read_text(encoding="utf8")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
                with self.lock:
                    self._pickers.discard(child)

    def close(self):
        """Stop accepting work before releasing the database and instance lock."""
        with self.lock:
            if self._closing:
                return
            self._closing = True
            self.plan = None
            pickers = tuple(self._pickers)
            worker = self._worker
        for child in pickers:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        try:
            self.tasks.close()
        finally:
            if worker is not None and not worker.daemon:
                worker.join()
            self.files.close()

    def busy_files(self):
        with self.lock:
            return self.busy() and self._worker is not None and not self._worker.daemon

    def busy(self):
        return self.operation["state"] == "running"

    def idle(self):
        if self.busy() or any(t["state"] in ACTIVE for t in self.tasks.list()):
            raise ValueError("请先等待当前任务完成，或暂停扫描")

    def picture(self, ident, large):
        item = self.tasks.get(ident)
        path = Path(item["path"])
        stat = path.stat()
        if path.is_symlink() or (stat.st_size, stat.st_mtime_ns) != (item["size"], item["mtime_ns"]):
            raise ValueError("照片已变化，请重新扫描")
        with self.previews, Image.open(path) as image:
            size = 3000 if large else 380
            image.draft("RGB", (size, size))
            image.thumbnail((size, size))
            output = io.BytesIO()
            ImageOps.exif_transpose(image).convert("RGB").save(output, format="JPEG", quality=90)
            return output.getvalue()

    def _prepare(self, p):
        self.plan = None
        action = p["action"]
        if action not in ("move", "copy", "rename"):
            raise ValueError("无效操作")
        rename = action == "rename"
        if rename and p.get("folderMode"):
            stamps = dict(folder_images(p["folder"], p.get("recursive", False)))
        else:
            task = next((t for t in self.tasks.list() if t["id"] == p["task"]), None)
            if not task or task["state"] != "done":
                raise ValueError("请先完成扫描")
            status = "face" if rename else "none"
            rows = self.tasks.selected(task["id"], status, p.get("ids"))
            stamps = {}
            entries = []
            if not rename:
                if not p.get("dest") or not Path(p["dest"]).is_dir():
                    raise ValueError("请先选择目标文件夹")
                dest = Path(p["dest"]).resolve()
                roots = [Path(root).resolve() for root in task["roots"]]
                if any(inside(dest, root) for root in roots):
                    raise ValueError("目标文件夹需位于扫描目录之外，防止重复扫描")
            for row in rows:
                path = Path(row["path"])
                stamp = row["size"], row["mtime_ns"]
                if rename:
                    stamps[str(path)] = stamp
                else:
                    root = Path(row["root"])
                    target = dest / (root.name or root.drive.rstrip(":")) / path.relative_to(root)
                    actual = target.resolve()
                    if not inside(actual, dest) or any(inside(actual, r) for r in roots):
                        raise ValueError("目标目录存在重定向，请另选空目录")
                    entries.append((str(path), str(target), stamp))
        if rename:
            pairs = rename_plan(list(stamps), p["nickname"], int(p["start"]), int(p["digits"]))
            entries = [(src, dst, stamps[src]) for src, dst in pairs]
        if not entries:
            raise ValueError("没有符合条件的图片，或图片已按此规则命名")
        token = secrets.token_hex(12)
        self.plan = token, action, entries
        return {"token": token, "count": len(entries), "examples": [e[:2] for e in entries[:50]]}

    def _start(self, label, count, work, *, download=False):
        op = self.operation = dict(
            state="running", label=label, count=count, done=0, failed=0, errors=[], current=""
        )

        def run():
            try:
                work(op)
            except Exception as exc:
                op["errors"].append(str(exc))
                op["failed"] += 1
            finally:
                self.files.close()
                op["state"] = "done"

        # Model downloads publish only verified files by atomic replacement.
        # A stalled network connection must not keep the process alive.
        self._worker = threading.Thread(target=run, daemon=download)
        self._worker.start()
        return True

    def _commit(self, token):
        if not self.plan or self.plan[0] != token:
            raise ValueError("预览已失效，请重新确认")
        batch, action, entries = self.plan
        self.plan = None

        def apply(op):
            for src, dst, stamp in entries:
                op["current"] = src
                try:
                    self.files.apply(src, dst, action, batch, *stamp)
                    op["done"] += 1
                except (ValueError, OSError) as exc:
                    op["failed"] += 1
                    if len(op["errors"]) < 50:
                        op["errors"].append(f"{src} · {exc}")

        return self._start(
            {"rename": "重命名", "move": "移动", "copy": "复制"}[action], len(entries), apply
        )

    def call(self, name, p):
        if name == "settings":
            file = self.home / "settings.json"
            with self.lock:
                self._check_open()
                if "save" in p:
                    tmp = file.with_suffix(".tmp")
                    tmp.write_text(json.dumps(p["save"]), encoding="utf8")
                    tmp.replace(file)
                return json.loads(file.read_text(encoding="utf8")) if file.exists() else {}
        if name == "list":
            return self.tasks.list()
        if name == "items":
            return self.tasks.items(p["task"], p["status"], p["page"], 48)
        if name == "history":
            try:
                return self.files.history()
            finally:
                self.files.close()
        if name == "operation":
            return self.operation.copy()
        if name == "models":
            return {"yunet": detect.model_info(), "scrfd": scrfd.info()}
        if name == "pick":
            return self._pick(p["kind"])
        if name == "export":
            path = self._pick("csv")
            if path:
                if Path(path).suffix.lower() != ".csv":
                    raise ValueError("请使用 .csv 后缀")
                with self.lock:
                    self._check_open()
                    self.tasks.export(p["task"], path)
            return path
        with self.lock:
            self._check_open()
            if name == "control" and p["action"] in ("pause", "stop"):
                return self.tasks.control(p["task"], p["action"])
            if name in ("deleteTask", "clearHistory"):
                if self.busy_files():
                    raise ValueError("请等待文件操作完成")
                self.plan = None
                if name == "deleteTask":
                    return self.tasks.delete(p.get("task"))
                return self.tasks.clear_history()
            self.idle()
            if name == "commit":
                return self._commit(p["token"])
            self.plan = None
            if name == "prepare":
                return self._prepare(p)
            if name == "undo":

                def undo(op):
                    result = self.files.undo(p["batch"])
                    op.update(
                        done=result["done"], failed=len(result["errors"]), errors=result["errors"][:50]
                    )

                return self._start("恢复", 0, undo)
            if name == "create":
                opts = dict(p["options"])
                if opts.get("engine", "auto") == "auto":
                    opts["engine"] = "scrfd" if scrfd.info()["ready"] else "yunet"
                if opts["engine"] == "scrfd" and not scrfd.info()["ready"]:
                    raise ValueError("请先到模型管理导入 SCRFD-10G，或改用自动选择")
                if not detect.model_info()["ready"]:
                    raise ValueError("内置模型校验失败，请先到模型管理修复")
                return self.tasks.create(p["roots"], p["excludes"], opts)
            if name == "control":
                return self.tasks.control(p["task"], p["action"])
            if name == "review":
                return self.tasks.review(p["task"], p["ids"], p["status"])
            if name == "retry":
                return self.tasks.retry(p["task"], p["ids"])
            if name == "model":
                engine = scrfd if p["engine"] == "scrfd" else detect
                if engine is scrfd and not p.get("authorized"):
                    raise ValueError("请确认已具备模型使用授权")
                if p.get("download"):
                    return self._start(
                        "下载并校验模型",
                        1,
                        lambda op: (engine.download_model(), op.update(done=1)),
                        download=True,
                    )
                return engine.import_model(p["path"])
            raise ValueError("未知操作")
