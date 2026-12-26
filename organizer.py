# -*- coding: utf-8 -*-
"""文件执行与回滚模块。

代码侧严格把控：路径合法性校验、同名防覆盖、单文件失败不中断整批、事务化记录。
"""
import os
import re
import functools
import json
import logging
import threading

import scanner

import db

ILLEGAL_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class PathValidationError(ValueError):
    pass


def safe_filename(new_name: str, fallback: str = "未命名文件") -> str:
    """清洗文件名：去掉路径部分与非法字符，规避 Windows 保留名。"""
    if not new_name:
        return fallback
    # 只取最后一段，防止用户/模型塞入路径
    name = re.split(r"[\\/]", str(new_name).strip())[-1]
    name = ILLEGAL_CHARS.sub("_", name).strip().strip(".")
    if not name:
        return fallback
    stem, ext = os.path.splitext(name)
    if stem.split(".", 1)[0].rstrip().upper() in WINDOWS_RESERVED:
        stem = "_" + stem
    stem = stem[:100]
    ext = ext[:20]
    if not stem.strip() or stem.endswith(" "):
        raise PathValidationError("请检查文件名")
    return stem + ext


def safe_rel_folder(target: str) -> str:
    """把 AI 给出的目标目录清洗为安全的相对子目录（支持多级，拒绝 ..）。"""
    target = (target or "").strip()
    if not target:
        return "待人工确认"
    parts = re.split(r"[\\/]+", target)
    cleaned = []
    for part in parts:
        part = part.strip()
        if part in ("", "."):
            continue
        if part == "..":
            raise PathValidationError("目标目录包含非法的上级引用 '..'")
        part = ILLEGAL_CHARS.sub("_", part).strip().strip(".")
        if not part:
            continue
        if part.split(".")[0].upper() in WINDOWS_RESERVED:
            raise PathValidationError("目录包含 Windows 保留名称")
        cleaned.append(part[:60])
    if not cleaned:
        return "待人工确认"
    return os.path.join(*cleaned)


# 偏好自学习：从“被人工改了分类”的原文件名中提取可复用规则。
# 规则只从文件名提取，不读取正文、不调用任何大模型。
_DATE_NOISE = re.compile(
    r"(?<!\d)(?:19|20)\d{2}"
    r"(?:[-_.年]?(?:0?[1-9]|1[0-2])(?:[-_.月]?(?:0?[1-9]|[12]\d|3[01])日?)?)?(?!\d)"
)
_DUP_NOISE = re.compile(r"\(\s*\d+\s*\)|（\s*\d+\s*）|\[\s*\d+\s*\]")
_VERSION_NOISE = re.compile(r"(?i)(?<![a-z0-9])(?:v|ver|version)[ _-]?\d+(?:\.\d+)*(?![a-z0-9])")
_TITLE_NOISE_CN = re.compile(r"终版|最终版|定稿|修改版|修订版|副本|拷贝|备份|新版|旧版|新建|未命名")
_TITLE_NOISE_EN = re.compile(
    r"(?i)(?<![a-z])(?:copy|final|draft|backup|microsoft|word|excel|powerpoint)(?![a-z])"
)

# 这些词太泛，做成关键字会匹配到大量无关文件，宁可回退到扩展名规则。
_GENERIC_KEYWORDS = {
    "文档", "文件", "文本文档", "工作表", "演示文稿", "图片", "照片",
    "截图", "扫描件", "资料", "附件", "新建", "未命名",
    "img", "dsc", "screenshot", "image", "photo", "pic", "untitled",
}


def _clean_filename_stem(filename: str) -> str:
    """去掉日期、括号序号、版本号、终版/副本等噪音，保留可读的核心词段。"""
    stem = os.path.splitext(os.path.basename(filename or ""))[0]
    stem = _DATE_NOISE.sub(" ", stem)
    stem = _DUP_NOISE.sub(" ", stem)
    stem = _VERSION_NOISE.sub(" ", stem)
    stem = _TITLE_NOISE_CN.sub(" ", stem)
    stem = _TITLE_NOISE_EN.sub(" ", stem)
    stem = re.sub(r"[_\-\s]+", " ", stem)
    return re.sub(r"\s+", " ", stem).strip()


