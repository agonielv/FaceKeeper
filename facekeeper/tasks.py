"""Persistent background scans. A checkpoint includes both results and task counters."""

import csv
import json
import os
import sqlite3
import stat
from collections import Counter
from concurrent.futures import Future
from contextlib import closing, contextmanager
from datetime import datetime
from itertools import islice
from queue import SimpleQueue
from threading import Event, RLock, Thread, current_thread
from time import monotonic

EXTENSIONS = (
    ".jpg",
    ".jpeg",
    ".jpe",
    ".jfif",
    ".png",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".avif",
    ".heic",
    ".heif",
)
LABELS = {"face": "有脸", "none": "无脸", "maybe": "待确认", "error": "异常"}
FIELDS = "id,path,root,size,mtime_ns,status,score,boxes,error,manual,cached"
ACTIVE = ("running", "indexing")


def _item(row):
    result = dict(row)
    result["boxes"] = json.loads(result["boxes"])
    return result


def _chunks(iterable, size):
    iterator = iter(iterable)
    while group := list(islice(iterator, size)):
        yield group


def _path_list(paths):
    if not isinstance(paths, (list, tuple)):
        raise ValueError("请选择文件夹")
    return list(dict.fromkeys(os.path.realpath(path) for path in paths if path.strip()))


def _walk(roots, excludes, cancel, on_error):
    """Do not follow links, junctions or other directory reparse points."""
    for root in roots:
        if not os.path.isdir(root):
            raise FileNotFoundError(f"目录不可用：{root}")
        pending = [root]
        while pending:
            if cancel.is_set():
                return
            folder = pending.pop()
            key = os.path.normcase(folder)
            if any(key == e or key.startswith(os.path.join(e, "")) for e in excludes):
                continue
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if cancel.is_set():
                            return
                        try:
                            if entry.is_symlink() or os.path.isjunction(entry.path):
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                pending.append(entry.path)
                            elif os.path.splitext(entry.name)[1].lower() in EXTENSIONS and entry.is_file(
                                follow_symlinks=False
                            ):
                                yield entry.path, root
                        except OSError as exc:
                            on_error(exc)
            except OSError as exc:
                if folder == root:
                    raise
                on_error(exc)


def _snapshot(path):
    info = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("文件类型已改变")
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _recognize(path, options, previous, cancel):
    from .detect import detect

    snapshot = (0, 0, 0)
    try:
        snapshot = _snapshot(path)
        if previous and tuple(previous[:3]) == snapshot:
            return (*snapshot, *previous[3:], "", 1)
        result = detect(path, options, cancel=cancel)
        if _snapshot(path) != snapshot:
            raise ValueError("识别期间图片被修改，请重新识别")
        return (
            *snapshot,
            result["status"],
            result["score"],
            json.dumps(result["boxes"]),
            result.get("error") or "",
            0,
        )
    except Exception as exc:
        return (*snapshot, "error", 0, "[]", str(exc), 0)


@contextmanager
def _recognizers(workers, options, cancel):
    """Bounded batches of read-only workers, with no interpreter-exit join hook.

    ThreadPoolExecutor waits at process exit even after shutdown(wait=False).
    A stalled native decoder must not keep the desktop application alive.
    """
    jobs = SimpleQueue()

    def worker():
        while (job := jobs.get()) is not None:
            row, result = job
            if cancel.is_set():
                result.cancel()
                continue
            try:
                result.set_result(_recognize(row[1], options, row[2:], cancel))
            except Exception as exc:
                result.set_exception(exc)

    def recognize(group):
        pending = [(row, Future()) for row in group]
        for job in pending:
            jobs.put(job)
        return [(row, future.result()) for row, future in pending]

    threads = [Thread(target=worker, daemon=True) for _ in range(workers)]
    for thread in threads:
        thread.start()
    try:
        yield recognize
    finally:
        for _ in threads:
            jobs.put(None)
        for thread in threads:
            thread.join()


