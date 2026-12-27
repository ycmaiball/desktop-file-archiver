"""仅使用临时目录和模拟接口的智能寻档回归。"""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import ai_client
from api import Api
import credentials
import db
import finder_index
import finder_query


class SearchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name).resolve()
        self.box = self.dir / "课程"
        self.box.mkdir()
        for mock in (patch.object(db, "DB_PATH", str(self.dir / "app.db")),
                     patch.object(credentials, "WindowsStore")):
            mock.start()
            self.addCleanup(mock.stop)
        self.app = Api()
        self.app._pick_folder = lambda: str(self.box)

    def ok(self, result):
        self.assertTrue(result["ok"], result)
        return result

    def write(self, name="附件.txt", text="二叉树的遍历"):
        path = self.box / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf8")
        return path

    def add(self, recursive=True, content=True, demo=False):
        ticket = self.ok(self.app.choose_source(demo))
        return self.ok(self.app.index_folder(ticket["token"], recursive, content))["source"]

    def find(self, text="", **opts):
        return self.ok(self.app.find_files(text, opts))["items"]

    def test_no_automatic_scan_and_one_use_ticket(self):
        self.write()
        self.ok(self.app.scan(str(self.box)))
        self.assertFalse(self.find())
        self.assertFalse(self.app.index_folder(str(self.box), True, True)["ok"])
        token = self.app.choose_source()["token"]
        self.ok(self.app.index_folder(token))
        self.assertFalse(self.app.index_folder(token)["ok"])
        self.assertEqual(len(self.find("附件")), 1)
        self.assertFalse(self.find("二叉树"))
        self.assertFalse(self.app.index_folder(self.app.choose_source()["token"])["ok"])

    def test_names_only_skips_content_links_hidden_ignored_and_subdirs(self):
        self.write()
        self.write(".隐藏.txt")
        self.write("测试.tmp")
        self.write("下级/笔记.txt")
        try:
            (self.box / "捷径.txt").symlink_to(self.box / "附件.txt")
        except OSError:
            pass
        with patch.object(finder_index, "_read", side_effect=AssertionError):
            self.add(False, False)
        self.assertEqual([f["name"] for f in self.find()], ["附件.txt"])

    def test_incremental_cleanup_and_reopen(self):
        old = self.write()
        removed = self.write("旧.txt", "整数")
        changed = self.write("练习.txt", "阶乘")
        source = self.add()
        self.app = Api()
        self.assertEqual(len(self.find("二叉树")), 1)
        changed.write_text("新的斐波那契数列", encoding="utf-8")
        removed.unlink()
        self.write("增量.cpp", "// 最短路径")
        with patch.object(finder_index, "_read", wraps=finder_index._read) as reader:
            res = self.ok(self.app.refresh_index(source))
            self.assertEqual(reader.call_count, 2)
        for key in ("added", "changed", "unchanged", "removed"):
            self.assertEqual(res[key], 1)
        self.assertFalse(self.find("阶乘"))
        self.assertFalse(self.find("整数"))
        self.assertEqual(len(self.find("最短路径")), 1)
        self.assertEqual(len(self.find("斐波那契")), 1)
        self.ok(self.app.remove_index(source))
        self.assertFalse(self.find("二叉树"))
        self.assertTrue(old.exists())
        self.assertTrue(changed.exists())

    def test_cancellation_rolls_back_while_search_sees_previous_data(self):
        self.write()
        src = self.add()
        self.write("第二份.txt", "目标短语")
        reading, finish = threading.Event(), threading.Event()
        result = {}

        def pause(_):
            reading.set()
            finish.wait(5)
            return "目标短语"

        with patch.object(finder_index, "_read", pause):
            worker = threading.Thread(target=lambda: result.update(self.app.refresh_index(src)))
            worker.start()
            try:
                self.assertTrue(reading.wait(3))
                self.assertEqual(len(self.find()), 1)
                self.assertFalse(self.app.remove_index(src)["ok"])
                self.assertTrue(self.app.index_progress(True)["busy"])
            finally:
                finish.set()
                worker.join(5)
        self.assertTrue(result["cancelled"])
        self.assertFalse(self.find("目标短语"))
        self.assertFalse(self.app.index_progress()["busy"])

    def test_unavailable_root_keeps_index(self):
        self.write()
        src = self.add()
        self.box.rename(self.dir / "已移动")
        self.assertFalse(self.app.refresh_index(src)["ok"])
        self.assertTrue(self.find()[0]["stale"])
        self.ok(self.app.remove_index(src))

    def test_demo_queries_and_related_evidence(self):
        with patch.object(ai_client, "chat_completion", side_effect=AssertionError):
            self.add(demo=True)
            self.assertEqual(len(self.find()), 7)
            report, = self.find("帮我找上个月写的有关二叉树的实验报告")
            self.assertEqual(report["ext"], ".docx")
            self.assertIn("二叉树", report["excerpt"])
            self.assertEqual(self.find("找一下老师上周发的人工智能课件")[0]["ext"], ".pptx")
            self.assertEqual(self.find("我之前保存的那张蓝色背景的活动海报在哪里？")[0]["ext"], ".png")
            self.assertEqual(len(self.find("二叉树", kind="代码")), 1)
            other = self.ok(self.app.related_files(report["id"]))["items"]
            self.assertEqual({f["ext"] for f in other}, {".md", ".py", ".txt", ".pptx"})
            self.assertTrue(all(f["reasons"] and f["id"] != report["id"] for f in other))
            self.assertEqual(len(self.find("期望输出")), 1)

    def test_date_language_leap_day_boundary_and_manual_override(self):
        today = datetime(2024, 3, 1, 19, 10)
        parse = finder_query.parse
        self.assertEqual(parse("上个月", now=today)["bounds"], ["2024-02-01 00:00", "2024-03-01 00:00"])
        self.assertEqual(parse("上周", now=today)["bounds"][0], "2024-02-19 00:00")
        self.assertEqual(parse("上周", period="今天", now=today)["bounds"][0], "2024-03-01 00:00")
        self.assertEqual(parse("最近七天", now=today)["bounds"][0], "2024-02-24 00:00")
        self.assertEqual(parse("2023年12月", now=today)["bounds"][1], "2024-01-01 00:00")
        self.assertEqual(parse("2025年", now=today)["bounds"][1], "2026-01-01 00:00")
        self.assertEqual(parse("找出与数智编程期末作业有关的所有文件。")["terms"], ["数智编程", "期末作业"])
        self.assertEqual(parse("“今天的课件”")["terms"], ["今天的课件"])

    def test_filenames_folder_short_terms_excerpt_and_pagination(self):
        for i in range(22):
            self.write(f"高数/题目{i}.txt", "段" * 1000 + "积分常数" + "尾" * 200)
        self.write("积分常数.txt", "Hello World!")
        self.add()
        hits = self.find("积分")
        self.assertEqual(hits[0]["name"], "积分常数.txt")
        self.assertIn("积分", hits[1]["excerpt"])
        self.assertLess(len(hits[1]["excerpt"]), 130)
        self.assertNotIn("body", hits[1])
        self.assertEqual(len(self.find("高数 积分常数")), 20)
        more = self.ok(self.app.find_files("积分", page=2))
        self.assertEqual(len(more["items"]), 3)
        self.assertFalse({f["id"] for f in hits}.intersection(f["id"] for f in more["items"]))
        self.assertEqual(len(self.find("HELLO .txt")), 1)
        self.assertFalse(self.find("积分", kind="表格"))
        self.assertFalse(self.find('xyz OR "abc" NEAR ***'))
        self.assertTrue(self.app.find_files('"\u0027%"')["ok"])

    def test_different_sources_and_no_recursive_overlap(self):
        self.write()
        first = self.add()
        child = self.box / "下级"
        child.mkdir()
        self.app._pick_folder = lambda: str(child)
        self.assertFalse(self.app.index_folder(self.app.choose_source()["token"])["ok"])
        self.box = self.dir / "别的课程"
        self.write()
        self.app._pick_folder = lambda: str(self.box)
        second = self.add()
        self.assertEqual(len(self.find()), 2)
        self.assertEqual(self.find(source=first)[0]["source"], first)
        self.ok(self.app.remove_index(second))
        self.assertEqual(len(self.find()), 1)

    def test_ai_expansion_only_requested_words_no_paths_or_bodies(self):
        self.write("私人材料.txt", "私有正文 机器学习基础")
        self.add()
        endpoint, model = "http://localhost:11434/v1", "test-model"
        self.ok(self.app.save_settings({"api_base_url": endpoint, "model_name": model}))
        with patch.object(ai_client, "chat_completion", return_value='{"keywords":["机器学习","弱*","机器学习"]}') as chat:
            self.assertFalse(self.app.expand_search("ML", endpoint, "changed")["ok"])
            chat.assert_not_called()
            words = self.ok(self.app.expand_search("ML", endpoint, model))["words"]
            self.assertEqual(words, ["机器学习"])
            messages = chat.call_args.args[1]
            self.assertEqual(messages[-1]["content"], "ML")
            for private in ("私人材料", "私有正文", str(self.dir)):
                self.assertNotIn(private, json.dumps(messages, ensure_ascii=False))
            item, = self.ok(self.app.find_files("ML", {}, words))["items"]
            self.assertIn("AI 扩展", item["reasons"][0])
            chat.return_value = "???"
            self.assertFalse(self.app.expand_search("ML", endpoint, model)["ok"])
            chat.side_effect = ai_client.AIError("offline")
            self.assertFalse(self.app.expand_search("ML", endpoint, model)["ok"])
            self.assertEqual(len(self.find("机器学习")), 1)

    def test_recheck_file_before_open_and_no_launch_of_code(self):
        path = self.write()
        self.write("程序.py")
        self.add()
        with patch.object(self.app, "open_file", return_value={"ok": True}) as opened, \
                patch.object(self.app, "reveal_file", return_value={"ok": True}) as reveal:
            res = self.find("附件")[0]
            self.ok(self.app.visit_result(res["id"]))
            opened.assert_called_once_with(str(path))
            code = self.find("代码")[0]
            self.assertFalse(self.app.visit_result(code["id"])["ok"])
            self.ok(self.app.visit_result(code["id"], True))
            reveal.assert_called_once()
            path.write_text("新的文件", encoding="utf8")
            self.assertFalse(self.app.visit_result(res["id"])["ok"])
            self.assertFalse(self.app.related_files(res["id"])["ok"])
            self.assertFalse(self.find("附件")[0]["excerpt"])
            self.assertEqual(opened.call_count, 1)

    def test_archive_and_rollback_follow_identity_and_scope(self):
        original = self.write()
        self.add()
        identity = self.find()[0]["id"]
        scan = self.ok(self.app.scan(str(self.box)))
        task = dict(file_id=scan["files"][0]["file_id"], action="move", confirmed_review=True,
                    target_folder="复习", new_filename="前序笔记.txt")
        moved = self.ok(self.app.execute_archive(scan["revision"], [task]))
        self.assertEqual(moved["moved"], 1)
        self.assertEqual(self.find("复习")[0]["id"], identity)
        self.assertEqual(self.find("二叉树")[0]["name"], "前序笔记.txt")
        self.assertFalse(self.find("附件"))
        self.ok(self.app.rollback(moved["batch_id"]))
        self.assertEqual(self.find("附件")[0]["path"], str(original))
        self.assertFalse(self.find("前序笔记"))

    def test_scan_and_search_index_do_not_include_each_other(self):
        self.app._pick_folder = lambda: str(self.dir)
        self.write()
        self.add()
        self.assertEqual([r["name"] for r in self.find()], ["附件.txt"])
        result = self.ok(self.app.scan(str(self.dir), True))
        self.assertEqual([r["name"] for r in result["files"]], ["附件.txt"])

    def test_fallback_when_fts_unavailable_and_broken_docx(self):
        self.write("失效.docx", "损坏的文件")
        self.write()
        self.add()
        self.app._finder.fts = False
        self.assertEqual(len(self.find("二叉树")), 1)
        self.assertEqual(self.find("失效")[0]["excerpt"], "")


if __name__ == "__main__":
    unittest.main()
