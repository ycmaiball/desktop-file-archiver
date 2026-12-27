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
import sys

import webview

import ai_client
import credentials
import db
from finder import Finder
from version_store import Versions
import finder_query
import organizer
import sample_gen
import scanner
from paths import APP_HOME, DATA_DIR
from review_session import Review, rule_check


_EXT_RULE_RE = re.compile(r"^\.[^./\\\s]{1,20}$")


def _clean_settings(data):
    """只接收已知配置键，并在写库前做类型/格式校验。

    返回 (clean, error)。error 非空表示整批不保存，避免保存到一半。
    """
    if not isinstance(data, dict):
        return None, "设置数据格式错误"
    clean = {}
    for key, value in data.items():
        if key == "clear_key":
            clean[key] = value is True
            continue
        if key not in db.DEFAULT_SETTINGS:
            continue  # 忽略未知键，防止任意写库
        text = "" if value is None else str(value).strip()
        if key == "api_base_url":
            try:
                clean[key] = credentials.endpoint(text)
            except ValueError as exc:
                return None, str(exc)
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
    if "model_name" in clean and not clean["model_name"]:
        return None, "请填写模型名称"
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
    if (target == "待人工确认"
            or target != target_folder.replace("/", os.sep).replace("\\", os.sep)):
        return None, "请填写有效的相对目录，不要包含盘符、非法字符或上级目录"
    return {"pattern": pattern, "match_type": match_type, "target_folder": target}, None


def api_method(fn):
    """统一异常兜底装饰器。"""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except (ValueError, organizer.PathValidationError) as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as e:  # 绝不让异常穿透到 pywebview
            logging.exception("API 方法 %s 失败", fn.__name__)
            return {"ok": False, "error": f"操作失败：{e}"}
    return wrapper


