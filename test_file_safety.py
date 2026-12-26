"""只在专用临时目录测试真实文件，保留其他文件和原数据库。"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import db
import organizer
import scanner


class SafetyCase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "课件 收件箱"
        self.root.mkdir()
        db_path = patch.object(db, "DB_PATH", str(self.root.parent / "test.db"))
        db_path.start()
        self.addCleanup(db_path.stop)
        db.init_db()
        self.fid = db.upsert_folder(str(self.root))["id"]

    def source(self, name="归档测试.txt", folder=""):
        f = self.root / folder / name
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_text("未经改动的文件", encoding="utf8")
        return f

    def submit(self, path, target="课件", **extras):
        item = dict(path=str(path), target_folder=target, new_filename=path.name)
        item.update(extras)
        return organizer.execute_archive(self.fid, str(self.root), [item])

    def test_repeat_does_not_rename(self):
        f = self.source(folder="课件")
        for auto in ("1", "0"):
            db.save_settings({"auto_rename": auto})
            result = self.submit(f)
            self.assertEqual((result["moved"], result["skipped"], result["failed"]), (0, 1, 0))
            self.assertEqual(list(f.parent.iterdir()), [f])

    def test_keep_existing_folder(self):
        f = self.source()
        directory = self.root / "课件"
        directory.mkdir()
        result = self.submit(f, "课件/知识点")
        self.assertEqual(organizer.rollback_batch(result["batch_id"])["restored"], 1)
        self.assertTrue(directory.is_dir())
        self.assertFalse((directory / "知识点").exists())

    def test_retry_occupied(self):
        for single in (False, True):
            f = self.source()
            batch = self.submit(f)["batch_id"]
            op = db.list_operations(batch)[0]
            with patch.object(organizer, "_move_file", side_effect=PermissionError()):
                blocked = organizer.rollback_batch(batch)
            self.assertEqual((blocked["failed"], blocked["remaining"]), (1, 1))
            self.assertEqual(db.list_batches()[0]["retry_count"], 1)
            rb = (organizer.rollback_single_operation(op["id"]) if single
                  else organizer.rollback_batch(batch))
            self.assertEqual((rb["restored"], rb["remaining"], rb["status"]), (1, 0, "rolled_back"))
            self.assertTrue(f.is_file())
            self.assertFalse(organizer.rollback_single_operation(op["id"])["ok"])

    def test_replacement_is_not_restored(self):
        f = self.source()
        result = self.submit(f)
        dest = Path(result["results"][0]["new_path"])
        dest.rename(dest.with_suffix(".old"))
        dest.write_text("另一份", encoding="utf8")
        rb = organizer.rollback_batch(result["batch_id"])
        self.assertEqual((rb["restored"], rb["failed"]), (0, 1))
        self.assertIn("替换", rb["results"][0]["error"])
        self.assertEqual(dest.read_text(encoding="utf8"), "另一份")
        self.assertFalse(f.exists())

    def test_stale_preview(self):
        f = self.source()
        old = scanner.identity(f)
        f.write_text("已改", encoding="utf8")
        self.assertEqual(self.submit(f, identity=old)["failed"], 1)
        self.assertTrue(f.exists())

    def test_reject_extension_change(self):
        f = self.source()
        self.assertEqual(self.submit(f, new_filename="报告.exe")["failed"], 1)
        self.assertTrue(f.exists())

    def test_recover_interrupted_move(self):
        f = self.source()
        sig = scanner.identity(f)
        other = f.with_name("新位置.txt")
        batch = db.create_batch(self.fid, 1)
        oid = db.add_operation(batch, str(f), str(other), "旧位置", "", op_status="moving",
                               file_identity=sig)
        f.rename(other)
        organizer.recover_pending()
        self.assertEqual(db.get_operation(oid)["op_status"], "moved")
        self.assertEqual(organizer.rollback_batch(batch)["restored"], 1)
        self.assertTrue(f.exists())


if __name__ == "__main__":
    unittest.main()
