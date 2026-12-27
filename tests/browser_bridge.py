"""UI 回归专用。仅接受 stdin，真实 SQLite / 文件操作，模型用固定的离线答复。"""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")
sys.stdin.reconfigure(encoding="utf-8")


def main(root):
    os.environ["ARCHIVER_DB"] = str(root / "demo.db")
    import ai_client
    import api

    def answer(settings, messages, **kwargs):
        if "keywords" in messages[0]["content"]:
            return json.dumps({"keywords": ["二叉树", "前序遍历"]})
        spec = json.loads(messages[-1]["content"].splitlines()[-1])
        files = spec["files"]
        if "连接失败" in spec["instruction"]:
            raise ai_client.AIError("离线测试服务不可用")
        if "停止测试" in spec["instruction"]:
            time.sleep(1)
        if not spec["evidence"]:
            return json.dumps({"plan_summary": "文件名相近，申请读取正文区分课程和通知",
                               "requests": [{"tool": "read_summary",
                                             "file_ids": [f["file_id"] for f in files]}]})
        keywords = [
            ("二叉树", "数据结构", "二叉树的遍历顺序", "介绍前序和中序遍历"),
            ("积分", "高等数学", "变上限积分订正", "讨论变上限积分求导"),
            ("哈希表", "数据结构", "哈希表实验", "记录链地址法处理冲突"),
            ("极限", "高等数学", "函数极限例题", "用夹逼定理推导极限"),
        ]
        items = []
        for f in files:
            fid = f["file_id"]
            body = spec["evidence"][fid]["summary"]
            for key, subject, name, reason in keywords:
                if key in body:
                    items.append(dict(file_id=fid, action="move", target_folder=subject,
                                      new_filename=name + ".txt", reason=reason))
                    break
            else:
                skip = "外拍" in body
                items.append(dict(file_id=fid, action="ignore" if skip else "review",
                                  reason="社团活动通知" if skip else "便条中没有课程线索"))
        return json.dumps({"plan_summary": "按课程整理笔记和习题，社团通知与信息不足的便条保留原位。",
                           "items": items})

    ai_client.chat_completion = answer
    app = api.Api()
    app._pick_folder = lambda *args: str(root)
    app._pick_version_files = lambda multiple: [str(root / "归档练习 · 同后缀对照" / "附件_01.txt")]
    app.open_file = app.reveal_file = lambda path: {"ok": Path(path).is_file()}
    app.save_settings({"api_base_url": "http://127.0.0.1:11434/v1", "model_name": "demo-local"})
    allowed = {"get_bootstrap", "get_stats", "list_rules", "list_folders", "generate_samples",
               "scan", "prepare_analysis", "analyze", "cancel_analysis", "analysis_progress",
               "local_analyze", "execute_archive", "preview_rules", "save_learned_rules",
               "add_rule", "list_batches", "batch_detail", "search", "rollback",
               "rollback_single_operation", "finder_status", "choose_source", "index_folder",
               "refresh_index", "index_progress", "remove_index", "find_files",
               "expand_search", "related_files", "visit_result", "version_library", "prepare_versions",
               "save_versions", "compare_versions", "edit_version", "remove_version", "version_auto",
               "check_versions", "restore_version", "locate_working_file", "reveal_file"}
    alias = r"D:\演示材料"

    def translate(obj, src, dst):
        if isinstance(obj, str):
            return obj.replace(src, dst).replace(src.replace("\\", "\\\\"), dst.replace("\\", "\\\\"))
        if isinstance(obj, list):
            return [translate(value, src, dst) for value in obj]
        if isinstance(obj, dict):
            return {key: translate(value, src, dst) for key, value in obj.items()}
        return obj

    def invoke(req):
        try:
            method = req["method"]
            assert method in allowed, method
            args = translate(req["args"], alias, str(root))
            if method == "generate_samples":
                assert args[0] is None
            if method == "scan":
                assert Path(args[0]).resolve().is_relative_to(root)
            result = getattr(app, method)(*args)
            if method == "get_bootstrap":
                result["data_dir"] = r"D:\归档管家\data"
            msg = {"id": req["id"], "result": translate(result, str(root), alias)}
        except Exception as exc:
            msg = {"id": req["id"], "error": repr(exc)}
        print(json.dumps(msg, ensure_ascii=False), flush=True)

    with ThreadPoolExecutor(max_workers=4) as pool:
        for line in sys.stdin:
            pool.submit(invoke, json.loads(line))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp).resolve())