def extract_rule_candidate(filename: str):
    """从原文件名提取候选规则。

    优先取第一个有效词段中的中文词或英文核心词；找不到时回退为扩展名规则。
    返回 {"pattern": ..., "match_type": "keyword"|"ext"}，无可提取内容时返回 None。
    """
    for part in _clean_filename_stem(filename).split(" "):
        part = part.strip(" ._—-")
        if not part or part.isdigit():
            continue
        # 中文优先：取该词段里连续的中文，最多 12 字；例如“实验报告_终版(1)”→“实验报告”
        cn = re.search(r"[\u4e00-\u9fff]{2,}", part)
        if cn:
            word = cn.group(0)[:12]
            if word not in _GENERIC_KEYWORDS:
                return {"pattern": word, "match_type": "keyword"}
        # 没有中文时，取有区分度的英文词段（跳过 IMG、DSC、Screenshot 等泛词）
        en = re.search(r"[A-Za-z][A-Za-z0-9]{2,}", part)
        if en:
            word = en.group(0)[:20]
            if word.lower() not in _GENERIC_KEYWORDS:
                return {"pattern": word, "match_type": "keyword"}
    ext = os.path.splitext(filename or "")[1].lower()
    if ext:
        return {"pattern": ext, "match_type": "ext"}
    return None


def build_rule_suggestions(operations: list, rules: list) -> list:
    """从已移动明细中找出人工纠偏，生成去重后的候选规则建议。

    只处理 op_status == 'moved' 且归档前 AI 建议目录与最终目录不同的文件；
    已在 custom_rules 中存在的相同 (pattern, match_type, target_folder) 不再推荐。
    """
    existing = {
        ((r.get("pattern") or "").strip().lower(),
         (r.get("match_type") or "").strip().lower(),
         (r.get("target_folder") or "").strip().lower())
        for r in (rules or [])
    }
    seen = set()
    suggestions = []
    for op in operations or []:
        if op.get("op_status") != "moved":
            continue
        # 未改动已经展示的规则建议，不算人工纠偏。模型原始建议单独保留。
        decision = json.loads(op.get("decision") or "{}")
        original_folder = (decision.get("suggested_folder") or op.get("ai_original_folder") or "").strip()
        target_folder = (op.get("ai_category") or "").strip()
        if not original_folder or not target_folder:
            continue
        try:
            original_norm = safe_rel_folder(original_folder)
        except PathValidationError:
            original_norm = original_folder
        # 仅分隔符/大小写差异不算纠偏；用户接受目录本身不是偏好变化
        if original_norm.lower() == target_folder.lower():
            continue
        # “待人工确认”不是真正的分类偏好，不学习
        if target_folder == "待人工确认":
            continue
        filename = os.path.basename(op.get("original_path") or "")
        candidate = extract_rule_candidate(filename)
        if not candidate:
            continue
        key = (candidate["pattern"].lower(), candidate["match_type"], target_folder.lower())
        if key in existing or key in seen:
            continue
        seen.add(key)
        suggestions.append({
            "pattern": candidate["pattern"],
            "match_type": candidate["match_type"],
            "target_folder": target_folder,
            "sample_filename": filename,
        })
        if len(suggestions) >= 50:  # 防止一次归档生成过长的引导卡片
            break
    return suggestions


def ensure_unique_path(dest: str) -> str:
    """目标已存在时自动追加序号，避免静默覆盖。"""
    if not os.path.exists(dest):
        return dest
    directory, filename = os.path.split(dest)
    stem, ext = os.path.splitext(filename)
    i = 1
    while True:
        candidate = os.path.join(directory, f"{stem}({i}){ext}")
        if not os.path.lexists(candidate):
            return candidate
        i += 1


def ensure_restore_path(original: str) -> str:
    """原位置已有同名文件时，返回带 `_还原_N` 后缀的可用路径，绝不覆盖。"""
    if not os.path.lexists(original):
        return original
    directory, filename = os.path.split(original)
    stem, ext = os.path.splitext(filename)
    i = 1
    while True:
        candidate = os.path.join(directory, f"{stem}_还原_{i}{ext}")
        if not os.path.lexists(candidate):
            return candidate
        i += 1


