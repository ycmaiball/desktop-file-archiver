"""完整版本留存、恢复和跨模块行为。仅操作各测试自己的临时目录。"""
import hashlib
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from api import Api
import credentials
import db
import sample_gen
import version_store


class VersionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.box = self.root / "课堂资料"
        self.box.mkdir()
        for mock in (patch.object(db, "DB_PATH", str(self.root / "test.db")),
                     patch.object(credentials, "WindowsStore")):
            mock.start()
            self.addCleanup(mock.stop)
        self.app = Api()
        self.app._pick_folder = lambda: str(self.root)
        self.files = []
        self.app._pick_version_files = lambda multiple: [str(x) for x in self.files]

    def ok(self, result):
        self.assertTrue(result["ok"], result)
        return result

    def write(self, name="方案.txt", text="第一版"):
        path = self.box / name
        path.write_text(text, encoding="utf-8")
        self.files = [path]
        return path

    def save(self, mode="pick", doc=0, note="", selected=None, working=None):
        pending = self.ok(self.app.prepare_versions(mode, doc))
        return self.ok(self.app.save_versions(pending["token"],
                       selected if selected is not None else list(range(len(pending["files"]))),
                       pending["working"] if working is None else working, note))

    def library(self, doc=0):
        return self.ok(self.app.version_library(doc))

    def test_sample_order_dedup_and_diff(self):
        res = self.save("demo", note="送审稿")
        self.assertEqual((res["added"], res["skipped"]), (3, 1))
        third, second, first = self.library()["items"]
        self.assertEqual(third["note"], "送审稿")
        self.assertEqual([first["seq"], second["seq"], third["seq"]], [1, 2, 3])
        diff = self.ok(self.app.compare_versions(second["id"], third["id"]))
        self.assertEqual(diff["counts"], {"changed": 1, "added": 2, "removed": 0})
        self.assertIn("边界测试", diff["rows"][1]["right"])
        self.assertFalse(self.app.compare_versions(first["id"], first["id"])["ok"])

    def test_confirmation_rechecks_files_and_rolls_back_entire_batch(self):
        old = self.write("旧稿.md", "A")
        new = self.write("新版.md", "B")
        self.files = [old, new]
        prepared = self.ok(self.app.prepare_versions("pick"))
        Path(prepared["files"][1]["path"]).write_text("确认期间被替换", encoding="utf8")
        for _ in range(2):
            self.assertFalse(self.app.save_versions(prepared["token"], [0, 1], 1)["ok"])
        self.assertEqual(self.library()["bytes"], 0)
        self.assertEqual(self.library()["count"], 0)

    def test_working_choice_type_and_scope(self):
        old = self.write("草稿.md", "A")
        new = self.write("新版.txt", "B")
        self.files = [old, new]
        self.assertFalse(self.app.prepare_versions("pick")["ok"])
        self.files = [old]
        for selected, working in [([], 0), ([0], 1), ([-1], -1), ([0, 0], 0)]:
            r = self.ok(self.app.prepare_versions("pick"))
            self.assertFalse(self.app.save_versions(r["token"], selected, working)["ok"])
        self.assertFalse(self.app.save_versions(str(new), [0], 0)["ok"])
        self.assertEqual(self.library()["count"], 0)

    def test_finder_suggests_only_indexed_siblings_and_respects_selection(self):
        paths = sample_gen.generate_version_files(str(self.box))
        folder = Path(paths[0]).parent
        (folder / "不相干.md").write_text("x")
        (folder / "二叉树实验报告_v4.txt").write_text("x")
        self.app._pick_folder = lambda: str(folder)
        self.ok(self.app.index_folder(self.app.choose_source()["token"], False, False))
        item = self.ok(self.app.find_files("终版"))["items"][0]
        pending = self.ok(self.app.prepare_versions("finder", item["id"]))
        self.assertEqual(len(pending["files"]), 4)
        self.assertEqual(pending["working"], 3)
        self.ok(self.app.save_versions(pending["token"], [0, 3], 3))
        self.assertEqual(self.library()["count"], 2)
        self.ok(self.app.remove_index(1))
        self.assertEqual(self.library()["count"], 2)

    def test_manual_changes_and_repeated_contents(self):
        path = self.write()
        doc = self.save()["doc"]
        self.assertEqual(self.save("save", doc)["added"], 0)
        self.write(text="新正文")
        self.assertEqual(self.library()["active"]["state"], "changed")
        self.save("save", doc, "加了说明")
        self.write()
        self.save("save", doc)
        rows = self.library()["items"]
        self.assertEqual(self.library()["bytes"], rows[0]["size"] + rows[1]["size"])
        self.assertTrue(self.ok(self.app.compare_versions(rows[0]["id"], rows[2]["id"]))["same"])
        path.unlink()
        other = Api()
        other._pick_folder = lambda: str(self.box)
        self.assertEqual(other.version_library()["active"]["state"], "missing")
        restored = self.ok(other.restore_version(rows[1]["id"]))
        self.assertEqual(Path(restored["path"]).read_text(encoding="utf8"), "新正文")

    def test_restore_never_overwrites_and_checks_integrity(self):
        original = self.write()
        self.save()
        first = Path(self.ok(self.app.restore_version(1))["path"])
        first.write_text("不能覆盖", encoding="utf8")
        second = Path(self.ok(self.app.restore_version(1))["path"])
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_text(encoding="utf8"), "不能覆盖")
        self.assertEqual(original.read_bytes(), second.read_bytes())
        with self.app._versions._connect(write=True) as con:
            con.execute("UPDATE objects SET content=zeroblob(size)")
        before = set(self.root.iterdir())
        self.assertFalse(self.app.restore_version(1)["ok"])
        self.assertEqual(before, set(self.root.iterdir()))
        self.assertTrue(original.exists())

    def test_large_binary_and_empty_file_round_trip(self):
        path = self.write("样本.bin", "")
        self.save()
        path.write_bytes(b"\x01\x00" * 620000)
        self.save("save", 1)
        self.assertEqual(self.ok(self.app.compare_versions(1, 2))["mode"], "binary")
        self.assertEqual(Path(self.ok(self.app.restore_version(1))["path"]).stat().st_size, 0)
        copy = Path(self.ok(self.app.restore_version(2))["path"])
        self.assertEqual(hashlib.sha256(copy.read_bytes()).hexdigest(), self.library()["items"][0]["sha"])

    def test_image_previews_and_broken_document_fallback(self):
        from PIL import Image
        path = self.write("示例.png")
        Image.new("RGB", (80, 40), "red").save(path)
        self.save()
        Image.new("RGB", (80, 40), "green").save(path)
        self.save("save", 1)
        result = self.ok(self.app.compare_versions(1, 2))
        self.assertEqual(result["mode"], "images")
        self.assertNotEqual(result["left"], result["right"])
        self.write("资料.docx", "bad")
        self.save()
        self.write("资料.docx", "invalid zip")
        self.save("save", 2)
        self.assertEqual(self.ok(self.app.compare_versions(3, 4))["mode"], "binary")

    def test_office_and_pdf_diff(self):
        for ext, writer in [("docx", sample_gen._write_docx), ("pptx", sample_gen._write_pptx),
                            ("pdf", sample_gen._write_pdf)]:
            path = self.write("作业." + ext)
            versions = []
            for label in ("第一稿", "第二稿增加材料"):
                lines = [("图片", [label])] if ext == "pptx" else [label]
                self.assertTrue(writer(str(path), "报告", lines))
                if not versions:
                    doc = self.save()["doc"]
                else:
                    self.save("save", doc)
                versions.append(self.library(doc)["items"][0]["id"])
            diff = self.ok(self.app.compare_versions(*versions))
            self.assertEqual(diff["mode"], "text", ext)
            self.assertIn("增加材料", str(diff["rows"]))

    def test_diff_clips_long_documents_and_escapes_late_changes(self):
        self.write(text="首行\n" * 2001)
        self.save()
        self.write(text="不同的行\n" * 2001)
        self.save("save", 1)
        res = self.ok(self.app.compare_versions(1, 2))
        self.assertTrue(res["partial"])
        self.assertEqual(len(res["rows"]), 160)
        self.assertEqual(res["omitted"], 1840)

    def test_only_one_final_and_protected_removal(self):
        self.save("demo")
        self.ok(self.app.edit_version(2, "认可的稿子", True))
        self.ok(self.app.edit_version(1, "提交版", True))
        rows = self.library()["items"]
        self.assertEqual([x["final"] for x in rows], [0, 0, 1])
        self.assertFalse(self.app.remove_version(1, 1, 3)["ok"])
        self.assertFalse(self.app.remove_version(1, 2, 1)["ok"])
        self.ok(self.app.remove_version(1, 2, 3))
        self.assertEqual(self.library()["count"], 2)
        self.assertFalse(self.app.edit_version(1, "长" * 121, True)["ok"])

    def test_document_removal_does_not_remove_shared_bytes_or_source(self):
        one = self.write("文档1.txt")
        self.save()
        two = self.write("文档2.txt")
        self.save()
        self.assertEqual(self.library()["bytes"], one.stat().st_size)
        self.assertFalse(self.app.compare_versions(1, 2)["ok"])
        self.assertFalse(self.app.remove_version(1, 2, 1)["ok"])
        self.ok(self.app.remove_version(1, 0, 1))
        self.ok(self.app.restore_version(2))
        self.ok(self.app.remove_version(2, 0, 2))
        self.assertTrue(one.exists() and two.exists())
        self.assertEqual(self.library()["bytes"], 0)

    def test_auto_is_opt_in_avoids_duplicates_pauses_at_limit(self):
        self.write()
        self.save()
        path = self.write(text="自动留存的新内容")
        os.utime(path, (time.time() - 10,) * 2)
        self.assertEqual(self.ok(self.app.check_versions())["added"], 0)
        self.ok(self.app.version_auto(1, True))
        with patch.object(version_store, "AUTO_LIMIT", 1):
            result = self.ok(self.app.check_versions())
            self.assertEqual((result["added"], result["paused"]), (1, 1))
            self.assertEqual(self.library()["active"]["auto_save"], 0)
            self.assertFalse(self.app.version_auto(1, True)["ok"])
        self.assertEqual(self.library()["items"][0]["automatic"], 1)
        self.assertEqual(self.ok(self.app.check_versions())["added"], 0)

    def test_missing_auto_pause_and_relink(self):
        first = self.write()
        self.save()
        self.ok(self.app.version_auto(1, True))
        first.unlink()
        self.assertEqual(self.ok(self.app.check_versions())["paused"], 1)
        self.write("不同.pdf")
        self.assertFalse(self.app.prepare_versions("relink", 1)["ok"])
        last = self.write("新位置.txt", "改动")
        self.save("relink", 1)
        self.assertEqual(self.library()["active"]["path"], str(last))
        self.assertEqual(self.library()["active"]["auto_save"], 0)
        self.assertEqual(self.library()["count"], 2)

    def test_archive_and_rollback_follow_working_file(self):
        path = self.write()
        self.save()
        scan = self.ok(self.app.scan(str(self.box)))
        task = dict(file_id=scan["files"][0]["file_id"], action="move", confirmed_review=True,
                    target_folder="报告", new_filename="新名称.txt")
        res = self.ok(self.app.execute_archive(scan["revision"], [task]))
        self.assertEqual(self.library()["active"]["name"], "新名称.txt")
        self.assertEqual(self.library()["items"][0]["name"], path.name)
        self.ok(self.app.rollback(res["batch_id"]))
        self.assertEqual(self.library()["active"]["path"], str(path))

    def test_version_database_not_scanned_or_indexed(self):
        self.write()
        self.save()
        self.files = [Path(self.app._versions.path)]
        self.assertFalse(self.app.prepare_versions("pick")["ok"])
        self.assertEqual(self.ok(self.app.index_folder(self.app.choose_source()["token"], True, True))["added"], 1)
        self.assertEqual(len(self.ok(self.app.scan(str(self.root), True))["files"]), 1)


if __name__ == "__main__":
    unittest.main()
