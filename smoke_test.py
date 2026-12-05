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
        rules = []
        db.add_rule("发票", "keyword", "发票凭证", 1)
        rules = db.list_rules()
        sug = ai_client.local_suggestion(scan["files"], rules)
        check("本地规则生成建议", sug["ok"] and len(sug["items"]) == len(scan["files"]))
        by_name = {f["name"]: it for f, it in zip(scan["files"], sug["items"])}
        check("关键字规则命中发票图片", by_name["报销发票_2024年3月.png"]["target_folder"] == "发票凭证")
        dup_flag = by_name.get("实验报告_终版(1).docx", {}).get("is_duplicate")
        check("识别重复实验报告", bool(dup_flag))

        # 5. 执行归档
        folder_row = db.upsert_folder(workdir, "示例目录")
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

        # 8. 统计
        stats = db.stats()
        check("统计接口返回结构完整", all(k in stats for k in
              ("total_files", "duplicate_files", "batch_total", "categories", "trend")))

        # 历史记录删除
        db.delete_batch(result["batch_id"])
        check("删除历史记录", len(db.list_batches()) == 0)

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