def _within(base: str, path: str) -> bool:
    """判断路径是否位于 base 内（解析符号链接并忽略 Windows 大小写差异）。"""
    try:
        base = os.path.normcase(os.path.realpath(os.path.abspath(base)))
        path = os.path.normcase(os.path.realpath(os.path.abspath(path)))
        return os.path.commonpath([base, path]) == base
    except (OSError, ValueError):
        return False


_file_lock = threading.RLock()


def serialized(fn):
    @functools.wraps(fn)
    def locked(*args, **kwargs):
        with _file_lock:
            return fn(*args, **kwargs)
    return locked


def _move_file(src, dest):
    """Windows 的 rename 在目标已存在时失败，不回退到可覆盖同名文件的复制操作。"""
    if os.name == "nt":
        os.rename(src, dest)
    else:
        # 非 Windows 的源码测试同样避免 os.rename 静默覆盖现有文件。
        os.link(src, dest)
        try:
            os.unlink(src)
        except OSError:
            os.unlink(dest)
            raise


def _check_location(folder, path):
    if not folder or not _within(folder, path):
        raise PathValidationError("路径已越出所选目录，已跳过")
    # 不经链接、Windows 目录联接点或其他重解析点操作文件。
    here = os.path.abspath(path)
    root = os.path.normcase(os.path.abspath(folder))
    while os.path.normcase(here) != root:
        if os.path.lexists(here) and scanner.is_link(os.lstat(here)):
            raise PathValidationError("路径中包含链接或目录联接点，已跳过")
        parent = os.path.dirname(here)
        if here == parent:
            raise PathValidationError("路径不属于本次目录")
        here = parent


def check_unchanged(folder, path, identity):
    _check_location(folder, path)
    if not os.path.isfile(path):
        raise PathValidationError("源文件不存在" if not os.path.exists(path) else "源路径不是文件，已跳过")
    current = scanner.identity(path)
    if identity and current != identity:
        raise PathValidationError("文件已被替换或修改，请重新扫描后确认")
    return current


def _make_dirs(root, directory):
    missing = []
    here = directory
    while not os.path.exists(here):
        if os.path.normcase(here) == os.path.normcase(root):
            raise FileNotFoundError("整理根目录已不存在")
        missing.append(here)
        here = os.path.dirname(here)
    created = []
    for path in reversed(missing):
        _check_location(root, path)
        try:
            os.mkdir(path)
            created.append(path)
        except FileExistsError:
            _check_location(root, path)
    return created


def _same_path(left, right):
    return os.path.normcase(os.path.realpath(left)) == os.path.normcase(os.path.realpath(right))


def _failure(e):
    if isinstance(e, PathValidationError):
        return str(e)
    if isinstance(e, PermissionError):
        return "文件正在被其他程序占用或无权限，已跳过"
    return f"移动失败：{e}"


