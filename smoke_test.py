# -*- coding: utf-8 -*-
"""端到端自检脚本：不依赖图形界面，验证核心业务闭环。

覆盖：
  1. 数据库初始化与表结构；
  2. 示例文件生成（PDF/Word/PPT/TXT/MD/图片）；
  3. 目录扫描 + 文本提取 + 损坏文件降级；
  4. 本地规则建议 + 重复识别；
  5. 执行归档（真实移动文件）+ 数据库记录；
  6. 一键回滚（文件真实还原、空目录清理）；
  7. 路径安全校验与 JSON 容错解析；
  8. 统计看板数据。

用法：py smoke_test.py
"""
import os
import sys
import tempfile
import shutil
import logging

# 让控制台输出 UTF-8，避免中文在 GBK 终端报 UnicodeEncodeError
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
logging.getLogger("pypdf").setLevel(logging.ERROR)

# 使用独立测试数据库，避免污染真实数据
TEST_DB = os.path.join(tempfile.gettempdir(), "archiver_smoke_test.db")
if os.path.exists(TEST_DB):
    os.remove(TEST_DB)
os.environ["ARCHIVER_DB"] = TEST_DB

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import db          # noqa: E402
import scanner     # noqa: E402
import ai_client   # noqa: E402
import organizer   # noqa: E402
import sample_gen  # noqa: E402

PASS = []


def check(name, cond, extra=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f"  ({extra})" if extra else ""))
    if not cond:
        raise AssertionError(name)
    PASS.append(name)