class Tasks:
    """One manager per application. Scans never write to source directories."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.lock = RLock()
        self.live = {}
        self.threads = set()
        with self._db() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY, roots TEXT, excludes TEXT, options TEXT,
                    state TEXT, indexed INTEGER DEFAULT 0, created TEXT,
                    total INTEGER DEFAULT 0, processed INTEGER DEFAULT 0,
                    face INTEGER DEFAULT 0, none INTEGER DEFAULT 0,
                    maybe INTEGER DEFAULT 0, error INTEGER DEFAULT 0,
                    elapsed REAL DEFAULT 0, cached INTEGER DEFAULT 0,
                    current TEXT DEFAULT '', message TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS photos (
                    id INTEGER PRIMARY KEY, task INTEGER, path TEXT, root TEXT,
                    size INTEGER, mtime_ns INTEGER, status TEXT DEFAULT 'pending',
                    score REAL DEFAULT 0, boxes TEXT DEFAULT '[]', error TEXT DEFAULT '',
                    manual INTEGER DEFAULT 0, cached INTEGER DEFAULT 0,
                    retry INTEGER DEFAULT 0, UNIQUE(task, path)
                );
                CREATE INDEX IF NOT EXISTS photos_status ON photos(task,status,id);
                CREATE INDEX IF NOT EXISTS photos_page ON photos(task,id);
                CREATE TABLE IF NOT EXISTS recognition_cache (
                    path TEXT PRIMARY KEY, config TEXT, size INTEGER,
                    mtime_ns INTEGER, ctime_ns INTEGER, status TEXT, score REAL, boxes TEXT
                );
                CREATE TABLE IF NOT EXISTS scan_ids (kind TEXT PRIMARY KEY, last_id INTEGER);
                INSERT OR IGNORE INTO scan_ids(kind,last_id) VALUES
                    ('tasks',(SELECT COALESCE(MAX(id),0) FROM tasks)),
                    ('photos',(SELECT COALESCE(MAX(id),0) FROM photos));
                UPDATE tasks SET state='paused', current=''
                    WHERE state IN ('running', 'indexing');
            """)

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.db_path, timeout=20)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=NORMAL")
            yield db

    @staticmethod
    def _reserve_ids(db, kind, count):
        # Older libraries have INTEGER PRIMARY KEY without AUTOINCREMENT. Keep
        # monotonic IDs across deletions without rebuilding a large photos table.
        last = db.execute(
            "UPDATE scan_ids SET last_id=last_id+? WHERE kind=? RETURNING last_id",
            (count, kind),
        ).fetchone()[0]
        return range(last - count + 1, last + 1)

    def create(self, roots, excludes, options):
        roots = _path_list(roots)
        excludes = _path_list(excludes)
        if not roots or not all(os.path.isdir(root) for root in roots):
            raise ValueError("请选择可读取的图片目录")
        options = dict(options)
        options["workers"] = min(8, max(1, int(options.get("workers", 2))))
        with self.lock:
            with self._db() as db:
                job = db.execute(
                    """
                    INSERT INTO tasks(id,roots,excludes,options,state,created)
                    VALUES(?,?,?,?,'indexing',?)""",
                    (
                        self._reserve_ids(db, "tasks", 1)[0],
                        json.dumps(roots),
                        json.dumps(excludes),
                        json.dumps(options),
                        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    ),
                ).lastrowid
            self._start(job)
        return job

    def _start(self, job):
        cancel = Event()
        self.live[job] = cancel

        def guarded_run():
            try:
                self._run(job, cancel)
            finally:
                with self.lock:
                    self.threads.discard(current_thread())

        thread = Thread(target=guarded_run, daemon=True)
        self.threads.add(thread)
        thread.start()

    def close(self):
        """Leave interrupted work resumable and release SQLite and decoder resources."""
        with self.lock:
            for task_id in list(self.live):
                self.control(task_id, "pause")
            threads = tuple(self.threads)
        # Allow cooperative cancellation to finish a native pass. Past this
        # deadline the daemon threads can only finish reading, never commit.
        deadline = monotonic() + 1.25
        for thread in threads:
            thread.join(timeout=max(0, deadline - monotonic()))

    def control(self, task_id, action):
        with self.lock:
            with self._db() as db:
                row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
                if not row or row["state"] == "done":
                    raise ValueError("任务已完成或不存在")
                if action == "resume" and row["state"] not in ACTIVE:
                    state = "running" if row["indexed"] else "indexing"
                elif action in ("pause", "stop"):
                    state = "paused" if action == "pause" else "stopped"
                else:
                    raise ValueError("不支持的操作")
                db.execute("UPDATE tasks SET state=?, current='' WHERE id=?", (state, task_id))
            if old := self.live.pop(task_id, None):
                old.set()
            if state in ACTIVE:
                self._start(task_id)

    def delete(self, task_id):
        if type(task_id) is not int or task_id < 1:
            raise ValueError("无效的任务编号")
        return self._remove_records(task_id)

    def clear_history(self):
        return self._remove_records(None)

    def _remove_records(self, task_id):
        """Remove only scan metadata, under the same lock used by resume and checkpoints."""
        with self.lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if task_id is None:
                where, args = "state IN ('done','stopped','error')", ()
            else:
                row = db.execute("SELECT state FROM tasks WHERE id=?", (task_id,)).fetchone()
                if not row:
                    raise ValueError("任务不存在或已删除")
                if row["state"] not in ("done", "stopped", "error", "paused"):
                    raise ValueError("请先暂停或停止正在扫描的任务")
                where, args = "id=?", (task_id,)
            db.execute(f"DELETE FROM photos WHERE task IN (SELECT id FROM tasks WHERE {where})", args)
            count = db.execute(f"DELETE FROM tasks WHERE {where}", args).rowcount
            return {"removed": count}

    def _run(self, job, cancel):
        with self.lock:
            if cancel.is_set():
                return
            with self._db() as db:
                row = db.execute("SELECT * FROM tasks WHERE id=?", (job,)).fetchone()
        start = monotonic() - row["elapsed"]
        warning = row["message"] if row["indexed"] else ""
        try:
            if not row["indexed"]:

                def record(exc):
                    nonlocal warning
                    warning = f"部分目录或文件无法读取，最近一次错误：{exc}"

                exclusions = [os.path.normcase(s) for s in json.loads(row["excludes"])]
                stream = _walk(json.loads(row["roots"]), exclusions, cancel, record)
                for group in _chunks(stream, 256):
                    with self.lock:
                        if cancel.is_set():
                            return
                        with self._db() as db:
                            ids = self._reserve_ids(db, "photos", len(group))
                            inserted = db.executemany(
                                "INSERT INTO photos(id,task,path,root) VALUES(?,?,?,?) "
                                "ON CONFLICT(task,path) DO NOTHING",
                                ((ident, job, path, root) for ident, (path, root) in zip(ids, group)),
                            ).rowcount
                            db.execute(
                                """UPDATE tasks SET total=total+?, elapsed=?, current=?
                                          WHERE id=?""",
                                (inserted, monotonic() - start, group[-1][0], job),
                            )
                with self.lock:
                    if cancel.is_set():
                        return
                    with self._db() as db:
                        db.execute(
                            """UPDATE tasks SET indexed=1,state='running',message=?
                                      WHERE id=?""",
                            (warning, job),
                        )
            self._scan(job, cancel, json.loads(row["options"]), start)
            state = "done"
        except Exception as exc:
            state = "error"
            warning = str(exc)
        with self.lock:
            if not cancel.is_set():
                with self._db() as db:
                    db.execute(
                        "UPDATE tasks SET state=?,current='',elapsed=?,message=? WHERE id=?",
                        (state, monotonic() - start, warning, job),
                    )
                self.live.pop(job, None)

    def _scan(self, job, cancel, options, start):
        from . import detect, scrfd

        if options.get("engine", "auto") == "auto":
            options["engine"] = "scrfd" if scrfd.info()["ready"] else "yunet"
        config = json.dumps(
            {
                "version": 2,
                "models": [detect.MODEL_SHA256, scrfd.MODEL_SHA256],
                "options": {k: v for k, v in options.items() if k not in ("workers", "device")},
            },
            sort_keys=True,
        )
        workers = options["workers"]
        with _recognizers(workers, options, cancel) as recognize:
            while not cancel.is_set():
                with self.lock:
                    if cancel.is_set():
                        return
                    with self._db() as db:
                        rows = db.execute(
                            """
                            SELECT p.id,p.path,c.size,c.mtime_ns,c.ctime_ns,c.status,c.score,c.boxes
                            FROM photos p LEFT JOIN recognition_cache c
                            ON c.path=p.path AND c.config=? AND p.retry=0
                            WHERE p.task=? AND p.status='pending' ORDER BY p.id LIMIT 128
                        """,
                            (config, job),
                        ).fetchall()
                        if not rows:
                            return
                        db.execute("UPDATE tasks SET current=? WHERE id=?", (rows[0][1], job))
                for group in _chunks(rows, workers):
                    if cancel.is_set():
                        return
                    completed = recognize(group)
                    counts = Counter(out[3] for _, out in completed)
                    cached = sum(out[-1] for _, out in completed)
                    with self.lock:
                        if cancel.is_set():
                            return
                        with self._db() as db:
                            for row, result in completed:
                                size, mtime, ctime, status, score, boxes, err, hit = result
                                db.execute(
                                    """UPDATE photos SET size=?,mtime_ns=?,status=?,score=?,
                                    boxes=?,error=?,cached=?,retry=0 WHERE id=?""",
                                    (size, mtime, status, score, boxes, err, hit, row[0]),
                                )
                                if not hit and status != "error":
                                    db.execute(
                                        """INSERT OR REPLACE INTO recognition_cache
                                        VALUES(?,?,?,?,?,?,?,?)""",
                                        (row[1], config, size, mtime, ctime, status, score, boxes),
                                    )
                            db.execute(
                                """UPDATE tasks SET processed=processed+?,face=face+?,
                                none=none+?,maybe=maybe+?,error=error+?,cached=cached+?,
                                current=?,elapsed=? WHERE id=?""",
                                (
                                    len(group),
                                    counts["face"],
                                    counts["none"],
                                    counts["maybe"],
                                    counts["error"],
                                    cached,
                                    group[-1][1],
                                    monotonic() - start,
                                    job,
                                ),
                            )

    def list(self):
        with self._db() as db:
            tasks = [dict(row) for row in db.execute("SELECT * FROM tasks ORDER BY id DESC")]
        for task in tasks:
            for key in ("roots", "excludes", "options"):
                task[key] = json.loads(task[key])
            rate = task["processed"] / max(task["elapsed"], 0.01)
            task["speed"] = round(rate, 2)
            task["eta"] = round((task["total"] - task["processed"]) / rate) if rate else 0
        return tasks

    @staticmethod
    def _filter(task_id, status):
        if status == "all":
            return "task=? AND status!='pending'", (task_id,)
        if status not in LABELS:
            raise ValueError("未知的图片分类")
        return "task=? AND status=?", (task_id, status)

    def items(self, task_id, status="all", page=1, limit=60):
        if not 1 <= limit <= 500 or page < 1:
            raise ValueError("页码或每页数量无效")
        where, args = self._filter(task_id, status)
        with self._db() as db:
            db.execute("BEGIN")  # Count and page must come from the same snapshot.
            total = db.execute("SELECT COUNT(*) FROM photos WHERE " + where, args).fetchone()[0]
            rows = db.execute(
                f"SELECT {FIELDS} FROM photos WHERE {where} ORDER BY id LIMIT ? OFFSET ?",
                (*args, limit, (page - 1) * limit),
            )
            return {"total": total, "items": [_item(row) for row in rows]}

    def get(self, item_id):
        with self._db() as db:
            row = db.execute(
                f"SELECT {FIELDS} FROM photos WHERE id=? AND status!='pending'", (item_id,)
            ).fetchone()
            if not row:
                raise ValueError("图片尚未识别或不存在")
            return _item(row)

    def selected(self, task_id, status, ids):
        where, args = self._filter(task_id, status)
        with self._db() as db:
            if ids is not None:
                db.execute("CREATE TEMP TABLE selection(id INTEGER PRIMARY KEY)")
                db.executemany("INSERT OR IGNORE INTO selection VALUES(?)", ((int(i),) for i in ids))
                where += " AND id IN (SELECT id FROM selection)"
            for row in db.execute(f"SELECT {FIELDS} FROM photos WHERE {where} ORDER BY id", args):
                yield _item(row)

    def review(self, task_id, ids, status):
        if status not in ("face", "none", "maybe"):
            raise ValueError("请选择有脸、无脸或待确认")
        self._change(task_id, ids, status)

    def retry(self, task_id, ids):
        self._change(task_id, ids, "pending")

    def _change(self, job, ids, status):
        retry = int(status == "pending")
        with self.lock:
            with self._db() as db:
                if not db.execute("SELECT 1 FROM tasks WHERE id=? AND state='done'", (job,)).fetchone():
                    raise ValueError("请等待扫描完成")
                if not ids:
                    raise ValueError("请先选择图片")
                changed = db.executemany(
                    """UPDATE photos SET status=?,manual=?,retry=?,cached=0
                    WHERE task=? AND id=? AND (status!='error' OR ?=1)""",
                    ((status, 1 - retry, retry, job, int(i), retry) for i in ids),
                ).rowcount
                if not changed:
                    raise ValueError("未找到可操作的图片，异常图片请重新识别")
                counts = Counter()
                cached = 0
                for kind, count, hits in db.execute(
                    "SELECT status,COUNT(*),SUM(cached) FROM photos WHERE task=? GROUP BY status", (job,)
                ):
                    counts[kind] = count
                    cached += hits
                db.execute(
                    """UPDATE tasks SET processed=total-?, face=?, none=?, maybe=?, error=?,
                    cached=?, state=? WHERE id=?""",
                    (
                        counts["pending"],
                        counts["face"],
                        counts["none"],
                        counts["maybe"],
                        counts["error"],
                        cached,
                        "running" if retry else "done",
                        job,
                    ),
                )
            if retry:
                self._start(job)

    def export(self, task_id, path):
        with open(path, "x", newline="", encoding="utf-8-sig") as file:
            writer = csv.writer(file)
            writer.writerow(["路径", "分类", "置信度", "人工审核", "异常"])
            for item in self.selected(task_id, "all", None):
                reason = item["error"]
                if reason.lstrip().startswith(("=", "+", "-", "@")):
                    reason = "'" + reason
                writer.writerow(
                    [
                        item["path"],
                        LABELS[item["status"]],
                        item["score"],
                        "是" if item["manual"] else "否",
                        reason,
                    ]
                )