@serialized
def execute_archive(folder_id: int, folder_path: str, items: list) -> dict:
    """每个文件先记录计划、再移动、最后确认实移，单条失败不影响其他文件。"""
    folder_path = os.path.abspath(folder_path)
    if not os.path.isdir(folder_path):
        return {"ok": False, "error": "目标目录不存在"}
    items = [it for it in items if it.get("path")]
    auto_rename = str(db.get_settings().get("auto_rename", "1")) == "1"
    batch_id = db.create_batch(folder_id, len(items))
    results = []
    moved = failed = skipped = 0

    for it in items:
        orig = os.path.abspath(it["path"])
        target = it.get("target_folder") or "待人工确认"
        suggested = (it.get("ai_original_folder") or "").strip()[:200]
        reason = it.get("ai_reason", "")
        group = it.get("duplicate_group", "")
        duplicate = it.get("is_duplicate", 0)
        decision = dict(it.get("decision") or {})
        created = []
        op_id = None
        actual = False
        try:
            identity = check_unchanged(folder_path, orig, it.get("identity"))
            rel = safe_rel_folder(target)
            dest_dir = os.path.join(folder_path, rel)
            original_name = os.path.basename(orig)
            new_name = safe_filename(it.get("new_filename") or original_name, original_name)
            if os.path.splitext(original_name)[1].lower() != os.path.splitext(new_name)[1].lower():
                raise PathValidationError("请保留文件原来的扩展名")
            dest = os.path.join(dest_dir, new_name)
            _check_location(folder_path, dest)
            if _same_path(orig, dest):
                msg = "已在目标位置，保留原文件名"
                db.add_operation(batch_id, orig, dest, rel, reason, duplicate, group,
                                 "skipped", msg, suggested, decision=decision)
                results.append({"original_path": orig, "new_path": dest, "status": "skipped", "error": msg})
                skipped += 1
                continue
            if os.path.lexists(dest):
                if not auto_rename:
                    raise PathValidationError("目标位置已存在同名文件（已关闭自动追加序号）")
                dest = ensure_unique_path(dest)
            created = _make_dirs(folder_path, dest_dir)
            _check_location(folder_path, dest)
            # 目标路径先入库，意外退出后仍可定位。冲突自动加序号不计为人工改名。
            op_id = db.add_operation(batch_id, orig, dest, rel, reason, duplicate, group, "moving", "",
                                     suggested, identity, created, decision)
            check_unchanged(folder_path, orig, identity)
            _move_file(orig, dest)
            actual = True
            db.record_move(op_id, decision)
            results.append({"original_path": orig, "new_path": dest, "status": "moved", "error": ""})
            moved += 1
        except Exception as exc:
            if actual:
                # 文件已移动，保留 moving 供下次启动核对，不把它误报为仍在原处。
                logging.exception("移动后无法更新明细 #%s", op_id)
                results.append({"original_path": orig, "new_path": dest, "status": "moved",
                                "error": "文件已移动，历史记录待重新启动核对"})
                moved += 1
                continue
            msg = _failure(exc)
            if op_id is None:
                db.add_operation(batch_id, orig, "", target, reason, duplicate, group,
                                 "failed", msg, suggested, decision=decision)
            else:
                db.update_operation_status(op_id, "failed", msg)
            _remove_empty_dirs(created, folder_path)
            results.append({"original_path": orig, "new_path": "", "status": "failed", "error": msg})
            failed += 1

    db.finish_batch(batch_id, moved, "applied" if moved else ("failed" if failed else "skipped"))
    suggestions = build_rule_suggestions(db.list_operations(batch_id), db.list_rules())
    uncertain = any(r["status"] == "moved" and r["error"] for r in results)
    return {
        "warning": "部分文件已移动，但记录未更新。请重新启动以核对历史。" if uncertain else "",
        "ok": True, "batch_id": batch_id, "total": len(items), "moved": moved,
        "failed": failed, "skipped": skipped, "results": results, "rule_suggestions": suggestions,
    }


@serialized
def recover_pending():
    """只核对意外中断的操作记录，不在启动时主动移动用户文件。"""
    with db.get_conn() as conn:
        records = [dict(row) for row in conn.execute(
            "SELECT * FROM file_operations WHERE op_status='moving'")]
    for op in records:
        try:
            exact = (not os.path.lexists(op["original_path"])
                     and scanner.identity(op["new_path"]) == op["file_identity"])
        except OSError:
            exact = False
        if exact:
            db.record_move(op["id"], json.loads(op["decision"]))
        else:
            db.update_operation_status(op["id"], "failed", "上次操作中断，请核对原位置和目标位置")
    for batch_id in {row["batch_id"] for row in records}:
        count = sum(o["op_status"] == "moved" for o in db.list_operations(batch_id))
        db.finish_batch(batch_id, count, "applied" if count else "failed")


def _created_dirs(batch_id):
    """仅清理本批实际新建的目录；旧版没有证据的目录保留。"""
    dirs = set()
    for row in db.list_operations(batch_id):
        if row["op_status"] in ("moved", "rolled_back", "rollback_failed"):
            dirs.update(json.loads(row.get("created_dirs") or "[]"))
    return dirs


def _remove_empty_dirs(dirs: set, folder_root: str) -> list:
    """自底向上删除整理根目录内的空子目录；非空或根目录本身绝不删除。"""
    removed = []
    if not dirs or not folder_root:
        return removed
    root = os.path.abspath(folder_root)
    for d in sorted(dirs, key=lambda p: p.count(os.sep), reverse=True):
        try:
            _check_location(root, d)
            if not os.path.isdir(d):
                continue
            if not _within(root, d) or os.path.normcase(os.path.abspath(d)) == os.path.normcase(root):
                continue
            if not os.listdir(d):
                os.rmdir(d)
                removed.append(d)
        except (OSError, PathValidationError):
            # 清理失败不影响撤回结果，目录留待用户后续处理
            continue
    return removed


