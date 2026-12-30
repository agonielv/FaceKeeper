"""Lossless file operations and batch recovery. No image codecs involved."""

import errno
import hashlib
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
from collections import defaultdict
from pathlib import Path


def _natural(path):
    return [int(t) if i % 2 else t for i, t in enumerate(re.split(r"([0-9]+)", str(path).casefold()))]


def rename_plan(paths: list[str], nickname: str, start: int, digits: int) -> list[tuple[str, str]]:
    """Plan in-place names. Preserve existing numbered photos even on a second run."""
    if not (0 <= start <= 999999999 and 1 <= digits <= 12):
        raise ValueError("起始编号应在 0 至 999999999 之间，位数应在 1 至 12 之间")
    ordered = sorted(dict.fromkeys(map(Path, paths)), key=_natural)
    reserved = defaultdict(set)
    todo = []
    for src in ordered:
        name = nickname.strip() or src.parent.name
        if (
            not name
            or name.endswith(".")
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or re.match(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]) *\.", name, re.I)
            or len(name.encode("utf-16-le")) > 440
        ):
            raise ValueError("昵称过长或包含 Windows 文件名不允许的字符")
        group = name.casefold() if nickname.strip() else src.parent
        prefix = name + "_"
        tail = src.stem[len(prefix) :]
        if (
            src.stem[: len(prefix)].casefold() == prefix.casefold()
            and len(tail) >= digits
            and tail.isascii()
            and tail.isdigit()
        ):
            reserved[group].add(int(tail))
        else:
            todo.append((src, prefix, group))
    counters = defaultdict(lambda: start)
    plan = []
    for src, prefix, group in todo:
        number = counters[group]
        while True:
            dst = src.with_name(f"{prefix}{number:0{digits}d}{src.suffix}")
            if number not in reserved[group] and not os.path.lexists(dst):
                break
            number += 1
        counters[group] = number + 1
        plan.append((str(src), str(dst)))
    return plan


def _stamp(path):
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode):
        raise ValueError(f"仅支持普通文件：{path}")
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)


def _verify(path, stamp):
    if _stamp(path) != stamp:
        raise ValueError(f"文件已变化，请重新扫描：{path}")


def _digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def _verified_copy(src, dst, stamp, digest):
    """Only a newly created, byte-verified file can replace the source."""
    fd, name = tempfile.mkstemp(dir=dst.parent, prefix=".facekeeper-", suffix=".part")
    staged = Path(name)
    identity = None
    try:
        with os.fdopen(fd, "wb") as writer, src.open("rb") as reader:
            identity = staged.lstat()
            shutil.copyfileobj(reader, writer, length=1024 * 1024)
            writer.flush()
            os.fsync(writer.fileno())
        _verify(src, stamp)
        os.utime(staged, ns=(src.stat().st_atime_ns, stamp[-1]))
        target = _stamp(staged)
        if _digest(staged) != digest:
            raise ValueError(f"复制校验失败，保留原文件：{src}")
        _verify(staged, target)
        _verify(src, stamp)
        # Both calls fail if another process has claimed the final filename.
        if os.name == "nt":
            os.rename(staged, dst)
        else:
            os.link(staged, dst)
        # Some removable filesystems assign a new file ID on rename. Require
        # byte-for-byte verification again if the ID changed during publication.
        published = _stamp(dst)
        if published != target:
            if published[0] != target[0] or published[2:] != target[2:] or _digest(dst) != digest:
                raise ValueError(f"目标文件已变化，保留原文件：{src}")
            _verify(dst, published)
    finally:
        try:
            if identity and os.path.samestat(identity, staged.lstat()):
                staged.unlink()
        except OSError:
            # Renamed on Windows, or the temporary path is no longer accessible.
            pass


def _move(src, dst, stamp, digest):
    dst.parent.mkdir(parents=True, exist_ok=True)
    _verify(src, stamp)
    try:
        # Unlike POSIX rename, Windows rename never replaces an occupied target.
        if os.name == "nt":
            os.rename(src, dst)
            return
        os.link(src, dst)
        _verify(dst, stamp)
    except OSError as exc:
        if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
            raise
        _verified_copy(src, dst, stamp, digest)
    _verify(src, stamp)
    src.unlink()