class Api:
    def __init__(self):
        self._window = None
        db.init_db()
        self._settings = credentials.Settings()
        organizer.recover_pending()
        self._review = Review(self._settings)
        self._finder = Finder()
        self._versions = Versions()

    def _attach_window(self, window):
        self._window = window

    def _pick_folder(self, title="请选择文件夹"):
        if not self._window:
            return None
        result = self._window.create_file_dialog(webview.FileDialog.FOLDER, allow_multiple=False)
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
            "settings": self._settings.public(),
            "rules": db.list_rules(),
            "stats": db.stats(),
            "folders": db.list_folders(),
            "data_dir": DATA_DIR,
        }

    @api_method
    def get_settings(self):
        return {"ok": True, "settings": self._settings.public()}

    @api_method
    def save_settings(self, data):
        clean, error = _clean_settings(data or {})
        if error:
            return {"ok": False, "error": error}
        settings = self._settings.save(clean)
        return {"ok": True, "settings": settings}

    @api_method
    def test_connection(self, data):
        clean, error = _clean_settings(data or {})
        if error:
            return {"ok": False, "message": error}
        try:
            return ai_client.test_connection(self._settings.runtime(clean))
        except ValueError as exc:
            return {"ok": False, "message": str(exc)}

    # ------------------------------------------------------------------
    # 规则管理
    # ------------------------------------------------------------------
    @api_method
    def list_rules(self):
        return {"ok": True, "rules": db.list_rules()}

    def _check_rules(self, candidates, skip_id=None, reject_duplicate=False):
        impacts = rule_check(candidates, db.list_rules(), [], skip_id)
        for candidate, info in zip(candidates, impacts):
            if info["conflicts"]:
                target = "、".join(info["conflicts"])
                raise ValueError(f"「{candidate['pattern']}」已指向「{target}」，请先编辑或停用旧规则")
            if reject_duplicate and info["duplicate"]:
                raise ValueError(f"「{candidate['pattern']}」已有相同规则，请勿重复添加")

    @api_method
    def preview_rules(self, candidates, skip_id=None):
        if not isinstance(candidates, list) or len(candidates) > 50:
            raise ValueError("单次最多预览 50 条规则")
        clean = []
        for obj in candidates:
            data, error = _clean_rule(obj.get("pattern"), obj.get("match_type"), obj.get("target_folder"))
            if error:
                raise ValueError(error)
            clean.append(data)
        return {"ok": True, "impacts": rule_check(clean, db.list_rules(), self._review.names, skip_id)}

    @api_method
    def add_rule(self, pattern, match_type, target_folder):
        data, error = _clean_rule(pattern, match_type, target_folder)
        if error:
            return {"ok": False, "error": error}
        self._check_rules([data], reject_duplicate=True)
        rule = db.add_rule(data["pattern"], data["match_type"], data["target_folder"], 1)
        return {"ok": True, "rule": rule}

    @api_method
    def update_rule(self, rule_id, pattern, match_type, target_folder):
        data, error = _clean_rule(pattern, match_type, target_folder)
        if error:
            return {"ok": False, "error": error}
        self._check_rules([data], int(rule_id), True)
        rule = db.update_rule(int(rule_id), data["pattern"], data["match_type"], data["target_folder"])
        if not rule:
            return {"ok": False, "error": "规则不存在或已被删除"}
        return {"ok": True, "rule": rule}

    @api_method
    def toggle_rule(self, rule_id, enabled):
        if enabled:
            rule = next((row for row in db.list_rules() if row["id"] == int(rule_id)), None)
            if not rule:
                raise ValueError("规则已不存在")
            self._check_rules([rule], int(rule_id), True)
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
        self._check_rules(clean)
        added = db.add_learned_rules(clean)
        skipped += len(clean) - added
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
        if organizer._within(DATA_DIR, folder):
            return {"ok": False, "error": "不能整理软件自身的数据目录"}
        result = scanner.scan_folder(
            folder,
            ignore_exts=ignore_exts,
            recursive=bool(recursive),
            skip_empty=str(settings.get("skip_empty", "0")) == "1",
            vision_enabled=str(settings.get("vision_enabled", "0")) == "1",
            read_content=False,
            exclude=[DATA_DIR, sys.executable, os.path.join(APP_HOME, "data"),
                     *(str(p) + suffix for p in (db.DB_PATH, self._finder.path, self._versions.path)
                       for suffix in ("", "-journal", "-wal", "-shm"))],
        )
        if not result.get("ok"):
            return result
        folder_row = db.upsert_folder(result["folder"], os.path.basename(result["folder"]))
        db.save_settings({"last_folder": result["folder"], "recursive": "1" if recursive else "0"})
        result["folder_id"] = folder_row["id"]
        result["folder_alias"] = folder_row["alias"]
        return self._review.start(result)

    @api_method
    def prepare_analysis(self, revision, ids, instruction, mode, vision=False):
        return self._review.prepare(revision, ids, instruction, mode, vision)

    @api_method
    def analyze(self, token):
        return self._review.analyze(token)

    @api_method
    def analysis_progress(self, token):
        return self._review.progress(token)

    @api_method
    def cancel_analysis(self, token):
        return self._review.progress(token, stop=True)

    @api_method
    def local_analyze(self, revision):
        return self._review.local(revision)

    def _sync_moves(self, result):
        return self._versions.sync_moves(self._finder.sync_moves(result))

    @api_method
    def execute_archive(self, revision, items):
        with self._finder.exclusive():
            return self._sync_moves(self._review.execute(revision, items))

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
        with self._finder.exclusive():
            return self._sync_moves(organizer.rollback_batch(int(batch_id)))

    @api_method
    def rollback_single_operation(self, op_id):
        with self._finder.exclusive():
            return self._sync_moves(organizer.rollback_single_operation(int(op_id)))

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

    # 智能寻档与历史记录的关键词查找分开，WebView 只能使用选择凭据或索引 ID。
    @api_method
    def finder_status(self):
        return self._finder.status()

    @api_method
    def choose_source(self, demo=False):
        folder = self._pick_folder()
        if not folder:
            return {"ok": True, "cancelled": True}
        if demo is True:
            folder = sample_gen.generate_finder_folder(folder)
        return self._finder.choose(folder)

    @api_method
    def index_folder(self, token, recursive=False, content=False):
        return self._finder.add(token, recursive, content)

    @api_method
    def refresh_index(self, source):
        return self._finder.refresh(source)

    @api_method
    def index_progress(self, stop=False):
        return self._finder.progress(stop is True)

    @api_method
    def remove_index(self, source):
        return self._finder.remove(source)

    @api_method
    def find_files(self, query, filters=None, expanded=None, page=1):
        return self._finder.search(query, filters, expanded, page)

    @api_method
    def expand_search(self, query, endpoint, model):
        return {"ok": True, "words": finder_query.expand(self._settings, query, endpoint, model)}

    @api_method
    def related_files(self, ident):
        return self._finder.related(ident)

    @api_method
    def visit_result(self, ident, reveal=False):
        path = self._finder.locate(ident, reveal is True)
        return self.reveal_file(path) if reveal is True else self.open_file(path)

    # 文件版本管理。只接受原生对话框的选择、已核对的索引记录或已有的工作文件。
    def _pick_version_files(self, multiple):
        if not self._window:
            return []
        picked = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=multiple)
        if not picked:
            return []
        return list(picked) if isinstance(picked, (list, tuple)) else [picked]

    @api_method
    def version_library(self, doc=0):
        return self._versions.library(doc)

    @api_method
    def prepare_versions(self, mode, ident=0):
        if mode == "save":
            return self._versions.prepare(doc=int(ident))
        if mode == "finder":
            paths, focus = self._finder.version_candidates(ident)
            return self._versions.prepare(paths, focus=focus)
        if mode == "demo":
            parent = self._pick_folder()
            paths = sample_gen.generate_version_files(parent) if parent else []
        elif mode in ("pick", "relink"):
            paths = self._pick_version_files(mode == "pick")
        else:
            raise ValueError("请重新选择文件来源")
        if not paths:
            return {"ok": True, "cancelled": True}
        return self._versions.prepare(paths, int(ident) if mode == "relink" else 0,
                                      relink=mode == "relink")

    @api_method
    def save_versions(self, token, selected, working, note=""):
        with self._finder.exclusive():
            return self._versions.save(token, selected, working, note)

    @api_method
    def compare_versions(self, before, after):
        return self._versions.compare(before, after)

    @api_method
    def edit_version(self, rev, note, final=False):
        return self._versions.annotate(rev, note, final)

    @api_method
    def remove_version(self, doc, rev, newest):
        return self._versions.remove(doc, rev, newest)

    @api_method
    def restore_version(self, rev):
        folder = self._pick_folder()
        if not folder:
            return {"ok": True, "cancelled": True}
        with self._finder.exclusive():
            return self._versions.restore(rev, folder)

    @api_method
    def locate_working_file(self, doc):
        return self.reveal_file(self._versions.locate(doc))

    @api_method
    def version_auto(self, doc, enabled):
        return self._versions.set_auto(doc, enabled)

    @api_method
    def check_versions(self):
        with self._finder.exclusive():
            return self._versions.tick()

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
    def generate_samples(self, folder=None, comparison=False):
        if not folder:
            folder = self._pick_folder("请选择生成示例文件的目录")
            if not folder:
                return {"ok": False, "error": "已取消"}
        if comparison:
            return sample_gen.generate_comparison_folder(folder)
        target = sample_gen._unique_path(os.path.join(folder, "归档练习 · 多格式"))
        os.mkdir(target)
        return sample_gen.generate_sample_folder(target)