def main():
    print("=" * 64)
    print("桌面文件智能归档管家 · 后端自检")
    print("=" * 64)

    # 1. 数据库
    db.init_db()
    settings = db.get_settings()
    check("数据库初始化并可读取默认配置", "api_base_url" in settings and "ignore_exts" in settings)

    # 规则表 CRUD（新增 / 编辑 / 启停 / 删除）
    main_rule = db.add_rule("发票", "keyword", "发票凭证", 1)
    edited_rule = db.update_rule(main_rule["id"], "发票", "keyword", "发票凭证")
    check("规则新增/编辑", bool(edited_rule) and edited_rule["target_folder"] == "发票凭证")
    db.set_rule_enabled(main_rule["id"], 0)
    preserved = db.update_rule(main_rule["id"], "发票", "keyword", "发票凭证")
    check("编辑规则时保留启用状态", preserved["enabled"] == 0)
    db.set_rule_enabled(main_rule["id"], 1)
    temp_rule = db.add_rule("临时关键字", "keyword", "临时目录", 1)
    db.delete_rule(temp_rule["id"])
    check("规则可删除", all(r["id"] != temp_rule["id"] for r in db.list_rules()))

    workdir = tempfile.mkdtemp(prefix="archiver_demo_")
    print(f"临时工作目录: {workdir}")

    try:
        # 2. 生成示例文件
        gen = sample_gen.generate_sample_folder(workdir)
        check("生成示例文件夹", gen["ok"] and len(gen["created"]) >= 8,
              f"created={len(gen['created'])}, errors={len(gen['errors'])}")

        # 追加一个损坏的 PDF，验证解析降级
        with open(os.path.join(workdir, "损坏文件.pdf"), "wb") as f:
            f.write(b"%PDF-1.4 broken garbage")

        # 3. 扫描
        scan = scanner.scan_folder(workdir, ignore_exts=[".tmp", ".lnk"])
        check("扫描目录成功", scan["ok"] and len(scan["files"]) >= 9, f"files={len(scan['files'])}")

        summaries = {f["name"]: f["summary"] for f in scan["files"]}
        docx_summary = summaries.get("实验报告.docx", "")
        check("Word 文档可提取摘要", len(docx_summary) > 0, f"len={len(docx_summary)}")
        check("损坏 PDF 降级为空摘要不崩溃", summaries.get("损坏文件.pdf", "") == "")

        # 4. 本地规则建议 + 重复识别
        rules = db.list_rules()
        sug = ai_client.local_suggestion(scan["files"], rules)
        check("本地规则生成建议", sug["ok"] and len(sug["items"]) == len(scan["files"]))
        by_name = {f["name"]: it for f, it in zip(scan["files"], sug["items"])}
        check("关键字规则命中发票图片", by_name["报销发票_2024年3月.png"]["target_folder"] == "发票凭证")
        dup_flag = by_name.get("实验报告_终版(1).docx", {}).get("is_duplicate")
        check("识别重复实验报告", bool(dup_flag))

        # 5. 执行归档
        folder_row = db.upsert_folder(workdir, "示例目录")
        renamed = db.update_folder_alias(folder_row["id"], "我的归档目录")
        rescanned = db.upsert_folder(workdir, "扫描时传入的别名")
        check("目录别名可编辑且重新扫描不覆盖", renamed["alias"] == "我的归档目录" and rescanned["alias"] == "我的归档目录")
        items = []
        for f, it in zip(scan["files"], sug["items"]):
            items.append({
                "path": f["path"],
                "target_folder": it["target_folder"],
                "new_filename": it["new_filename"],
                "ai_category": it["target_folder"],
                "ai_reason": it["reason"],
                "is_duplicate": 1 if it["is_duplicate"] else 0,
                "duplicate_group": it["duplicate_group"],
            })
        result = organizer.execute_archive(folder_row["id"], workdir, items)
        check("执行归档成功", result["ok"] and result["moved"] >= 8,
              f"moved={result['moved']}, failed={result['failed']}")

        batch = db.get_batch(result["batch_id"])
        ops = db.list_operations(result["batch_id"])
        check("批次写入数据库", batch is not None and batch["status"] == "applied")
        check("操作明细写入数据库", len(ops) == len(items))

        moved_ops = [o for o in ops if o["op_status"] == "moved"]
        check("文件真实移动到新路径", all(os.path.exists(o["new_path"]) for o in moved_ops))
        check("分类子目录已创建", os.path.isdir(os.path.join(workdir, "文档资料")))

        # 6. 一键回滚
        rb = organizer.rollback_batch(result["batch_id"])
        check("一键回滚成功", rb["ok"] and rb["restored"] >= 8, f"restored={rb['restored']}, failed={rb['failed']}")
        check("文件真实还原到原路径", all(os.path.exists(o["original_path"]) for o in moved_ops))
        batch2 = db.get_batch(result["batch_id"])
        check("批次状态更新为已撤销", batch2["status"] == "rolled_back")

        # 7. 路径安全 & JSON 容错
        blocked = False
        try:
            organizer.safe_rel_folder("../../etc/passwd")
        except organizer.PathValidationError:
            blocked = True
        check("拦截非法路径 '..'", blocked)
        check("清洗非法文件名字符", "/" not in organizer.safe_filename('a/b:c*?.txt'))
        parsed = ai_client.parse_json_response(
            '好的，结果如下：\n```json\n{"items":[{"file_id":"f1","target_folder":"文档","new_filename":"a.pdf","reason":"测试"}]}\n```'
        )
        check("JSON 容错解析（代码块+多余文字）", len(parsed["items"]) == 1)

        # 7.5 重复生成示例文件：同名文件必须避让，不能静默覆盖
        before_names = set(os.listdir(workdir))
        gen2 = sample_gen.generate_sample_folder(workdir)
        after_names = set(os.listdir(workdir))
        check("重复生成示例不覆盖同名文件",
              gen2["ok"] and len(gen2["created"]) == 10 and before_names.issubset(after_names)
              and len(after_names - before_names) == 10,
              f"新增 {len(after_names - before_names)} 个文件")

        # 7.6 整理目录外的源文件必须拦截
        outside_dir = tempfile.mkdtemp(prefix="archiver_outside_")
        try:
            outside_file = os.path.join(outside_dir, "外部文件.txt")
            with open(outside_file, "w", encoding="utf-8") as f:
                f.write("outside")
            outside_res = organizer.execute_archive(folder_row["id"], workdir, [{
                "path": outside_file, "target_folder": "文档资料", "new_filename": "外部文件.txt",
                "ai_category": "文档资料", "ai_reason": "安全边界测试", "is_duplicate": 0, "duplicate_group": "",
            }])
            check("拦截整理目录外的源文件",
                  outside_res["ok"] and outside_res["failed"] == 1 and outside_res["moved"] == 0
                  and os.path.exists(outside_file))
            db.delete_batch(outside_res["batch_id"])
        finally:
            shutil.rmtree(outside_dir, ignore_errors=True)

        # 7.7 重名文件自动追加序号，且原文件内容不被覆盖
        conflict_dir = os.path.join(workdir, "文档资料")
        os.makedirs(conflict_dir, exist_ok=True)
        conflict_file = os.path.join(conflict_dir, "采购清单.md")
        with open(conflict_file, "w", encoding="utf-8") as f:
            f.write("原始文件，不允许覆盖")
        conflict_res = organizer.execute_archive(folder_row["id"], workdir, [{
            "path": os.path.join(workdir, "采购清单.md"), "target_folder": "文档资料",
            "new_filename": "采购清单.md", "ai_category": "文档资料", "ai_reason": "重名测试",
            "is_duplicate": 0, "duplicate_group": "",
        }])
        conflict_ops = [o for o in db.list_operations(conflict_res["batch_id"]) if o["op_status"] == "moved"]
        with open(conflict_file, encoding="utf-8") as f:
            conflict_kept = f.read()
        check("同名文件不静默覆盖（自动追加序号）",
              conflict_res["ok"] and conflict_res["moved"] == 1 and len(conflict_ops) == 1
              and conflict_ops[0]["new_path"] != conflict_file and conflict_kept == "原始文件，不允许覆盖",
              os.path.basename(conflict_ops[0]["new_path"]) if conflict_ops else "no moved op")
        rb_conflict = organizer.rollback_batch(conflict_res["batch_id"])
        check("重名测试后回滚恢复", rb_conflict["ok"] and os.path.exists(os.path.join(workdir, "采购清单.md")))
        db.delete_batch(conflict_res["batch_id"])

        # 7.8 单文件 PermissionError 不中断整批
        ok_src = os.path.join(workdir, "可移动.txt")
        locked_src = os.path.join(workdir, "被占用.txt")
        for p in (ok_src, locked_src):
            with open(p, "w", encoding="utf-8") as f:
                f.write("permission test")
        locked_items = [
            {"path": locked_src, "target_folder": "占用测试", "new_filename": "被占用.txt",
             "ai_category": "占用测试", "ai_reason": "占用测试", "is_duplicate": 0, "duplicate_group": ""},
            {"path": ok_src, "target_folder": "占用测试", "new_filename": "可移动.txt",
             "ai_category": "占用测试", "ai_reason": "占用测试", "is_duplicate": 0, "duplicate_group": ""},
        ]
        original_move = organizer.shutil.move

        def fake_move(src, dst, *args, **kwargs):
            if os.path.basename(src) == "被占用.txt":
                raise PermissionError("文件被其他程序占用")
            return original_move(src, dst, *args, **kwargs)

        organizer.shutil.move = fake_move
        try:
            locked_res = organizer.execute_archive(folder_row["id"], workdir, locked_items)
        finally:
            organizer.shutil.move = original_move
        locked_ops = db.list_operations(locked_res["batch_id"])
        check("单文件被占用不中断整批",
              locked_res["ok"] and locked_res["moved"] == 1 and locked_res["failed"] == 1
              and os.path.exists(locked_src),
              f"moved={locked_res['moved']}, failed={locked_res['failed']}")
        check("占用失败原因写入明细",
              any(o["op_status"] == "failed" and "占用" in (o.get("error_msg") or "") for o in locked_ops))
        db.delete_batch(locked_res["batch_id"])

        # 7.9 AI 网络异常时返回具体原因（不访问真实网络）
        original_chat = ai_client.chat_completion

        def failing_chat(*args, **kwargs):
            raise ai_client.AIError("请求超时")

        ai_client.chat_completion = failing_chat
        try:
            ai_res = ai_client.analyze(
                {"api_base_url": "https://example.invalid/v1", "api_key": "sk-test", "model_name": "x"},
                workdir,
                [{"file_id": "net1", "name": "采购清单.md", "ext": ".md",
                  "path": os.path.join(workdir, "采购清单.md"), "size_text": "1 KB",
                  "mtime": "2026-12-01 10:00", "summary": "采购清单"}],
                [], [], "", False,
            )
        finally:
            ai_client.chat_completion = original_chat
        check("AI 断网/超时返回具体原因",
              ai_res["ok"] is False and "AI 服务连接失败" in (ai_res.get("error") or "")
              and "请求超时" in (ai_res.get("error") or ""))

        # 7.9.1 整批撤回：缺失文件、同名冲突、占用、父目录重建、空目录清理、部分撤销
        rb_root = os.path.join(workdir, "rollback_case")
        os.makedirs(os.path.join(rb_root, "旧目录"), exist_ok=True)
        rb_sources = {
            "ok1": os.path.join(rb_root, "ok1.txt"),
            "ok2": os.path.join(rb_root, "ok2.txt"),
            "missing": os.path.join(rb_root, "missing.txt"),
            "locked": os.path.join(rb_root, "locked.txt"),
            "conflict": os.path.join(rb_root, "conflict.txt"),
            "recreate": os.path.join(rb_root, "旧目录", "recreate.txt"),
        }
        for p in rb_sources.values():
            with open(p, "w", encoding="utf-8") as f:
                f.write("rollback case")
        rb_folder = db.upsert_folder(rb_root, "撤回测试")
        rb_targets = [
            ("ok1", "文档资料", "ok1.txt"),
            ("ok2", "文档资料", "ok2.txt"),
            ("missing", "丢失目录", "missing.txt"),
            ("locked", "占用目录", "locked.txt"),
            ("conflict", "冲突目录", "conflict.txt"),
            ("recreate", "重建/子目录", "recreate.txt"),
        ]
        rb_items = [{
            "path": rb_sources[key], "target_folder": folder, "new_filename": name,
            "ai_category": folder, "ai_reason": "整批撤回测试",
            "is_duplicate": 0, "duplicate_group": "",
        } for key, folder, name in rb_targets]
        rb_exec = organizer.execute_archive(rb_folder["id"], rb_root, rb_items)
        rb_ops = db.list_operations(rb_exec["batch_id"])
        check("撤回测试归档 6 个文件", rb_exec["ok"] and rb_exec["moved"] == 6,
              f"moved={rb_exec['moved']}, failed={rb_exec['failed']}")

        rb_by_name = {os.path.basename(o["original_path"]): o for o in rb_ops}
        # 用户手动删除了一个已归档文件
        os.remove(rb_by_name["missing.txt"]["new_path"])
        # 原位置后来出现同名文件
        with open(rb_by_name["conflict.txt"]["original_path"], "w", encoding="utf-8") as f:
            f.write("后来出现的同名文件")
        # 原文件所在父目录被用户删除
        os.rmdir(os.path.dirname(rb_sources["recreate"]))

        original_rb_move = organizer.shutil.move

        def rb_fake_move(src, dst, *args, **kwargs):
            if os.path.basename(src) == "locked.txt":
                raise PermissionError("文件被其他程序占用")
            return original_rb_move(src, dst, *args, **kwargs)

        organizer.shutil.move = rb_fake_move
        try:
            rb_partial = organizer.rollback_batch(rb_exec["batch_id"])
        finally:
            organizer.shutil.move = original_rb_move

        moved_ids = sorted(o["id"] for o in rb_ops if o["op_status"] == "moved")
        check("整批撤回按明细 ID 倒序执行",
              [r["id"] for r in rb_partial["results"]] == list(reversed(moved_ids)))
        check("整批撤回成功/失败计数正确",
              rb_partial["ok"] and rb_partial["restored"] == 4 and rb_partial["failed"] == 2,
              f"restored={rb_partial['restored']}, failed={rb_partial['failed']}")
        check("部分成功时批次状态为 partially_rolled_back",
              db.get_batch(rb_exec["batch_id"])["status"] == "partially_rolled_back")

        rb_after = {o["id"]: o for o in db.list_operations(rb_exec["batch_id"])}
        missing_failed = rb_after[rb_by_name["missing.txt"]["id"]]
        check("已丢失的目标文件标记 rollback_failed 并记录原因",
              missing_failed["op_status"] == "rollback_failed"
              and missing_failed["error_msg"] == "目标文件已不存在或已被移动")
        locked_failed = rb_after[rb_by_name["locked.txt"]["id"]]
        check("被占用文件标记 rollback_failed 且不中断其余文件",
              locked_failed["op_status"] == "rollback_failed"
              and locked_failed["error_msg"] == "文件正在被其他程序占用，无法撤回"
              and os.path.exists(locked_failed["new_path"]))

        conflict_item = next(r for r in rb_partial["results"]
                             if r["id"] == rb_by_name["conflict.txt"]["id"])
        check("撤回遇同名文件自动使用 _还原_1 后缀",
              conflict_item["status"] == "rolled_back" and conflict_item["renamed"]
              and os.path.basename(conflict_item["restored_path"]) == "conflict_还原_1.txt")
        with open(rb_sources["conflict"], encoding="utf-8") as f:
            check("同名冲突撤回不覆盖原位置文件", f.read() == "后来出现的同名文件")
        check("原文件父目录被删后自动重建",
              os.path.isdir(os.path.dirname(rb_sources["recreate"]))
              and os.path.exists(rb_sources["recreate"]))
        check("撤回后清理本次归档留下的空目录",
              not os.path.exists(os.path.join(rb_root, "文档资料"))
              and not os.path.exists(os.path.join(rb_root, "丢失目录"))
              and not os.path.exists(os.path.join(rb_root, "冲突目录"))
              and not os.path.exists(os.path.join(rb_root, "重建")))
        check("含未撤回文件的目录不会被误删",
              os.path.isdir(os.path.join(rb_root, "占用目录"))
              and os.path.exists(os.path.join(rb_root, "占用目录", "locked.txt")))
        db.delete_batch(rb_exec["batch_id"])
        db.delete_folder(rb_folder["id"])

        # 7.9.2 单文件撤回：部分撤回、重复撤回拦截、同名冲突、缺失文件、全部撤回同步批次
        single_root = os.path.join(workdir, "rollback_single_case")
        os.makedirs(single_root, exist_ok=True)
        single_names = ["single_a.txt", "single_b.txt", "single_c.txt"]
        for name in single_names:
            with open(os.path.join(single_root, name), "w", encoding="utf-8") as f:
                f.write("single rollback")
        single_folder = db.upsert_folder(single_root, "单文件撤回测试")
        single_exec = organizer.execute_archive(single_folder["id"], single_root, [{
            "path": os.path.join(single_root, name), "target_folder": "分类",
            "new_filename": name, "ai_category": "分类", "ai_reason": "单文件撤回测试",
            "is_duplicate": 0, "duplicate_group": "",
        } for name in single_names])
        single_ops = sorted(db.list_operations(single_exec["batch_id"]), key=lambda o: o["id"])
        single_ops_by_name = {os.path.basename(o["original_path"]): o for o in single_ops}

        single_a = organizer.rollback_single_operation(single_ops_by_name["single_a.txt"]["id"])
        check("单文件撤回成功并同步批次为部分撤销",
              single_a["ok"] and single_a["restored"] == 1
              and db.get_batch(single_exec["batch_id"])["status"] == "partially_rolled_back"
              and db.get_operation(single_ops_by_name["single_a.txt"]["id"])["op_status"] == "rolled_back")
        repeated = organizer.rollback_single_operation(single_ops_by_name["single_a.txt"]["id"])
        check("重复撤回同一文件被拒绝", repeated["ok"] is False and "无法撤回" in repeated["error"])

        with open(os.path.join(single_root, "single_b.txt"), "w", encoding="utf-8") as f:
            f.write("单文件撤回时的同名文件")
        single_b = organizer.rollback_single_operation(single_ops_by_name["single_b.txt"]["id"])
        single_b_item = single_b["results"][0]
        check("单文件撤回遇同名使用 _还原_1",
              single_b["restored"] == 1 and single_b_item["renamed"]
              and os.path.basename(single_b_item["restored_path"]) == "single_b_还原_1.txt")
        with open(os.path.join(single_root, "single_b.txt"), encoding="utf-8") as f:
            check("单文件撤回不覆盖同名文件", f.read() == "单文件撤回时的同名文件")

        os.remove(single_ops_by_name["single_c.txt"]["new_path"])
        single_c = organizer.rollback_single_operation(single_ops_by_name["single_c.txt"]["id"])
        single_c_item = single_c["results"][0]
        check("单文件撤回遇目标丢失标记失败并返回原因",
              single_c["ok"] and single_c["restored"] == 0 and single_c_item["status"] == "rollback_failed"
              and single_c_item["error"] == "目标文件已不存在或已被移动"
              and db.get_operation(single_ops_by_name["single_c.txt"]["id"])["op_status"] == "rollback_failed")
        check("单文件撤回后清理空分类目录",
              not os.path.exists(os.path.join(single_root, "分类")))

        single_d_path = os.path.join(single_root, "single_d.txt")
        with open(single_d_path, "w", encoding="utf-8") as f:
            f.write("single all rollback")
        single_d_exec = organizer.execute_archive(single_folder["id"], single_root, [{
            "path": single_d_path, "target_folder": "单文件分类", "new_filename": "single_d.txt",
            "ai_category": "单文件分类", "ai_reason": "单文件全部撤回测试",
            "is_duplicate": 0, "duplicate_group": "",
        }])
        single_d_op = db.list_operations(single_d_exec["batch_id"])[0]
        single_d = organizer.rollback_single_operation(single_d_op["id"])
        check("批次内全部 moved 撤回后自动同步为 rolled_back",
              single_d["ok"] and single_d["restored"] == 1
              and single_d["status"] == "rolled_back"
              and db.get_batch(single_d_exec["batch_id"])["status"] == "rolled_back"
              and os.path.exists(single_d_path))
        db.delete_batch(single_exec["batch_id"])
        db.delete_batch(single_d_exec["batch_id"])
        db.delete_folder(single_folder["id"])

        # 7.10 删除目录记录时级联清理批次与明细
        cascade_folder = db.upsert_folder(os.path.join(workdir, "cascade"), "级联测试")
        cascade_batch = db.create_batch(cascade_folder["id"], 1)
        db.add_operation(cascade_batch, "orig", "new", "类别", "理由", 0, "", "moved", "")
        cascade_removed = db.delete_folder(cascade_folder["id"])
        check("删除目录记录同时清理批次与明细",
              cascade_removed["deleted_batches"] == 1
              and db.get_batch(cascade_batch) is None
              and db.list_operations(cascade_batch) == [])

        # 7.11 偏好自学习：人工纠偏 → 候选规则 → 保存 → 下次规则命中
        with db.get_conn() as conn:
            op_cols = {row["name"] for row in conn.execute("PRAGMA table_info(file_operations)")}
        check("移动明细表含 ai_original_folder 列", "ai_original_folder" in op_cols)
        check("从杂乱文件名提取中文关键字",
              organizer.extract_rule_candidate("实验报告_终版(1).docx")
              == {"pattern": "实验报告", "match_type": "keyword"})
        check("无有效关键字时回退为扩展名规则",
              organizer.extract_rule_candidate("IMG_20240101_副本.jpg")
              == {"pattern": ".jpg", "match_type": "ext"})

        learn_root = os.path.join(workdir, "learn_src")
        os.makedirs(learn_root, exist_ok=True)
        learn_path = os.path.join(learn_root, "实验报告_终版.docx")
        with open(learn_path, "w", encoding="utf-8") as f:
            f.write("实验报告：偏好自学习测试")
        learn_folder = db.upsert_folder(learn_root, "学习测试")
        learn_exec = organizer.execute_archive(learn_folder["id"], learn_root, [{
            "path": learn_path, "target_folder": "大二上/数智编程", "new_filename": "实验报告_终版.docx",
            "ai_category": "大二上/数智编程", "ai_reason": "人工改到课程目录",
            "ai_original_folder": "文档资料",
            "is_duplicate": 0, "duplicate_group": "",
        }])
        learn_sugg = learn_exec.get("rule_suggestions") or []
        learn_op = db.list_operations(learn_exec["batch_id"])[0]
        check("归档返回人工纠偏候选规则",
              len(learn_sugg) == 1
              and learn_sugg[0]["pattern"] == "实验报告"
              and learn_sugg[0]["target_folder"] == os.path.join("大二上", "数智编程")
              and learn_sugg[0]["sample_filename"] == "实验报告_终版.docx")
        check("移动明细保存 AI 原始建议目录",
              learn_op["ai_original_folder"] == "文档资料")
        check("未修改目录时不产生候选规则",
              organizer.build_rule_suggestions([{
                  "op_status": "moved", "ai_original_folder": "文档资料",
                  "ai_category": "文档资料", "original_path": "实验报告.docx",
              }], []) == [])

        learned_added = db.add_learned_rules(learn_sugg)
        check("候选规则批量写入并去重", learned_added == 1)
        check("完全相同的规则不会重复写入", db.add_learned_rules(learn_sugg) == 0)
        learned_rules = db.list_rules()
        learn_local = ai_client.local_suggestion([{
            "file_id": "learn1", "name": "实验报告_终版(2).docx", "ext": ".docx",
            "size_text": "1 KB", "mtime": "2026-12-21 10:00", "summary": "",
        }], learned_rules)
        learn_item = learn_local["items"][0]
        check("下次本地分析优先命中已学习规则",
              learn_local["ok"] and learn_item["matched_rule"] is True
              and learn_item["target_folder"] == os.path.join("大二上", "数智编程"))
        learn_ai_item = {"file_id": "learn1", "action": "move", "target_folder": "文档资料", "reason": "模型建议"}
        ai_client.apply_custom_rules([learn_ai_item], [{"file_id": "learn1", "name": "实验报告_终版(2).docx", "ext": ".docx"}], learned_rules)
        check("AI 结果也会被自定义规则覆盖并标记命中",
              learn_ai_item["target_folder"] == os.path.join("大二上", "数智编程")
              and learn_ai_item["matched_rule"] is True)
        learn_rb = organizer.rollback_batch(learn_exec["batch_id"])
        check("学习测试归档可正常撤回", learn_rb["ok"] and os.path.exists(learn_path))
        db.delete_batch(learn_exec["batch_id"])
        for rule in db.list_rules():
            if rule["pattern"] == "实验报告":
                db.delete_rule(rule["id"])
        db.delete_folder(learn_folder["id"])

        # 8. 统计
        stats = db.stats()
        check("统计接口返回结构完整", all(k in stats for k in
              ("total_files", "duplicate_files", "batch_total", "categories", "trend")))

        # 历史记录删除
        db.delete_batch(result["batch_id"])
        check("删除历史记录", len(db.list_batches()) == 0)
        db.delete_rule(main_rule["id"])
        check("规则可清空", len(db.list_rules()) == 0)
        removed_folder = db.delete_folder(folder_row["id"])
        check("目录记录可删除且不删除磁盘文件",
              bool(removed_folder) and db.get_folder(folder_row["id"]) is None
              and os.path.exists(os.path.join(workdir, "实验报告.docx")))

        print("\n" + "=" * 64)
        print("全部自检通过 OK  ——  共 %d 项检查" % len(PASS))
        print("=" * 64)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        try:
            os.remove(TEST_DB)
        except OSError:
            pass


if __name__ == "__main__":
    try:
        main()
    except AssertionError:
        sys.exit(1)
