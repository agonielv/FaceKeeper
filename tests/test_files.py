import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from facekeeper.files import Files, rename_plan


class FileSafetyTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.album = self.root / "留颜"
        self.album.mkdir()

    def photo(self, name="照片.jpg", data=b"photo"):
        path = self.album / name
        path.write_bytes(data)
        return path

    def test_numbering_has_natural_order_and_skips_existing_files(self):
        x, y = self.photo("a10.jpg"), self.photo("a2.WEBP")
        first = self.photo("留颜_0001.jpg")
        self.photo("留颜_0003.jpg")  # outside selection
        self.assertEqual(
            rename_plan([str(x), str(y), str(first)], "", 1, 4),
            [
                (str(y), str(self.album / "留颜_0002.WEBP")),
                (str(x), str(self.album / "留颜_0004.jpg")),
            ],
        )

    def test_invalid_nickname_and_format_are_rejected(self):
        src = self.photo()
        for args in [("a:b", 1, 2), ("..", 1, 2), ("name", -1, 2), ("", 0, 999)]:
            with self.assertRaises(ValueError):
                rename_plan([str(src)], *args)

    def apply(self, src, dst, action, batch="batch"):
        self.db = str(self.root / "records.sqlite")
        self.files = Files(self.db)
        self.addCleanup(self.files.close)
        st = src.stat()
        return Path(self.files.apply(str(src), str(dst), action, batch, st.st_size, st.st_mtime_ns))

    def test_moved_file_restores_exact_bytes_after_restart(self):
        src = self.photo()
        dst = self.root / "无脸" / "留颜" / src.name
        self.assertEqual(self.apply(src, dst, "move"), dst)
        self.assertFalse(src.exists())
        self.assertEqual(dst.read_bytes(), b"photo")
        records = Files(self.db)
        self.addCleanup(records.close)
        self.assertEqual(records.history()[0]["remaining"], 1)
        self.assertEqual(records.undo("batch"), {"done": 1, "errors": []})
        self.assertEqual(src.read_bytes(), b"photo")
        self.assertFalse(dst.exists())
        self.assertEqual(records.history()[0]["remaining"], 0)
        self.assertEqual(records.undo("batch")["done"], 0)

    def test_copy_conflicts_and_undo_never_overwrite_or_remove_last_copy(self):
        src = self.photo()
        dst = self.root / "x.jpg"
        dst.write_bytes(b"existing")
        target = self.apply(src, dst, "copy")
        self.assertEqual(src.read_bytes(), b"photo")
        self.assertEqual(dst.read_bytes(), b"existing")
        self.assertEqual(target.read_bytes(), b"photo")
        src.unlink()
        self.assertTrue(self.files.undo("batch")["errors"])
        self.assertEqual(target.read_bytes(), b"photo")
        src.write_bytes(b"photo")
        self.assertEqual(self.files.undo("batch")["done"], 1)
        self.assertFalse(target.exists())
        self.assertEqual(dst.read_bytes(), b"existing")

    def test_previews_match_batch_rename_and_undo_is_retriable(self):
        inputs = [str(self.photo(name)) for name in ("B.jpg", "A.heic")]
        plan = rename_plan(inputs, "昵称", 7, 2)
        outputs = [self.apply(Path(src), Path(dst), "rename") for src, dst in plan]
        self.assertEqual([p.name for p in outputs], ["昵称_07.heic", "昵称_08.jpg"])
        self.assertEqual(rename_plan(list(map(str, outputs)), "昵称", 7, 2), [])
        occupied = self.photo("B.jpg", b"other")
        result = self.files.undo("batch")
        self.assertEqual((result["done"], len(result["errors"])), (1, 1))
        self.assertEqual(occupied.read_bytes(), b"other")
        self.assertEqual(outputs[1].read_bytes(), b"photo")
        occupied.unlink()
        self.assertEqual(self.files.undo("batch")["done"], 1)
        self.assertEqual(occupied.read_bytes(), b"photo")

    def test_changed_destination_even_with_same_size_and_time_is_never_touched(self):
        src = self.photo()
        dst = self.apply(src, self.root / "empty.jpg", "move")
        st = dst.stat()
        dst.write_bytes(b"other")
        os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertTrue(self.files.undo("batch")["errors"])
        self.assertEqual(dst.read_bytes(), b"other")
        self.assertFalse(src.exists())

    def test_rename_collision_or_changed_source_aborts_without_writes(self):
        src = self.photo()
        dst = self.photo("conflict.jpg", b"other")
        with self.assertRaises(ValueError):
            self.apply(src, dst, "rename")
        with self.assertRaises(ValueError):
            self.files.apply(str(src), str(dst), "move", "batch", 100, 0)
        self.assertEqual(src.read_bytes(), b"photo")
        self.assertEqual(dst.read_bytes(), b"other")
        self.assertEqual(self.files.history(), [])

    def test_windows_reserved_nickname_rejected_on_all_platforms(self):
        src = self.photo()
        with self.assertRaises(ValueError):
            rename_plan([str(src)], "CON.nickname", 1, 4)

    def test_partial_copy_never_publishes_or_leaves_truncated_images(self):
        src = self.photo()
        dst = self.root / "out" / src.name

        def run_out_of_space(reader, writer, length):
            writer.write(reader.read(2))
            raise OSError(errno.ENOSPC, "full")

        with patch("shutil.copyfileobj", run_out_of_space), self.assertRaises(OSError):
            self.apply(src, dst, "copy")
        self.assertEqual(src.read_bytes(), b"photo")
        self.assertEqual(list(dst.parent.iterdir()), [])

    def test_destination_claimed_during_copy_is_never_overwritten(self):
        src = self.photo()
        dst = self.root / "out" / src.name

        def collision(reader, writer, length):
            writer.write(reader.read())
            dst.write_bytes(b"other")

        with patch("shutil.copyfileobj", collision), self.assertRaises(FileExistsError):
            self.apply(src, dst, "copy")
        self.assertEqual(src.read_bytes(), b"photo")
        self.assertEqual(dst.read_bytes(), b"other")
        self.assertEqual(list(dst.parent.iterdir()), [dst])

    def test_cross_volume_source_unlink_denied_preserves_both_files(self):
        src = self.photo()
        dst = self.root / "out" / src.name
        publish = "rename" if os.name == "nt" else "link"
        real_publish, real_unlink = getattr(os, publish), Path.unlink

        def different_device(old, new):
            if old == src:
                raise OSError(errno.EXDEV, "cross volume")
            return real_publish(old, new)

        def cannot_remove(path, **kwargs):
            if path == src:
                raise PermissionError("busy")
            return real_unlink(path, **kwargs)

        with patch.object(os, publish, different_device), patch.object(Path, "unlink", cannot_remove):
            with self.assertRaises(PermissionError):
                self.apply(src, dst, "move")
        self.assertEqual(src.read_bytes(), b"photo")
        self.assertEqual(dst.read_bytes(), b"photo")

    def test_new_file_id_at_publication_requires_digest_check(self):
        from facekeeper import files

        src = self.photo()
        dst = self.root / "out" / src.name
        stamp = files._stamp

        def removable_id(path):
            dev, ino, size, modified = stamp(path)
            return dev, ino + int(path == dst), size, modified

        with (
            patch.object(files, "_stamp", removable_id),
            patch.object(files, "_digest", wraps=files._digest) as digest,
        ):
            self.apply(src, dst, "copy")
            self.assertTrue(any(args.args[0] == dst for args in digest.call_args_list))
            self.assertEqual(src.read_bytes(), dst.read_bytes())
            self.assertEqual(self.files.undo("batch")["done"], 1)
