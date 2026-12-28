"""端到端数据边界与操作回归。只使用临时库、虚构文件和回环模拟服务。"""
import datetime as dt
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import ai_client as ai
from api import Api
import credentials
import db
import planner
import sample_gen
import scanner


def move(fid, folder="课堂", name=""):
    return {"file_id": fid, "target_folder": folder, "new_filename": name,
            "action": "move", "reason": "课程知识点"}


def reply(*items):
    return json.dumps({"items": items}, ensure_ascii=False)


def ask(tool, *ids):
    return json.dumps({"requests": [{"tool": tool, "file_ids": ids}]})


class Vault(dict):
    def read(self, name):
        return self.get(name, "")

    def write(self, name, key):
        self[name] = key

    def delete(self, name):
        self.pop(name, None)


class ConnectionProbeTests(unittest.TestCase):
    def setUp(self):
        self.settings = {"api_base_url": "https://api.deepseek.com/v1/",
                         "model_name": "deepseek-flash"}
        patcher = patch.object(ai.requests.Session, "post")
        self.post = patcher.start()
        self.addCleanup(patcher.stop)
        self.post.return_value.status_code = 200
        self.post.return_value.json.return_value = self.answer()

    @staticmethod
    def answer(text="正常", finish="stop"):
        return {"choices": [{"message": {"content": text}, "finish_reason": finish}],
                "usage": {"completion_tokens_details": {"reasoning_tokens": 20}}}

    def test_deepseek_probes_only(self):
        self.settings.update(vision_enabled="1", vision_model="vision")
        result = ai.test_connection(self.settings)
        self.assertTrue(result["ok"])
        self.assertEqual(self.post.call_count, 2)
        for call, name in zip(self.post.call_args_list, ("deepseek-flash", "vision")):
            payload = call.kwargs["json"]
            self.assertEqual(payload["model"], name)
            self.assertGreaterEqual(payload["max_tokens"], 512)
            self.assertEqual(payload["thinking"], {"type": "disabled"})
        ai.chat_completion(self.settings, [], max_tokens=ai.TEXT_MAX_TOKENS)
        normal = self.post.call_args.kwargs["json"]
        self.assertNotIn("thinking", normal)
        self.assertEqual(normal["max_tokens"], 8000)

    def test_other_providers_do_not_get_vendor_parameters(self):
        self.settings["api_base_url"] = "https://api.deepseek.com.example.org/v1"
        self.assertTrue(ai.test_connection(self.settings)["ok"])
        self.assertNotIn("thinking", self.post.call_args.kwargs["json"])

    def test_empty_or_truncated_is_not_a_connection_failure_or_success(self):
        for text, finish in (("", "length"), ("正", "length"), (None, "stop")):
            self.post.return_value.json.return_value = self.answer(text, finish)
            result = ai.test_connection(self.settings)
            self.assertFalse(result["ok"])
            self.assertTrue(result["warning"])
            self.assertIn("接口已响应", result["message"])
            self.assertNotIn("JSON", result["message"])
            self.assertNotIn("文件数", result["message"])

    def test_vision_failure_does_not_hide_text_success(self):
        self.settings["vision_enabled"] = "1"
        self.post.return_value.json.side_effect = [self.answer(), self.answer("", "length")]
        result = ai.test_connection(self.settings)
        self.assertTrue(result["warning"])
        self.assertIn("文本模型连接成功", result["message"])
        self.assertIn("视觉测试未通过", result["message"])

    def test_invalid_key_still_fails_without_retry(self):
        self.post.return_value.status_code = 401
        result = ai.test_connection(self.settings)
        self.assertFalse(result["ok"])
        self.assertFalse(result.get("warning"))
        self.assertIn("401", result["message"])
        self.post.assert_called_once()


class ReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.box = self.dir / "私有目录"
        self.box.mkdir()
        self.store = Vault()
        for mock in (patch.object(db, "DB_PATH", str(self.dir / "app.db")),
                     patch.object(credentials, "WindowsStore", return_value=self.store)):
            mock.start()
            self.addCleanup(mock.stop)
        self.app = Api()
        self.ok(self.app.save_settings({"api_base_url": "http://127.0.0.1:11434/v1",
                                        "model_name": "demo-local"}))

    def ok(self, result):
        self.assertTrue(result["ok"], result)
        return result

    def write(self, name="附件.txt", text="课程笔记"):
        path = self.box / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, encoding="utf8")
        return path

    def scan(self):
        self.preview = self.ok(self.app.scan(str(self.box), True))
        self.rev = self.preview["revision"]
        self.ids = [f["file_id"] for f in self.preview["files"]]
        return self.preview

    def prepare(self, mode="summary", text="", ids=None, vision=False):
        return self.ok(self.app.prepare_analysis(
            self.rev, self.ids if ids is None else ids, text, mode, vision))

    def analyze(self, outputs, **kw):
        info = self.prepare(**kw)
        with patch.object(ai, "chat_completion", side_effect=outputs):
            result = self.ok(self.app.analyze(info["token"]))
        self.rev = result["revision"]
        return result

    def test_no_file_content_on_scan_and_no_hidden_subdirectory(self):
        self.write("a.txt")
        self.write(".cache/隐藏文件.txt")
        self.write("b.png", "非真实图片")
        self.app.save_settings({"vision_enabled": True})
        with patch.object(scanner, "extract_text") as body, patch.object(scanner, "make_thumbnail_data_url") as thumb:
            files = self.scan()["files"]
            body.assert_not_called()
            thumb.assert_not_called()
        self.assertEqual([f["name"] for f in files], ["a.txt", "b.png"])
        self.assertNotIn("identity", files[0])
        self.assertNotIn("summary", files[0])

    def test_names_only_excludes_metadata_rules_paths_and_other_files(self):
        self.write("A.txt", "绝密正文")
        self.write("B.txt", "其他正文")
        self.ok(self.app.add_rule("本地偏好", "keyword", "资料"))
        self.scan()
        req = self.prepare("names", ids=["f1"], vision=True)
        self.assertFalse(req["vision"])
        with patch.object(ai, "chat_completion", return_value=reply(move("f1"))) as chat:
            self.ok(self.app.analyze(req["token"]))
            raw = chat.call_args.args[1][-1]["content"]
            body = json.loads(raw.splitlines()[-1])
            self.assertEqual(body["files"], [{"name": "A.txt", "file_id": "f1"}])
            for value in ("B.txt", "绝密正文", "本地偏好", "私有目录", "size_text", "mtime"):
                self.assertNotIn(value, raw)
            self.assertFalse(self.app.analyze(req["token"])["ok"])
            self.assertEqual(chat.call_count, 1)

    def test_only_requested_ids_and_500_characters_in_second_round(self):
        self.write("A.txt", "知" * 510 + "未授权尾段")
        self.write("B.txt", "未授权文件")
        self.scan()
        req = self.prepare(ids=["f1"])
        answers = [ask("read_summary", "f1", "f2", "f1", "../a.txt"), reply(move("f1"))]
        with patch.object(ai, "chat_completion", side_effect=answers) as chat:
            res = self.ok(self.app.analyze(req["token"]))
            raw = chat.call_args.args[1][-1]["content"]
            evidence = json.loads(raw.splitlines()[-1])["evidence"]
            self.assertEqual(evidence, {"f1": {"summary": "知" * 500}})
            self.assertEqual(res["usage"], {"summaries": 1, "rounds": 2})
            self.assertNotIn("未授权", raw)
            self.assertTrue(self.box.joinpath("A.txt").is_file())

    def test_http_roundtrip_no_redirect_no_proxy_for_localhost(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append((self.path, payload["model"]))
                if len(received) > 1:
                    self.send_response(307)
                    self.send_header("Location", "/unused")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                msg = {"message": {"content": reply(move("f1"))}}
                self.wfile.write(json.dumps({"choices": [msg]}).encode())

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
            worker.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}/v1"
                self.ok(self.app.save_settings({"api_base_url": base}))
                self.write()
                self.scan()
                with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:1", "NO_PROXY": ""}):
                    res = self.ok(self.app.analyze(self.prepare("local")["token"]))
                    self.rev = res["revision"]
                    self.assertFalse(self.app.analyze(self.prepare("local")["token"])["ok"])
                self.assertEqual(received, [("/v1/chat/completions", "demo-local")] * 2)
            finally:
                server.shutdown()
                worker.join()

    def test_changed_files_settings_and_expired_permission_block_before_send(self):
        f = self.write()
        self.scan()
        with patch.object(ai, "chat_completion") as chat:
            req = self.prepare()
            self.app.save_settings({"model_name": "另一个模型"})
            self.assertFalse(self.app.analyze(req["token"])["ok"])
            with patch("review_session.time.monotonic", return_value=0):
                req = self.prepare()
            with patch("review_session.time.monotonic", return_value=301):
                self.assertFalse(self.app.analyze(req["token"])["ok"])
            req = self.prepare()
            f.write_text("预览之后改写了文件", encoding="utf8")
            self.assertFalse(self.app.analyze(req["token"])["ok"])
            chat.assert_not_called()

    def test_old_revision_cannot_move_or_authorize(self):
        self.write()
        self.scan()
        old = self.rev
        self.scan()
        self.assertFalse(self.app.execute_archive(old, [move("f1")])["ok"])
        self.assertFalse(self.app.prepare_analysis(old, ["f1"], "", "names")["ok"])
        for items in ([], [move("f9")], [move("f1"), move("f1")], [move("f1", "../逃逸")],
                      [move("f1", name="未授权.exe")]):
            self.assertFalse(self.app.execute_archive(self.rev, items)["ok"])
        self.assertEqual(db.list_batches(), [])

    def test_time_filter_precedes_request_and_blocks_move(self):
        old = self.write("A.txt")
        os.utime(old, (1000, 1000))
        self.write("B.txt")
        self.scan()
        info = self.prepare(text="只整理最近 7 天")
        self.assertEqual(info["names"], ["B.txt"])
        self.assertEqual(info["outside"], 1)
        with patch.object(ai, "chat_completion", return_value=reply(move("f2"))) as chat:
            res = self.ok(self.app.analyze(info["token"]))
            self.assertNotIn("A.txt", chat.call_args.args[1][-1]["content"])
        self.assertFalse(self.app.execute_archive(res["revision"], [move("f1")])["ok"])
        self.assertTrue(old.exists())

    def test_empty_date_range_does_not_request_model(self):
        old = self.write()
        os.utime(old, (1000, 1000))
        self.scan()
        req = self.prepare(text="今天")
        self.assertEqual(req["max_rounds"], 0)
        with patch.object(ai, "chat_completion") as chat:
            res = self.ok(self.app.analyze(req["token"]))
            self.assertEqual(res["items"][0]["action"], "ignore")
            chat.assert_not_called()

    def test_retry_and_local_fallback_preserve_date_exclusions(self):
        old = self.write("A.txt")
        os.utime(old, (1000, 1000))
        self.write("B.txt")
        self.scan()
        with patch.object(ai, "chat_completion", side_effect=ai.AIError("不可用")):
            for _ in range(2):
                info = self.prepare(text="本周")
                self.assertFalse(self.app.analyze(info["token"])["ok"])
                self.assertFalse(self.app.execute_archive(self.rev, [move("f2")])["ok"])
        local = self.ok(self.app.local_analyze(self.rev))
        self.assertEqual([it["action"] for it in local["items"]], ["ignore", "move"])
        self.assertFalse(self.app.execute_archive(local["revision"], [move("f1")])["ok"])

    def test_malformed_duplicate_and_missing_items_are_held(self):
        for i in range(8):
            self.write(f"文件{i}.txt")
        self.scan()
        values = [move("f1"), move("f1"), move("f2", "../错误"), move("f3", name="x.exe"),
                  move("f4", ["类型错误"]), {"file_id": "f5", "target_folder": "缺动作"},
                  {"file_id": "f6", "action": "delete"}, move("f8"), move("f9")]
        result = self.analyze([reply(*values)])
        self.assertEqual([it["action"] for it in result["items"]], ["review"] * 7 + ["move"])
        self.assertFalse(self.app.execute_archive(self.rev, [move("f5")])["ok"])
        self.ok(self.app.execute_archive(self.rev, [dict(move("f5"), confirmed_review=True)]))

    def test_verified_duplicates_only_send_related_ids(self):
        old = self.write("A.txt", "完全一致")
        os.utime(old, (123, 123))
        self.write("B.txt", "完全一致")
        self.write("C.txt", "完全不同")
        self.scan()
        outputs = [ask("compare_content", *self.ids), reply(*(move(i) for i in self.ids))]
        with patch.object(ai, "chat_completion", side_effect=outputs) as chat:
            result = self.ok(self.app.analyze(self.prepare(text="重复文件只留最新")["token"]))
            data = json.loads(chat.call_args.args[1][-1]["content"].splitlines()[-1])
            self.assertEqual(data["evidence"]["f1"], {"same_content_as": ["f2"]})
            self.assertEqual(data["evidence"]["f3"], {"same_content_as": []})
        self.assertEqual(result["items"][0]["action"], "ignore")
        self.assertTrue(result["items"][1]["exact_copy"])

    def test_rounds_and_vision_are_bounded(self):
        for n in range(7):
            self.write(f"{n}.png")
        self.ok(self.app.save_settings({"vision_enabled": True}))
        self.scan()
        info = self.prepare(vision=True)
        self.assertEqual(info["image_count"], 6)
        req = ask("inspect_image", *self.ids)
        with patch.object(ai, "analyze_image", side_effect=lambda _, f, __: move(f["file_id"])) as vision:
            result = self.analyze([req] * 3, vision=True)
            self.assertEqual(vision.call_count, 6)
            self.assertEqual(result["usage"]["rounds"], 3)
            self.assertEqual(result["items"][-1]["action"], "review")
            self.analyze([reply()], mode="names", vision=True)
            self.assertEqual(vision.call_count, 6)

    def test_limit_and_partial_failure(self):
        for i in range(101):
            self.write(f"{i:03}.txt")
        self.scan()
        self.assertFalse(self.app.prepare_analysis(self.rev, self.ids, "", "summary")["ok"])
        result = self.analyze([reply(*(move(fid) for fid in self.ids[:20])), ai.AIError("超时")],
                              ids=self.ids[:25])
        self.assertTrue(result["warning"])
        self.assertEqual(sum(i["action"] == "review" for i in result["items"]), 5)
        self.assertEqual(len(result["items"]), 25)

    def test_cancellation_stops_before_reading_content(self):
        self.write()
        self.scan()
        req = self.prepare()

        def cancel(*args, **kwargs):
            self.assertTrue(self.app.analysis_progress(req["token"])["steps"])
            self.assertTrue(self.app.cancel_analysis(req["token"])["stopping"])
            return ask("read_summary", "f1")

        with patch.object(ai, "chat_completion", side_effect=cancel), patch.object(scanner, "extract_text") as reader:
            self.assertTrue(self.app.analyze(req["token"])["cancelled"])
            reader.assert_not_called()
        self.ok(self.app.local_analyze(self.rev))

    def test_rule_preview_conflict_and_priority(self):
        self.write("数编实验_01.txt")
        self.write("其他资料.txt")
        self.scan()
        self.ok(self.app.add_rule("TXT", "ext", "杂项"))
        rule = dict(pattern="数编实验", match_type="keyword", target_folder="编程")
        impact = self.ok(self.app.preview_rules([rule]))["impacts"][0]
        self.assertEqual((impact["count"], impact["total"], impact["overlap"]), (1, 2, 1))
        self.ok(self.app.add_rule("实验", "keyword", "全部实验"))
        self.ok(self.app.save_learned_rules([rule]))
        self.assertFalse(self.app.add_rule(".txt", "ext", "第二个目录")["ok"])
        other = dict(rule, target_folder="别处")
        self.assertFalse(self.app.save_learned_rules([other])["ok"])
        self.assertFalse(self.app.add_rule("测试", "keyword", "D:/越界")["ok"])
        preview = self.scan()
        items = dict(zip([f["name"] for f in preview["files"]], preview["items"]))
        self.assertEqual(items["数编实验_01.txt"]["target_folder"], "编程")
        self.assertEqual(items["其他资料.txt"]["target_folder"], "杂项")
        self.assertEqual(sum(r["hit_count"] for r in db.list_rules()), 0)

    def test_rule_conflict_requires_review_and_metric_matches_real_move(self):
        self.write("实验报告.txt")
        self.ok(self.app.add_rule("实验", "keyword", "本地目录"))
        self.scan()
        res = self.analyze([reply(move("f1", "课程文件"))])
        row = res["items"][0]
        self.assertTrue(row["rule_conflict"])
        self.assertFalse(self.app.execute_archive(self.rev, [move("f1")])["ok"])
        result = self.ok(self.app.execute_archive(self.rev, [dict(move("f1", "课程文件"), confirmed_review=True)]))
        report = result["report"]
        self.assertEqual((report["manual"], report["hits"], report["accepted"], report["reviewed"]), (1, 1, 1, 1))
        rule = db.list_rules()[0]
        self.assertEqual((rule["hit_count"], rule["correction_count"]), (1, 1))
        saved = json.loads(db.list_operations(result["batch_id"])[0]["decision"])
        self.assertEqual(saved["model_folder"], "课程文件")
        self.assertEqual(saved["rule_folder"], "本地目录")

    def test_report_survives_restart_rollback_and_excludes_failed_moves(self):
        for i in range(6):
            self.write(f"{i}.txt")
        self.scan()
        self.analyze([reply(move("f1"), move("f2"), move("f3"),
                            dict(move("f4"), action="ignore"), dict(move("f5"), action="review"))],
                     ids=self.ids[:5])
        self.write("2.txt", "更新过的内容")
        result = self.ok(self.app.execute_archive(self.rev, [move("f1"), move("f2", "已改"), move("f3")]))
        r = result["report"]
        self.assertEqual([r[k] for k in ("scanned", "selected", "moved", "failed", "ignored", "pending",
                                         "unselected", "considered", "accepted", "manual")],
                         [6, 3, 2, 1, 1, 1, 1, 2, 1, 1])
        app = Api()
        bid = result["batch_id"]
        self.assertEqual(json.loads(app.batch_detail(bid)["batch"]["report_json"]), r)
        self.assertEqual(app.rollback(bid)["restored"], 2)
        stats = db.stats()
        self.assertEqual((stats["total_files"], stats["ai_accepted"], stats["ai_considered"]), (0, 1, 2))
        self.assertTrue(app.delete_batch(bid)["ok"])
        self.assertEqual(db.stats()["ai_considered"], 0)

    def test_comparison_materials_preserve_existing_files(self):
        one = self.ok(sample_gen.generate_comparison_folder(str(self.box)))
        f = Path(one["folder"]) / "附件_01.txt"
        f.write_text("原样保留", encoding="utf8")
        two = self.ok(sample_gen.generate_comparison_folder(str(self.box)))
        self.assertNotEqual(one["folder"], two["folder"])
        self.assertEqual(f.read_text(encoding="utf8"), "原样保留")
        self.assertEqual(len(two["created"]), 6)

    def test_legacy_database_upgrade_keeps_rules_and_history(self):
        # v1.3 表结构没有统计、身份和报告列。
        original = db.DB_PATH
        with patch.object(db, "DB_PATH", str(self.dir / "v133.db")):
            with db.get_conn() as conn:
                conn.executescript(db.SCHEMA)
                conn.execute("INSERT INTO folders(id,path) VALUES(1,'old')")
                conn.execute("INSERT INTO archive_batches(id,folder_id) VALUES(1,1)")
                conn.execute("INSERT INTO file_operations(id,batch_id,original_path) VALUES(1,1,'a.txt')")
                conn.execute("INSERT INTO custom_rules(pattern,target_folder) VALUES('课程','课堂')")
            db.init_db()
            db.init_db()
            self.assertEqual(db.list_rules()[0]["hit_count"], 0)
            self.assertEqual(db.get_operation(1)["original_path"], "a.txt")
            self.assertEqual(db.get_operation(1)["file_identity"], "")
            self.assertEqual(db.get_batch(1)["report_json"], "{}")
        self.assertEqual(db.DB_PATH, original)

    def test_key_never_returns_to_browser_or_persists_in_sql(self):
        result = self.ok(self.app.save_settings({"api_base_url": "https://one.invalid/v1", "api_key": "SAMPLE_ONLY"}))
        self.assertTrue(result["settings"]["has_api_key"])
        self.assertEqual(result["settings"]["key_storage"], "windows")
        self.assertEqual(len(self.store), 1)
        self.assertNotIn("SAMPLE_ONLY", json.dumps(self.app.get_bootstrap()))
        self.assertNotIn("api_key", self.app.get_settings()["settings"])
        self.assertEqual(db.get_settings()["api_key"], "")
        self.assertEqual(self.app._settings.runtime()["api_key"], "SAMPLE_ONLY")
        with self.assertRaises(ValueError):
            self.app._settings.runtime({"api_base_url": "https://other.invalid/v1"})
        self.ok(self.app.save_settings({"api_base_url": "https://two.invalid/v1"}))
        self.assertFalse(self.store)
        self.assertFalse(self.app.get_settings()["settings"]["has_api_key"])

    def test_legacy_key_migrates_or_warns_without_exposing_value(self):
        with db.get_conn() as conn:
            conn.execute("UPDATE app_settings SET value='LEGACY_SAMPLE' WHERE key='api_key'")
        with patch.object(self.store, "write", side_effect=RuntimeError()):
            blocked = credentials.Settings(self.store)
            self.assertTrue(blocked.public()["key_notice"])
            self.assertNotIn("LEGACY_SAMPLE", str(blocked.public()))
            self.assertEqual(db.get_settings()["api_key"], "LEGACY_SAMPLE")
        settings = credentials.Settings(self.store)
        self.assertEqual(settings.runtime()["api_key"], "LEGACY_SAMPLE")
        self.assertEqual(db.get_settings()["api_key"], "")
        self.assertFalse(settings.save({"clear_key": True})["has_api_key"])
        self.assertFalse(self.store)

    def test_session_only_if_vault_unavailable(self):
        with patch.object(self.store, "write", side_effect=RuntimeError()):
            saved = self.ok(self.app.save_settings({"api_key": "SAMPLE_KEY"}))["settings"]
            self.assertEqual(saved["key_storage"], "session")
            self.assertTrue(saved["key_notice"])
            self.assertEqual(db.get_settings()["api_key"], "")
            self.assertFalse(credentials.Settings(self.store).public()["has_api_key"])
            self.ok(self.app.save_settings({"clear_key": True}))
            self.assertFalse(self.app.get_settings()["settings"]["has_api_key"])

    def test_no_remote_http_or_ambiguous_endpoint(self):
        for address in ["http://remote.invalid/v1", "http://localhost.other.invalid/v1",
                        "http://localhost@other.invalid", "https://one.invalid/?key=example",
                        "https://one.invalid#two", r"http://localhost\@other.invalid:99",
                        "http://localhost:99999", "file:///tmp"]:
            self.assertFalse(self.app.save_settings({"api_base_url": address})["ok"], address)
        for address in ["http://[::1]:11434", "http://localhost:8080", "http://127.0.0.1"]:
            self.assertEqual(credentials.endpoint(address), address)
        self.assertFalse(self.app.save_settings({"model_name": ""})["ok"])

    def test_dates_are_local_calendar_intervals(self):
        now = dt.datetime(2026, 12, 23, 15, 0)
        files = [{"mtime_ts": dt.datetime(2026, 12, day).timestamp(), "d": day} for day in range(13, 25)]
        for text, expected in [("昨天", [22]), ("本周", [21, 22, 23]), ("上周", list(range(14, 21))),
                               ("今天", [23]), ("最近七天", list(range(17, 24))), ("过去2天", [22, 23])]:
            inside, outside, label = planner.time_filter(files, text, now)
            self.assertIn("修改时间", label)
            self.assertEqual([f["d"] for f in inside], expected)
            self.assertEqual(len(inside) + len(outside), len(files))
        for text in ("不要最近7天", "最近七天以外", "昨天的不要", "本周或上周", "过去三天和昨天"):
            self.assertEqual(planner.time_filter(files, text, now), (files, [], ""))
        with self.assertRaises(ValueError):
            planner.time_filter(files, "最近0天", now)


if __name__ == "__main__":
    unittest.main()
