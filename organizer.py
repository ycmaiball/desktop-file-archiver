# -*- coding: utf-8 -*-
"""文件执行与回滚模块。

代码侧严格把控：路径合法性校验、同名防覆盖、单文件失败不中断整批、事务化记录。
"""
import os
import re
import shutil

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
    if stem.upper() in WINDOWS_RESERVED:
        stem = "_" + stem
    stem = stem[:100]
    ext = ext[:20]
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
        cleaned.append(part[:60])
    if not cleaned:
        return "待人工确认"
    return os.path.join(*cleaned)


def ensure_unique_path(dest: str) -> str:
    """目标已存在时自动追加序号，避免静默覆盖。"""
    if not os.path.exists(dest):
        return dest
    directory, filename = os.path.split(dest)
    stem, ext = os.path.splitext(filename)
    i = 1
    while True:
        candidate = os.path.join(directory, f"{stem}({i}){ext}")
        if not os.path.exists(candidate):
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


def execute_archive(folder_id: int, folder_path: str, items: list) -> dict:
    """执行归档：按建议创建子目录并移动文件，逐条记录数据库。

    items: [{path, target_folder, new_filename, ai_category, ai_reason, is_duplicate, duplicate_group}]
    """
    folder_path = os.path.abspath(folder_path)
    if not os.path.isdir(folder_path):
        return {"ok": False, "error": "目标目录不存在"}

    items = [it for it in items if it.get("path")]
    auto_rename = str(db.get_settings().get("auto_rename", "1")) == "1"
    batch_id = db.create_batch(folder_id, len(items))
    results = []
    moved = failed = 0

    for it in items:
        orig = os.path.abspath(it["path"])
        target_folder = it.get("target_folder", "待人工确认")
        if not _within(folder_path, orig):
            msg = "源文件不在所选整理目录内，已拦截"
            db.add_operation(batch_id, orig, "", target_folder, it.get("ai_reason", ""),
                             it.get("is_duplicate", 0), it.get("duplicate_group", ""),
                             "failed", msg)
            results.append({"original_path": orig, "new_path": "", "status": "failed", "error": msg})
            failed += 1
            continue
        try:
            rel = safe_rel_folder(target_folder)
            dest_dir = os.path.join(folder_path, rel)
            if not _within(folder_path, dest_dir):
                raise PathValidationError("目标目录越界，已拦截")
        except PathValidationError as e:
            db.add_operation(batch_id, orig, "", target_folder, it.get("ai_reason", ""),
                             it.get("is_duplicate", 0), it.get("duplicate_group", ""),
                             "failed", str(e))
            results.append({"original_path": orig, "new_path": "", "status": "failed", "error": str(e)})
            failed += 1
            continue

        if not os.path.isfile(orig):
            msg = "源文件不存在" if not os.path.exists(orig) else "源路径不是文件，已跳过"
            db.add_operation(batch_id, orig, "", target_folder, it.get("ai_reason", ""),
                             it.get("is_duplicate", 0), it.get("duplicate_group", ""),
                             "failed", msg)
            results.append({"original_path": orig, "new_path": "", "status": "failed", "error": msg})
            failed += 1
            continue

        try:
            os.makedirs(dest_dir, exist_ok=True)
            new_name = safe_filename(it.get("new_filename") or os.path.basename(orig), os.path.basename(orig))
            dest = os.path.join(dest_dir, new_name)
            if os.path.exists(dest):
                if not auto_rename:
                    raise FileExistsError("目标位置已存在同名文件（已关闭自动追加序号）")
                dest = ensure_unique_path(dest)
            if os.path.normcase(os.path.realpath(dest)) == os.path.normcase(os.path.realpath(orig)):
                raise FileExistsError("目标位置与源文件相同，已跳过")
            shutil.move(orig, dest)

            db.add_operation(batch_id, orig, dest, rel, it.get("ai_reason", ""),
                             it.get("is_duplicate", 0), it.get("duplicate_group", ""),
                             "moved", "")
            results.append({"original_path": orig, "new_path": dest, "status": "moved", "error": ""})
            moved += 1
        except PermissionError:
            msg = "文件正在被其他程序占用或无权限，已跳过"
            db.add_operation(batch_id, orig, "", target_folder, it.get("ai_reason", ""),
                             it.get("is_duplicate", 0), it.get("duplicate_group", ""), "failed", msg)
            results.append({"original_path": orig, "new_path": "", "status": "failed", "error": msg})
            failed += 1
        except OSError as e:
            msg = f"移动失败：{e}"
            db.add_operation(batch_id, orig, "", target_folder, it.get("ai_reason", ""),
                             it.get("is_duplicate", 0), it.get("duplicate_group", ""), "failed", msg)
            results.append({"original_path": orig, "new_path": "", "status": "failed", "error": msg})
            failed += 1
        except Exception as e:  # 兜底，任何单文件异常都不中断整批
            msg = f"未知错误：{e}"
            db.add_operation(batch_id, orig, "", target_folder, it.get("ai_reason", ""),
                             it.get("is_duplicate", 0), it.get("duplicate_group", ""), "failed", msg)
            results.append({"original_path": orig, "new_path": "", "status": "failed", "error": msg})
            failed += 1

    db.finish_batch(batch_id, moved, "applied")
    return {
        "ok": True,
        "batch_id": batch_id,
        "total": len(items),
        "moved": moved,
        "failed": failed,
        "results": results,
    }


