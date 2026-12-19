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

        # 7.10 删除目录记录时级联清理批次与明细
        cascade_folder = db.upsert_folder(os.path.join(workdir, "cascade"), "级联测试")
        cascade_batch = db.create_batch(cascade_folder["id"], 1)
        db.add_operation(cascade_batch, "orig", "new", "类别", "理由", 0, "", "moved", "")
        cascade_removed = db.delete_folder(cascade_folder["id"])
        check("删除目录记录同时清理批次与明细",
              cascade_removed["deleted_batches"] == 1
              and db.get_batch(cascade_batch) is None
              and db.list_operations(cascade_batch) == [])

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
