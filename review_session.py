"""每个窗口一份扫描快照。前端只传编号和修改项，绝不接受模型指定的磁盘路径。"""
import json
import os
import sqlite3
import threading
import time
import uuid

import ai_client
import credentials
import db
import organizer
import planner


def _token():
    return uuid.uuid4().hex


def _by_id(items):
    return {it["file_id"]: it for it in items}


def rule_check(candidates, existing, names, skip_id=None):
    """返回同条件异目录冲突、全批影响数量和重叠示例。"""
    prior = [r for r in existing if r["id"] != skip_id and r["enabled"]]
    output = []
    for item in candidates:
        key = (item["match_type"], item["pattern"].casefold())
        same = [r for r in prior if (r["match_type"], r["pattern"].casefold()) == key]
        conflicts = {r["target_folder"] for r in same
                     if r["target_folder"].casefold() != item["target_folder"].casefold()}
        matches = [f for f in names if ai_client._rule_matches_file(f, item)]
        overlaps = sum(1 for f in matches if any(
            ai_client._rule_matches_file(f, r)
            and r["target_folder"].casefold() != item["target_folder"].casefold() for r in prior))
        output.append({"count": len(matches), "total": len(names),
                       "examples": [f["name"] for f in matches[:2]],
                       "conflicts": sorted(conflicts), "overlap": overlaps,
                       "duplicate": bool(same and not conflicts)})
        prior.append(item)
    return output