def rollback_batch(batch_id: int) -> dict:
    """一键撤销：把 new_path 逐一还原到 original_path，并清理产生的空目录。"""
    batch = db.get_batch(batch_id)
    if not batch:
        return {"ok": False, "error": "批次不存在"}
    if batch["status"] == "rolled_back":
        return {"ok": False, "error": "该批次已撤销，无需重复操作"}

    ops = [o for o in db.list_operations(batch_id) if o["op_status"] == "moved"]
    if not ops:
        db.finish_batch(batch_id, batch["success_count"], "rolled_back")
        return {"ok": True, "restored": 0, "failed": 0, "remaining": 0, "message": "该批次没有可撤销的文件"}

    folder_root = os.path.abspath(
        batch.get("folder_path") or (os.path.dirname(os.path.abspath(ops[0]["original_path"])) if ops else "")
    )
    restored = failed = 0
    touched_dirs = set()

    for op in ops:
        new_path = op["new_path"]
        original = op["original_path"]
        if not new_path or not os.path.exists(new_path):
            db.update_operation_status(op["id"], "moved", "目标文件已不存在，无法恢复")
            failed += 1
            continue
        try:
            parent = os.path.dirname(original)
            os.makedirs(parent, exist_ok=True)
            if os.path.exists(original):
                db.update_operation_status(op["id"], "moved", "原位置已存在同名文件，跳过恢复")
                failed += 1
                continue
            shutil.move(new_path, original)
            db.update_operation_status(op["id"], "rolled_back", "")
            # 记录新路径的所有祖先目录，回滚后自底向上清理空目录
            d = os.path.dirname(os.path.abspath(new_path))
            while d and _within(folder_root, d) and os.path.normcase(d) != os.path.normcase(folder_root):
                touched_dirs.add(d)
                parent = os.path.dirname(d)
                if parent == d:
                    break
                d = parent
            restored += 1
        except PermissionError:
            db.update_operation_status(op["id"], "moved", "文件被占用或无权限，恢复失败")
            failed += 1
        except OSError as e:
            db.update_operation_status(op["id"], "moved", f"恢复失败：{e}")
            failed += 1

    # 清理因归档而新建、现已为空的子目录（自底向上）
    for d in sorted(touched_dirs, key=lambda p: p.count(os.sep), reverse=True):
        try:
            if os.path.isdir(d) and not os.listdir(d) and (not folder_root or _within(folder_root, d)) and os.path.abspath(d) != os.path.abspath(folder_root):
                os.rmdir(d)
        except OSError:
            pass

    remaining = len([o for o in db.list_operations(batch_id) if o["op_status"] == "moved"])
    status = "rolled_back" if remaining == 0 else "applied"
    db.finish_batch(batch_id, batch["success_count"], status)

    return {
        "ok": True,
        "restored": restored,
        "failed": failed,
        "remaining": remaining,
        "status": status,
        "message": "撤销完成" if remaining == 0 else f"已恢复 {restored} 个，仍有 {remaining} 个未能恢复",
    }