def _sync_batch_status(batch_id: int, batch: dict = None) -> dict:
    """根据明细状态同步批次状态，并返回剩余 moved / 已撤回 / 撤回失败数量。"""
    ops = db.list_operations(batch_id)
    moved = sum(1 for o in ops if o["op_status"] == "moved")
    restored = sum(1 for o in ops if o["op_status"] == "rolled_back")
    failed = sum(1 for o in ops if o["op_status"] == "rollback_failed")

    if failed and not restored:
        status = "rollback_failed"
    elif moved == 0 and failed == 0 and restored:
        status = "rolled_back"          # 本轮全部成功
    elif restored > 0 and (moved > 0 or failed > 0):
        status = "partially_rolled_back"  # 部分成功，剩余或失败条目仍可查看
    else:
        status = "applied"             # 仍有文件待撤回

    batch = batch or db.get_batch(batch_id)
    db.finish_batch(batch_id, batch["success_count"] if batch else 0, status)
    return {"status": status, "moved": moved, "restored": restored, "failed": failed}


def _restore_operation(op: dict, folder_root: str) -> dict:
    """撤回单条明细。所有文件系统异常都转为 rollback_failed，不向上抛出。"""
    new_path = (op.get("new_path") or "").strip()
    original = (op.get("original_path") or "").strip()
    result = {
        "id": op["id"],
        "original_path": original,
        "new_path": new_path,
        "restored_path": "",
        "renamed": False,
        "status": "rollback_failed",
        "error": "",
    }

    try:
        if not new_path or not original or not os.path.isdir(folder_root):
            raise PathValidationError("整理根目录或文件路径缺失，请核对历史记录")
        _check_location(folder_root, new_path)
        _check_location(folder_root, original)
        if os.path.isfile(new_path) and op.get("file_identity"):
            if scanner.identity(new_path) != op["file_identity"]:
                raise PathValidationError("归档文件已被替换或修改，已停止撤回，请人工核对")
    except (PathValidationError, OSError) as exc:
        result["error"] = str(exc)
        db.update_operation_status(op["id"], "rollback_failed", str(exc))
        return result
    if not new_path or not os.path.exists(new_path):
        msg = "目标文件已不存在或已被移动"
        db.update_operation_status(op["id"], "rollback_failed", msg)
        result["error"] = msg
        return result
    if not os.path.isfile(new_path):
        msg = "目标路径不是文件，无法撤回"
        db.update_operation_status(op["id"], "rollback_failed", msg)
        result["error"] = msg
        return result
    if not original:
        msg = "原始路径为空，无法撤回"
        db.update_operation_status(op["id"], "rollback_failed", msg)
        result["error"] = msg
        return result

    # 极端情况下文件已经在原位置：视为已还原，不重复移动
    try:
        if os.path.normcase(os.path.realpath(new_path)) == os.path.normcase(os.path.realpath(original)):
            db.update_operation_status(op["id"], "rolled_back", "")
            result.update(status="rolled_back", restored_path=new_path)
            return result
    except OSError:
        pass

    try:
        # 原目录可能在归档后被用户删除，撤回前自动重建
        parent = os.path.dirname(original)
        if parent:
            os.makedirs(parent, exist_ok=True)

        dest = ensure_restore_path(original)
        renamed = os.path.normcase(os.path.abspath(dest)) != os.path.normcase(os.path.abspath(original))
        _check_location(folder_root, dest)
        _move_file(new_path, dest)
        note = ""
        if renamed:
            note = f"原位置已存在同名文件，已恢复为「{os.path.basename(dest)}」"
        db.update_operation_status(op["id"], "rolled_back", note)
        result.update(status="rolled_back", restored_path=dest, renamed=renamed)
        return result
    except PermissionError:
        msg = "文件正在被其他程序占用，无法撤回"
        db.update_operation_status(op["id"], "rollback_failed", msg)
        result["error"] = msg
        return result
    except (OSError, PathValidationError) as e:
        msg = f"撤回失败：{e}"
        db.update_operation_status(op["id"], "rollback_failed", msg)
        result["error"] = msg
        return result
    except Exception as e:  # 兜底：单个文件异常绝不中断整批
        msg = f"撤回失败：{e}"
        db.update_operation_status(op["id"], "rollback_failed", msg)
        result["error"] = msg
        return result


