# -*- coding: utf-8 -*-
"""pywebview 的 js_api 桥接层：前端 JS 通过 window.pywebview.api.xxx() 调用这里的方法。

所有方法统一返回 dict，并用 ok 字段标记成功/失败，任何异常都转换为可读错误，
保证前端不会因为后端异常而白屏或崩溃。
"""
import os
import subprocess
import functools

import webview

import db
import scanner
import ai_client
import organizer
import sample_gen
from paths import DATA_DIR


def api_method(fn):
    """统一异常兜底装饰器。"""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except Exception as e:  # 绝不让异常穿透到 pywebview
            import traceback
            traceback.print_exc()
            return {"ok": False, "error": f"操作失败：{e}"}
    return wrapper


class Api:
    def __init__(self):
        self._window = None
        db.init_db()

    def set_window(self, window):
        self._window = window

    def _pick_folder(self, title="请选择文件夹"):
        if not self._window:
            return None
        result = self._window.create_file_dialog(webview.FOLDER_DIALOG, allow_multiple=False)
        if not result:
            return None
        return result[0] if isinstance(result, (list, tuple)) else result

    # ------------------------------------------------------------------
    # 初始化 / 配置
    # ------------------------------------------------------------------
    @api_method
    def get_bootstrap(self):
        return {
            "ok": True,
            "settings": db.get_settings(),
            "rules": db.list_rules(),
            "stats": db.stats(),
            "folders": db.list_folders(),
            "data_dir": DATA_DIR,
        }

    @api_method
    def get_settings(self):
        return {"ok": True, "settings": db.get_settings()}

    @api_method
    def save_settings(self, data):
        settings = db.save_settings(data or {})
        return {"ok": True, "settings": settings}

    @api_method
    def test_connection(self, data):
        settings = db.get_settings()
        if data:
            settings.update({k: v for k, v in data.items() if v is not None})
        return ai_client.test_connection(settings)

    # ------------------------------------------------------------------
    # 规则管理
    # ------------------------------------------------------------------
    @api_method
    def list_rules(self):
        return {"ok": True, "rules": db.list_rules()}

    @api_method
    def add_rule(self, pattern, match_type, target_folder):
        pattern = (pattern or "").strip()
        target_folder = (target_folder or "").strip()
        if not pattern or not target_folder:
            return {"ok": False, "error": "规则关键字与目标目录不能为空"}
        if match_type not in ("keyword", "ext"):
            match_type = "keyword"
        rule = db.add_rule(pattern, match_type, target_folder, 1)
        return {"ok": True, "rule": rule}

    @api_method
    def toggle_rule(self, rule_id, enabled):
        db.set_rule_enabled(int(rule_id), 1 if enabled else 0)
        return {"ok": True}

    @api_method
    def delete_rule(self, rule_id):
        db.delete_rule(int(rule_id))
        return {"ok": True}

    # ------------------------------------------------------------------
    # 扫描 / AI 分析
    # ------------------------------------------------------------------
    @api_method
    def choose_folder(self):
        path = self._pick_folder("请选择需要整理的文件夹")
        return {"ok": bool(path), "path": path or ""}

    @api_method
    def scan(self, folder, recursive=False):
        if not folder or not os.path.isdir(folder):
            return {"ok": False, "error": "请选择一个有效的文件夹"}
        settings = db.get_settings()
        ignore_exts = [e for e in (settings.get("ignore_exts") or "").split(",") if e.strip()]
        result = scanner.scan_folder(
            folder,
            ignore_exts=ignore_exts,
            recursive=bool(recursive),
            skip_empty=str(settings.get("skip_empty", "0")) == "1",
            vision_enabled=str(settings.get("vision_enabled", "0")) == "1",
        )
        if not result.get("ok"):
            return result
        folder_row = db.upsert_folder(result["folder"], os.path.basename(result["folder"]))
        db.save_settings({"last_folder": result["folder"], "recursive": "1" if recursive else "0"})
        result["folder_id"] = folder_row["id"]
        result["folder_alias"] = folder_row["alias"]
        return result

    @api_method
    def analyze(self, folder, folder_id, files, instruction="", vision_enabled=None):
        settings = db.get_settings()
        rules = db.list_rules()
        subfolders = scanner.list_subfolders(folder) if folder else []
        # vision_enabled 为空时以「设置页开关」为准；前端也可显式覆盖
        if vision_enabled is None:
            vision_enabled = str(settings.get("vision_enabled", "0")) == "1"
        result = ai_client.analyze(
            settings, folder or "", files or [], rules, subfolders,
            user_instruction=instruction or "",
            vision_enabled=bool(vision_enabled),
        )
        result["mode"] = "ai"
        return result

    @api_method
    def local_analyze(self, files, folder=""):
        rules = db.list_rules()
        return ai_client.local_suggestion(files or [], rules)

    # ------------------------------------------------------------------
    # 执行归档 / 回滚
    # ------------------------------------------------------------------
    @api_method
    def execute_archive(self, folder_id, folder_path, items):
        if not items:
            return {"ok": False, "error": "没有勾选任何文件"}
        return organizer.execute_archive(int(folder_id), folder_path, items)

    @api_method
    def list_batches(self):
        return {"ok": True, "batches": db.list_batches()}

    @api_method
    def batch_detail(self, batch_id):
        batch = db.get_batch(int(batch_id))
        if not batch:
            return {"ok": False, "error": "批次不存在"}
        return {"ok": True, "batch": batch, "operations": db.list_operations(int(batch_id))}

    @api_method
    def rollback(self, batch_id):
        return organizer.rollback_batch(int(batch_id))

    @api_method
    def delete_batch(self, batch_id):
        db.delete_batch(int(batch_id))
        return {"ok": True}

    @api_method
    def search(self, keyword, limit=None):
        keyword = (keyword or "").strip()
        if keyword:
            return {"ok": True, "results": db.search_operations(keyword, 300), "keyword": keyword}
        # 关键词为空：返回最近归档的文件明细（默认 8 条）
        return {"ok": True, "results": db.search_operations("", int(limit or 8)), "keyword": ""}

    @api_method
    def get_stats(self):
        return {"ok": True, "stats": db.stats()}

    # ------------------------------------------------------------------
    # 系统操作：打开 / 定位文件
    # ------------------------------------------------------------------
    @api_method
    def open_file(self, path):
        if not path or not os.path.exists(path):
            return {"ok": False, "error": "文件不存在，可能已被移动"}
        try:
            os.startfile(path)  # Windows 默认程序打开
            return {"ok": True}
        except AttributeError:
            subprocess.Popen(["open", path])
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @api_method
    def reveal_file(self, path):
        if not path or not os.path.exists(path):
            return {"ok": False, "error": "文件不存在，可能已被移动"}
        try:
            if os.name == "nt":
                subprocess.run(["explorer", "/select,", os.path.normpath(path)])
            else:
                subprocess.Popen(["open", "-R", path])
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @api_method
    def open_data_dir(self):
        """用系统文件管理器打开数据目录。"""
        os.makedirs(DATA_DIR, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(DATA_DIR)
            else:
                subprocess.Popen(["open", DATA_DIR])
            return {"ok": True, "path": DATA_DIR}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ------------------------------------------------------------------
    # 冷启动示例
    # ------------------------------------------------------------------
    @api_method
    def generate_samples(self, folder=None):
        if not folder:
            folder = self._pick_folder("请选择生成示例文件的目录")
            if not folder:
                return {"ok": False, "error": "已取消"}
        return sample_gen.generate_sample_folder(folder)