class Review:
    def __init__(self, settings):
        self.settings = settings
        self.lock = threading.RLock()
        self.files = {}
        self.names = []
        self.choices = {}
        self.plan = {}
        self.revision = ""
        self.pending = None
        self.active = ""
        self.cancelled = threading.Event()
        self.steps = []
        self.fallback_excluded = None

    def require(self, revision):
        if not revision or revision != self.revision:
            raise ValueError("这份预览已失效，请重新扫描")
        if self.active:
            raise ValueError("分析尚未完成，请稍后再试")

    def start(self, result):
        with self.lock:
            if self.active:
                raise ValueError("请先停止当前分析")
            self.folder = result["folder"]
            self.folder_id = result["folder_id"]
            for n, f in enumerate(result["files"], 1):
                f["file_id"] = f"f{n}"
            self.files = _by_id(result["files"])
            self.names = [{"name": f["name"], "ext": f["ext"]} for f in self.files.values()]
            self.pending = None
            self.choices = {}
            self.fallback_excluded = None
            self.revision = _token()
            preview = self.local(self.revision)
            result.update(items=preview["items"], revision=self.revision)
            # 不将可用来修改本机路径的身份信息、正文返给界面。
            result["files"] = [{k: v for k, v in f.items() if k not in ("summary", "identity", "mtime_ts")}
                               for f in self.files.values()]
            return result

    def local(self, revision):
        with self.lock:
            self.require(revision)
            rows = ai_client.local_suggestion(list(self.files.values()), db.list_rules())["items"]
            for i, row in enumerate(rows):
                old = self.choices.get(row["file_id"], {})
                row.update(source="local", local_folder=row["target_folder"])
                if old.get("action") in ("ignore", "review"):
                    # 切换本地模式不会绕过已排除的文件或有待人工确认的建议。
                    row.update(action=old["action"], reason=old["reason"])
                if self.fallback_excluded and row["file_id"] in self.fallback_excluded:
                    row.update(action="ignore", reason="不在本次时间范围内")
            self.fallback_excluded = None
            self.pending = None
            self.choices = _by_id(rows)
            self.plan = {}
            self.revision = _token()
            return {"ok": True, "items": rows, "revision": self.revision, "mode": "local"}

    def prepare(self, revision, ids, instruction, mode, vision):
        with self.lock:
            self.require(revision)
            self.pending = None
            if not ids or len(ids) != len(set(ids)) or not set(ids).issubset(self.files):
                raise ValueError("请从本次扫描中选择需要分析的文件")
            if any(self.choices[fid]["action"] == "ignore" for fid in ids):
                raise ValueError("如需重新分析指令已跳过的文件，请先重新扫描")
            if mode not in ("summary", "names", "local"):
                raise ValueError("不支持此分析方式")
            if not isinstance(instruction, str) or len(instruction) > 500:
                raise ValueError("指令请控制在 500 字内")
            settings = self.settings.runtime()
            address = settings["api_base_url"]
            if mode == "local" and not credentials.local_endpoint(address):
                raise ValueError("请在设置中配置本机模型地址，再使用本机模式")
            files = [self.files[k] for k in ids]
            selected, outside, label = planner.time_filter(files, instruction)
            if len(selected) > planner.MAX_FILES:
                raise ValueError(f"本次范围内有 {len(selected)} 份，请每次最多选择 {planner.MAX_FILES} 份")
            for f in selected:
                organizer.check_unchanged(self.folder, f["path"], f["identity"])
            enabled = (vision is True and mode != "names" and settings["vision_enabled"] == "1")
            images = sum(ai_client.is_image_file(f) for f in selected)
            token = _token()
            self.pending = (token, time.monotonic(), self.revision, selected, outside, label,
                            instruction, mode, enabled, self._config(settings))
            return {"ok": True, "token": token, "address": address, "model": settings["model_name"],
                    "vision_model": settings.get("vision_model") or settings["model_name"],
                    "names": [f["name"] for f in selected], "count": len(selected),
                    "outside": len(outside), "window": label, "mode": mode, "vision": enabled,
                    "image_count": min(images, ai_client.MAX_VISION_FILES) if enabled else 0,
                    "max_rounds": planner.MAX_ROUNDS * ((len(selected) + planner.BATCH_SIZE - 1)
                                                        // planner.BATCH_SIZE)}

    @staticmethod
    def _config(settings):
        return tuple(settings.get(key) for key in ("api_base_url", "model_name", "vision_model", "vision_enabled"))

    def event(self, message):
        with self.lock:
            self.steps.append(message)

    def progress(self, token, stop=False):
        with self.lock:
            if token != self.active or not token:
                return {"ok": False}
            if stop:
                self.cancelled.set()
            return {"ok": True, "steps": list(self.steps), "stopping": self.cancelled.is_set()}

    def analyze(self, token):
        with self.lock:
            if not self.pending or self.pending[0] != token:
                raise ValueError("本次授权已使用或失效，请再次确认")
            (_, issued, revision, files, outside, label, text, mode, vision, config) = self.pending
            self.pending = None
            self.require(revision)
            settings = self.settings.runtime()
            if self._config(settings) != config or time.monotonic() - issued > 300:
                raise ValueError("接口已更改或授权超时，请再次确认")
            for f in files:
                organizer.check_unchanged(self.folder, f["path"], f["identity"])
            self.active = token
            self.steps = []
            self.cancelled.clear()
        try:
            if label:
                self.event(f"本机筛选 · {label}，排除 {len(outside)} 份")
            result = ai_client.analyze(settings, self.folder, files, db.list_rules(), [], text,
                                       vision, mode=mode, update=self.event, cancelled=self.cancelled.is_set)
            with self.lock:
                if self.cancelled.is_set():
                    return {"ok": False, "cancelled": True, "error": "已停止，保留原预览"}
                if not result.get("ok"):
                    # 保持原快照可重试，用户明确切回本地模式时才应用排除项。
                    self.fallback_excluded = {f["file_id"] for f in outside}
                    return result
                self.fallback_excluded = None
                rows = result["items"]
                rows.extend(dict(planner.review(f, "不在本次时间范围内", "ignore"),
                                 time_excluded=True) for f in outside)
                for row in rows:
                    fid = row["file_id"]
                    row.update(source="ai", local_folder=self.choices[fid]["local_folder"])
                    self.choices[fid] = row
                self.revision = _token()
                self.plan = {"usage": result["usage"], "date_window": label, "mode": mode}
                result.update(steps=list(self.steps), revision=self.revision, date_window=label)
                return result
        finally:
            with self.lock:
                self.active = ""

    def _submission(self, item):
        fid = item["file_id"]
        f = self.files[fid]
        row = self.choices[fid]
        override = item.get("confirmed_review") is True
        if row["action"] != "move" and not override:
            raise ValueError(f"请先单独核对「{f['name']}」")
        target = item.get("target_folder", "").strip()
        name = item.get("new_filename", "").strip() or f["name"]
        if not target or target == "待人工确认" or organizer.safe_rel_folder(target) == "待人工确认":
            raise ValueError(f"「{f['name']}」还没有有效的目标目录")
        if organizer.safe_filename(name) != name or os.path.splitext(name)[1].lower() != f["ext"].lower():
            raise ValueError(f"请检查「{f['name']}」的新名称并保留原扩展名")
        folder = organizer.safe_rel_folder(target)
        if folder != target.replace("/", os.sep).replace("\\", os.sep):
            raise ValueError(f"「{f['name']}」的目录有非法字符或路径，请使用相对目录")
        decision = {k: row.get(k) for k in
                    ("source", "rule_id", "rule_pattern", "rule_folder", "model_folder",
                     "model_filename", "model_reason", "local_folder", "exact_copy")}
        changed = row["target_folder"].casefold() != folder.casefold()
        decision.update(suggested_folder=row["target_folder"], suggested_filename=row["new_filename"],
                        folder_changed=changed, reviewed=override,
                        edited=changed or name != row["new_filename"])
        if row.get("model_folder"):
            decision["accepted"] = (row["model_folder"].casefold() == folder.casefold()
                                    and row["model_filename"] == name)
        return {"path": f["path"], "identity": f["identity"], "new_filename": name,
                "target_folder": folder, "ai_reason": row["reason"], "decision": decision,
                "ai_original_folder": row.get("model_folder") or row["target_folder"],
                "is_duplicate": row.get("is_duplicate", False),
                "duplicate_group": row.get("duplicate_group", "")}

    def execute(self, revision, items):
        with self.lock:
            self.require(revision)
            if self.fallback_excluded is not None:
                raise ValueError("请先重试分析或确认采用本地规则")
            ids = [x["file_id"] for x in items]
            if not items or len(set(ids)) != len(ids) or not set(ids).issubset(self.files):
                raise ValueError("请重新选择有效的文件")
            folder = db.get_folder(self.folder_id)
            if not folder or folder["path"] != self.folder:
                raise ValueError("目录记录已更改，请重新扫描")
            tasks = [self._submission(item) for item in items]
            selection = set(ids)
            report = self._counts(selection)
            result = organizer.execute_archive(self.folder_id, self.folder, tasks)
            if not result.get("ok"):
                return result
            operations = db.list_operations(result["batch_id"])
            committed = [json.loads(o["decision"]) for o in operations if o["op_status"] == "moved"]
            report.update(moved=result["moved"], failed=result["failed"], in_place=result["skipped"],
                          manual=sum(bool(d.get("edited")) for d in committed),
                          reviewed=sum(bool(d.get("reviewed")) for d in committed),
                          hits=sum(bool(d.get("rule_id")) for d in committed),
                          considered=sum("accepted" in d for d in committed),
                          accepted=sum(d.get("accepted") is True for d in committed))
            try:
                db.save_report(result["batch_id"], report)
            except sqlite3.Error:
                result["warning"] = "归档结果如下，但报告未写入数据库。请检查磁盘空间和数据库权限。"
            for fid, record in zip(ids, result["results"]):
                if record["status"] in ("moved", "skipped"):
                    del self.files[fid]
                    del self.choices[fid]
            self.pending = None
            self.revision = _token()
            result.update(report=report, revision=self.revision)
            return result

    def _counts(self, selection):
        left = [v for k, v in self.choices.items() if k not in selection]
        groups = {v["duplicate_group"] for v in self.choices.values()
                  if v.get("duplicate_group") and v.get("is_duplicate")}
        return {"scanned": len(self.files), "selected": len(selection), "duplicate_groups": len(groups),
                "ignored": sum(v["action"] == "ignore" for v in left),
                "pending": sum(v["action"] == "review" for v in left),
                "unselected": sum(v["action"] == "move" for v in left), **self.plan}