def _batch_root(batch: dict, ops: list) -> str:
    """取得批次对应的整理根目录；目录记录缺失时回退到首条原始路径的父目录。"""
    root = batch.get("folder_path") if batch else ""
    if not root and ops:
        root = os.path.dirname(os.path.abspath(ops[0]["original_path"]))
    return os.path.abspath(root) if root else ""


@serialized
def rollback_batch(batch_id: int) -> dict:
    """一键撤销：按 ID 倒序把 new_path 还原到 original_path，并清理空子目录。"""
    batch = db.get_batch(batch_id)
    if not batch:
        return {"ok": False, "error": "批次不存在"}
    if batch["status"] == "rolled_back":
        return {"ok": False, "error": "该批次已撤销，无需重复操作"}

    # 成功项不重复撤回，允许释放占用后重试。
    ops = sorted(
        [o for o in db.list_operations(batch_id) if o["op_status"] in ("moved", "rollback_failed")],
        key=lambda o: o["id"],
        reverse=True,
    )
    if not ops:
        state = _sync_batch_status(batch_id, batch)
        return {
            "ok": True, "restored": 0, "failed": 0, "remaining": state["moved"] + state["failed"],
            "status": state["status"], "results": [], "cleaned_dirs": [],
            "message": "该批次没有可撤销的文件",
        }

    folder_root = _batch_root(batch, ops)
    results = []
    touched_dirs = _created_dirs(batch_id)
    restored = failed = renamed = 0

    for op in ops:
        item = _restore_operation(op, folder_root)
        results.append(item)
        if item["status"] == "rolled_back":
            restored += 1
            if item.get("renamed"):
                renamed += 1
        else:
            failed += 1

    cleaned = _remove_empty_dirs(touched_dirs, folder_root)
    state = _sync_batch_status(batch_id, batch)

    parts = []
    parts.append(f"已成功还原 {restored} 个文件" if restored else "没有文件被还原")
    if failed:
        parts.append(f"{failed} 个未能撤回")
    if renamed:
        parts.append(f"{renamed} 个因重名以「_还原_N」保存")
    if cleaned:
        parts.append(f"清理 {len(cleaned)} 个空目录")
    message = "，".join(parts)

    return {
        "ok": True,
        "restored": restored,
        "failed": failed,
        "remaining": state["moved"] + state["failed"],
        "status": state["status"],
        "results": results,
        "cleaned_dirs": cleaned,
        "message": message,
    }


@serialized
def rollback_single_operation(op_id: int) -> dict:
    """撤回单条归档记录；成功后若批次下所有 moved 均已撤回，则同步批次为 rolled_back。"""
    op = db.get_operation(op_id)
    if not op:
        return {"ok": False, "error": "操作记录不存在"}
    batch = db.get_batch(op["batch_id"])
    if not batch:
        return {"ok": False, "error": "批次不存在"}
    if op["op_status"] not in ("moved", "rollback_failed"):
        return {"ok": False, "error": "该文件当前状态无法撤回（可能已被撤回或原本未移动）"}

    folder_root = _batch_root(batch, [op])
    touched_dirs = _created_dirs(op["batch_id"])
    item = _restore_operation(op, folder_root)
    cleaned = _remove_empty_dirs(touched_dirs, folder_root)
    state = _sync_batch_status(op["batch_id"], batch)

    restored = 1 if item["status"] == "rolled_back" else 0
    failed = 1 - restored
    if restored:
        message = "已成功还原 1 个文件"
        if item.get("renamed"):
            message += f"（原位置同名，已保存为「{os.path.basename(item['restored_path'])}」）"
    else:
        message = f"撤回失败：{item.get('error') or '未知原因'}"
    if cleaned:
        message += f"，清理 {len(cleaned)} 个空目录"

    return {
        "ok": True,
        "restored": restored,
        "failed": failed,
        "remaining": state["moved"] + state["failed"],
        "status": state["status"],
        "results": [item],
        "cleaned_dirs": cleaned,
        "message": message,
    }
