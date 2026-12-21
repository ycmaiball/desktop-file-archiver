# -*- coding: utf-8 -*-
"""pywebview 的 js_api 桥接层：前端 JS 通过 window.pywebview.api.xxx() 调用这里的方法。

所有方法统一返回 dict，并用 ok 字段标记成功/失败，任何异常都转换为可读错误，
保证前端不会因为后端异常而白屏或崩溃。
"""
import os
import subprocess
import functools
import logging
import re
from urllib.parse import urlparse

import webview

import db
import scanner
import ai_client
import organizer
import sample_gen
from paths import DATA_DIR


_EXT_RULE_RE = re.compile(r"^\.[^./\\\s]{1,20}$")


def _clean_settings(data):
    """只接收已知配置键，并在写库前做类型/格式校验。

    返回 (clean, error)。error 非空表示整批不保存，避免保存到一半。
    """
    if not isinstance(data, dict):
        return None, "设置数据格式错误"
    clean = {}
    for key, value in data.items():
        if key not in db.DEFAULT_SETTINGS:
            continue  # 忽略未知键，防止任意写库
        text = "" if value is None else str(value).strip()
        if key == "api_base_url":
            if text:
                parsed = urlparse(text)
                if parsed.scheme not in ("http", "https") or not parsed.netloc:
                    return None, "Base URL 需以 http:// 或 https:// 开头，例如 https://api.openai.com/v1"
            clean[key] = text
        elif key in ("skip_empty", "auto_rename", "vision_enabled", "recursive"):
            clean[key] = "1" if str(value).strip().lower() in ("1", "true", "yes", "on") else "0"
        elif key == "ignore_exts":
            tokens = []
            for part in re.split(r"[,，\s]+", text):
                token = part.lower()
                if not token:
                    continue
                if not token.startswith("."):
                    token = "." + token
                token = token[:20]
                if token not in tokens:
                    tokens.append(token)
            clean[key] = ",".join(tokens)
        elif key in ("model_name", "vision_model"):
            clean[key] = text[:120]
        else:
            clean[key] = text
    return clean, None


def _clean_rule(pattern, match_type, target_folder):
    """校验并规范化规则；返回 (rule_dict, error)。"""
    pattern = (pattern or "").strip()
    target_folder = (target_folder or "").strip()
    if not pattern or not target_folder:
        return None, "规则关键字与目标目录不能为空"
    if match_type not in ("keyword", "ext"):
        return None, "匹配方式无效，请使用关键字或扩展名"
    if match_type == "ext":
        pattern = pattern.lower()
        if not pattern.startswith("."):
            pattern = "." + pattern
        if not _EXT_RULE_RE.match(pattern):
            return None, "扩展名规则请填写单个后缀，例如 .pdf（不含路径和空格）"
    elif len(pattern) > 100:
        return None, "关键字过长，请控制在 100 个字符以内"
    try:
        target = organizer.safe_rel_folder(target_folder)
    except organizer.PathValidationError as e:
        return None, str(e)
    if not target:
        return None, "目标目录无效"
    return {"pattern": pattern, "match_type": match_type, "target_folder": target}, None


def api_method(fn):
    """统一异常兜底装饰器。"""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except Exception as e:  # 绝不让异常穿透到 pywebview
            logging.exception("API 方法 %s 失败", fn.__name__)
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
        clean, error = _clean_settings(data or {})
        if error:
            return {"ok": False, "error": error}
        settings = db.save_settings(clean)
        return {"ok": True, "settings": settings}

    @api_method
    def test_connection(self, data):
        clean, error = _clean_settings(data or {})
        if error:
            return {"ok": False, "message": error}
        settings = db.get_settings()
        settings.update(clean)
        return ai_client.test_connection(settings)

    # ------------------------------------------------------------------
    # 规则管理
    # ------------------------------------------------------------------
    @api_method
    def list_rules(self):
        return {"ok": True, "rules": db.list_rules()}

    @api_method
    def add_rule(self, pattern, match_type, target_folder):
        data, error = _clean_rule(pattern, match_type, target_folder)
        if error:
            return {"ok": False, "error": error}
        rule = db.add_rule(data["pattern"], data["match_type"], data["target_folder"], 1)
        return {"ok": True, "rule": rule}

    @api_method
    def update_rule(self, rule_id, pattern, match_type, target_folder):
        data, error = _clean_rule(pattern, match_type, target_folder)
        if error:
            return {"ok": False, "error": error}
        rule = db.update_rule(int(rule_id), data["pattern"], data["match_type"], data["target_folder"])
        if not rule:
            return {"ok": False, "error": "规则不存在或已被删除"}
        return {"ok": True, "rule": rule}

    @api_method
    def toggle_rule(self, rule_id, enabled):
        db.set_rule_enabled(int(rule_id), 1 if enabled else 0)
        return {"ok": True}

    @api_method
    def delete_rule(self, rule_id):
        db.delete_rule(int(rule_id))
        return {"ok": True}

    @api_method
    def save_learned_rules(self, rules):
        """保存“偏好自学习”生成的自定义规则，返回实际新增条数。

        前端允许用户勾选/修改关键字后再提交，因此这里必须重新校验；
        空关键字、无效目标目录或非法匹配方式逐条跳过，不因一条坏数据整批失败。
        """
        if not isinstance(rules, list):
            return {"ok": False, "error": "规则数据格式错误"}
        clean, skipped = [], 0
        for item in rules[:200]:  # 防止异常请求一次写入过多规则
            if not isinstance(item, dict):
                skipped += 1
                continue
            data, error = _clean_rule(
                item.get("pattern"), item.get("match_type") or "keyword",
                item.get("target_folder"),
            )
            if error:
                skipped += 1
                continue
            clean.append(data)
        added = db.add_learned_rules(clean)
        return {"ok": True, "added": added, "skipped": skipped, "rules": db.list_rules()}

    # ------------------------------------------------------------------
    # 管理目录（记录 / 别名）
    # ------------------------------------------------------------------
    @api_method
    def list_folders(self):
        return {"ok": True, "folders": db.list_folders()}

    @api_method
    def update_folder(self, folder_id, alias):
        folder = db.get_folder(int(folder_id))
        if not folder:
            return {"ok": False, "error": "目录记录不存在"}
        alias = (alias or "").strip()[:60] or os.path.basename(folder["path"]) or folder["path"]
        row = db.update_folder_alias(int(folder_id), alias)
        return {"ok": True, "folder": row}

    @api_method
    def delete_folder(self, folder_id):
        folder = db.get_folder(int(folder_id))
        if not folder:
            return {"ok": False, "error": "目录记录不存在"}
        if db.get_settings().get("last_folder") == folder["path"]:
            db.save_settings({"last_folder": ""})
        removed = db.delete_folder(int(folder_id))
        if not removed:
            return {"ok": False, "error": "目录记录删除失败"}
        return {"ok": True, "deleted_batches": removed.get("deleted_batches", 0)}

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
        folder_path = os.path.abspath(folder_path or "")
        if not os.path.isdir(folder_path):
            return {"ok": False, "error": "目标目录不存在"}
        fid = int(folder_id)
        if not db.get_folder(fid):
            # 极端情况下前端仍持有旧目录 id（目录记录被删），自动重建记录，保证批次外键有效
            fid = db.upsert_folder(folder_path, os.path.basename(folder_path))["id"]
        return organizer.execute_archive(fid, folder_path, items)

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
    def rollback_single_operation(self, op_id):
        return organizer.rollback_single_operation(int(op_id))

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