def _available(target):
    candidate, n = target, 1
    while os.path.lexists(candidate):
        candidate = target.with_name(f"{target.stem} ({n}){target.suffix}")
        n += 1
    return candidate


class Files:
    """Persist intent before touching a photo. Each thread owns its connection."""

    def __init__(self, db_path: str):
        self.path = db_path
        self._local = threading.local()
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS file_journal (
                id INTEGER PRIMARY KEY, batch TEXT NOT NULL, action TEXT NOT NULL,
                src TEXT NOT NULL, dst TEXT NOT NULL, digest TEXT NOT NULL,
                created TEXT DEFAULT (datetime('now','localtime')),
                state TEXT DEFAULT 'pending', target_stamp TEXT
            );
            CREATE INDEX IF NOT EXISTS journal_batch ON file_journal(batch);
        """)

    @property
    def db(self):
        if not hasattr(self._local, "db"):
            self._local.db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            self._local.db.row_factory = sqlite3.Row
        return self._local.db

    def close(self):
        if hasattr(self._local, "db"):
            self._local.db.close()
            del self._local.db

    def apply(self, src: str, dst: str, action: str, batch: str, size: int, mtime_ns: int) -> str:
        src, dst = Path(src).absolute(), Path(dst).absolute()
        if action not in ("move", "copy", "rename"):
            raise ValueError("不支持的文件操作")
        if action == "rename":
            if src.parent != dst.parent or os.path.lexists(dst):
                raise ValueError(f"重命名目标已存在或不在原文件夹：{dst}")
        else:
            dst = _available(dst)
        stamp = _stamp(src)
        if stamp[2:] != (size, mtime_ns):
            raise ValueError(f"文件已变化，请重新扫描：{src}")
        digest = _digest(src)
        row = self.db.execute(
            "INSERT INTO file_journal(batch,action,src,dst,digest) VALUES (?,?,?,?,?)",
            (batch, action, str(src), str(dst), digest),
        ).lastrowid
        try:
            if action == "copy":
                dst.parent.mkdir(parents=True, exist_ok=True)
                _verified_copy(src, dst, stamp, digest)
            else:
                _move(src, dst, stamp, digest)
        except (ValueError, OSError):
            if os.path.lexists(src):
                self.db.execute("DELETE FROM file_journal WHERE id=?", (row,))
            raise
        self.db.execute(
            "UPDATE file_journal SET state='done',target_stamp=? WHERE id=?", (str(_stamp(dst)), row)
        )
        return str(dst)

    def history(self) -> list[dict]:
        return [
            dict(r)
            for r in self.db.execute("""
            SELECT batch, action, count(*) AS count, min(created) AS created,
                   sum(state != 'undone') AS remaining
            FROM file_journal GROUP BY batch ORDER BY max(id) DESC
        """)
        ]

    def undo(self, batch: str) -> dict:
        done, errors = 0, []
        for row in self.db.execute(
            """
                SELECT * FROM file_journal WHERE batch=? AND state != 'undone'
                ORDER BY id DESC""",
            (batch,),
        ):
            src, dst = Path(row["src"]), Path(row["dst"])
            try:
                stamp = _stamp(dst)
                if (
                    row["target_stamp"]
                    and row["target_stamp"] != str(stamp)
                    or _digest(dst) != row["digest"]
                ):
                    raise ValueError("目标已变化，保留现有文件")
                if row["action"] == "copy":
                    # Undo only our own verified duplicate, never the last good copy.
                    original = _stamp(src)
                    if not row["target_stamp"] or src.samefile(dst) or _digest(src) != row["digest"]:
                        raise ValueError("原文件已变化，保留副本")
                    _verify(src, original)
                    _verify(dst, stamp)
                    dst.unlink()
                else:
                    _move(dst, src, stamp, row["digest"])
                self.db.execute("UPDATE file_journal SET state='undone' WHERE id=?", (row["id"],))
                done += 1
            except (OSError, ValueError) as exc:
                errors.append(f"{dst}：{exc}")
        return {"done": done, "errors": errors}
