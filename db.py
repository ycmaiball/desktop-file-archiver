# -*- coding: utf-8 -*-
"""SQLite 数据访问层。

共 5 张表：
  folders          管理目录
  archive_batches  归档批次
  file_operations  文件操作与回滚明细
  custom_rules     用户自定义归档规则
  app_settings     系统配置（键值对）

所有模块都通过本文件真实读写数据库，不使用任何硬编码假数据。
每次操作使用独立连接（pywebview 的 js_api 运行在多线程环境，避免跨线程复用连接）。
"""
import json
import sqlite3
import datetime
import threading
from contextlib import contextmanager

from paths import DB_PATH, ensure_dirs

_lock = threading.RLock()

DEFAULT_SETTINGS = {
    "api_base_url": "https://api.openai.com/v1",
    "api_key": "",
    "model_name": "gpt-4o-mini",
    "ignore_exts": ".tmp,.lnk,.ini,.sys,.db,.log,.bak",
    "recursive": "0",
    "last_folder": "",
    "skip_empty": "0",
    "auto_rename": "1",
    # 多模态视觉识别（第 3 轮迭代）
    "vision_enabled": "0",
    "vision_model": "",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    path            TEXT UNIQUE NOT NULL,
    alias           TEXT DEFAULT '',
    last_scanned_at TEXT
);

CREATE TABLE IF NOT EXISTS archive_batches (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_id     INTEGER,
    created_at    TEXT,
    total_files   INTEGER DEFAULT 0,
    success_count INTEGER DEFAULT 0,
    status        TEXT DEFAULT 'applied',
    FOREIGN KEY (folder_id) REFERENCES folders(id)
);

CREATE TABLE IF NOT EXISTS file_operations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id        INTEGER,
    original_path   TEXT,
    new_path        TEXT,
    ai_category     TEXT,
    ai_reason       TEXT,
    is_duplicate    INTEGER DEFAULT 0,
    duplicate_group TEXT DEFAULT '',
    op_status       TEXT DEFAULT 'moved',
    error_msg       TEXT DEFAULT '',
    -- 归档前 AI 给出的原始建议目录，用于事后识别人工纠偏（偏好自学习）
    ai_original_folder TEXT DEFAULT '',
    FOREIGN KEY (batch_id) REFERENCES archive_batches(id)
);

CREATE TABLE IF NOT EXISTS custom_rules (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern       TEXT NOT NULL,
    match_type    TEXT DEFAULT 'keyword',
    target_folder TEXT NOT NULL,
    enabled       INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS app_settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE INDEX IF NOT EXISTS idx_ops_batch ON file_operations(batch_id);
CREATE INDEX IF NOT EXISTS idx_batches_folder ON archive_batches(folder_id);
"""


def now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def get_conn():
    """获取一个自动提交/回滚的数据库连接。"""
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA secure_delete = ON")
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """初始化数据库结构与默认配置（幂等，可重复调用）。"""
    with _lock, get_conn() as conn:
        conn.executescript(SCHEMA)
        # 可反复执行的增量迁移。旧记录不猜测原始建议、文件身份或目录归属。
        upgrades = {
            "file_operations": {
                "ai_original_folder": "TEXT DEFAULT ''",
                "file_identity": "TEXT DEFAULT ''",
                "created_dirs": "TEXT DEFAULT '[]'",
                "decision": "TEXT DEFAULT '{}'",
            },
            "archive_batches": {"report_json": "TEXT DEFAULT '{}'"},
            "custom_rules": {
                "hit_count": "INTEGER NOT NULL DEFAULT 0",
                "correction_count": "INTEGER NOT NULL DEFAULT 0",
            },
        }
        for table, columns in upgrades.items():
            cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
            for col, definition in columns.items():
                if col not in cols:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO app_settings(key, value) VALUES(?, ?)",
                (key, value),
            )


def _row_to_dict(row) -> dict:
    return dict(row) if row is not None else None


# --------------------------------------------------------------------------
# folders 管理目录
# --------------------------------------------------------------------------
def upsert_folder(path: str, alias: str = "") -> dict:
    """新增或更新目录记录，并刷新扫描时间。"""
    ts = now_str()
    with _lock, get_conn() as conn:
        row = conn.execute("SELECT * FROM folders WHERE path = ?", (path,)).fetchone()
        if row:
            # 已有记录只刷新扫描时间，保留用户自定义的别名（别名由设置页单独维护）
            conn.execute(
                "UPDATE folders SET last_scanned_at = ? WHERE id = ?",
                (ts, row["id"]),
            )
            fid = row["id"]
        else:
            cur = conn.execute(
                "INSERT INTO folders(path, alias, last_scanned_at) VALUES(?, ?, ?)",
                (path, alias or path, ts),
            )
            fid = cur.lastrowid
        row = conn.execute("SELECT * FROM folders WHERE id = ?", (fid,)).fetchone()
        return _row_to_dict(row)


def list_folders() -> list:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM folders ORDER BY id DESC").fetchall()
        return [_row_to_dict(r) for r in rows]


def get_folder(folder_id: int) -> dict:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM folders WHERE id = ?", (int(folder_id),)).fetchone()
        return _row_to_dict(row)


def update_folder_alias(folder_id: int, alias: str) -> dict:
    """修改目录显示别名（只改数据库，不改磁盘目录名）。"""
    with _lock, get_conn() as conn:
        row = conn.execute("SELECT * FROM folders WHERE id = ?", (int(folder_id),)).fetchone()
        if not row:
            return None
        conn.execute("UPDATE folders SET alias = ? WHERE id = ?", (alias or "", int(folder_id)))
        row = conn.execute("SELECT * FROM folders WHERE id = ?", (int(folder_id),)).fetchone()
        return _row_to_dict(row)


def delete_folder(folder_id: int) -> dict:
    """删除目录记录，并清理其批次与操作明细（不触碰磁盘文件）。"""
    with _lock, get_conn() as conn:
        row = conn.execute("SELECT * FROM folders WHERE id = ?", (int(folder_id),)).fetchone()
        if not row:
            return None
        batch_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM archive_batches WHERE folder_id = ?", (int(folder_id),)
        ).fetchall()]
        if batch_ids:
            placeholders = ",".join("?" for _ in batch_ids)
            conn.execute(f"DELETE FROM file_operations WHERE batch_id IN ({placeholders})", batch_ids)
            conn.execute("DELETE FROM archive_batches WHERE folder_id = ?", (int(folder_id),))
        conn.execute("DELETE FROM folders WHERE id = ?", (int(folder_id),))
        return {"folder": _row_to_dict(row), "deleted_batches": len(batch_ids)}


# --------------------------------------------------------------------------
# app_settings 配置
# --------------------------------------------------------------------------
def get_settings() -> dict:
    out = dict(DEFAULT_SETTINGS)
    with get_conn() as conn:
        for row in conn.execute("SELECT key, value FROM app_settings"):
            out[row["key"]] = row["value"]
    return out


def save_settings(data: dict) -> dict:
    if data.get("api_key"):
        raise ValueError("接口密钥只能存入系统凭据库")
    with _lock, get_conn() as conn:
        for key, value in data.items():
            conn.execute(
                "INSERT INTO app_settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, "" if value is None else str(value)),
            )
    return get_settings()


# --------------------------------------------------------------------------
# custom_rules 自定义规则
# --------------------------------------------------------------------------
def list_rules() -> list:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM custom_rules ORDER BY id DESC").fetchall()
        return [_row_to_dict(r) for r in rows]


def add_rule(pattern: str, match_type: str, target_folder: str, enabled: int = 1) -> dict:
    with _lock, get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO custom_rules(pattern, match_type, target_folder, enabled) VALUES(?, ?, ?, ?)",
            (pattern, match_type, target_folder, enabled),
        )
        row = conn.execute("SELECT * FROM custom_rules WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _row_to_dict(row)


def rule_exists(pattern: str, match_type: str, target_folder: str) -> bool:
    """判断库中是否已有完全相同的规则（忽略英文大小写，避免只差大小写重复推荐）。"""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM custom_rules WHERE lower(pattern) = ? AND lower(match_type) = ? "
            "AND lower(target_folder) = ? LIMIT 1",
            ((pattern or "").strip().lower(), (match_type or "").strip().lower(),
             (target_folder or "").strip().lower()),
        ).fetchone()
        return row is not None


def add_learned_rules(rules: list) -> int:
    """批量写入“偏好自学习”规则，返回实际新增条数。

    同一批次内重复、库中已存在、空关键字/空目录与非法匹配方式都会被跳过；
    所有写入在同一个事务中完成，避免只保存了一半。
    """
    added = 0
    with _lock, get_conn() as conn:
        for rule in rules or []:
            if not isinstance(rule, dict):
                continue
            pattern = (rule.get("pattern") or "").strip()
            match_type = (rule.get("match_type") or "keyword").strip().lower()
            target_folder = (rule.get("target_folder") or "").strip()
            if not pattern or not target_folder or match_type not in ("keyword", "ext"):
                continue
            # 用 lower() 比较：中文不受影响，英文关键字/目录大小写不同也不会重复
            exists = conn.execute(
                "SELECT 1 FROM custom_rules WHERE lower(pattern) = ? AND lower(match_type) = ? "
                "AND lower(target_folder) = ? LIMIT 1",
                (pattern.lower(), match_type, target_folder.lower()),
            ).fetchone()
            if exists:
                continue
            conn.execute(
                "INSERT INTO custom_rules(pattern, match_type, target_folder, enabled) VALUES(?, ?, ?, 1)",
                (pattern, match_type, target_folder),
            )
            added += 1
    return added


def set_rule_enabled(rule_id: int, enabled: int) -> None:
    with _lock, get_conn() as conn:
        conn.execute("UPDATE custom_rules SET enabled = ? WHERE id = ?", (1 if enabled else 0, rule_id))


def update_rule(rule_id: int, pattern: str, match_type: str, target_folder: str,
                enabled: int = None) -> dict:
    """编辑规则；未传 enabled 时保留原有启用状态。"""
    with _lock, get_conn() as conn:
        row = conn.execute("SELECT * FROM custom_rules WHERE id = ?", (int(rule_id),)).fetchone()
        if not row:
            return None
        new_enabled = row["enabled"] if enabled is None else (1 if enabled else 0)
        same = (row["pattern"], row["match_type"], row["target_folder"]) == (pattern, match_type, target_folder)
        conn.execute(
            "UPDATE custom_rules SET pattern = ?, match_type = ?, target_folder = ?, enabled = ?, "
            "hit_count = ?, correction_count = ? WHERE id = ?",
            (pattern, match_type, target_folder, new_enabled,
             row["hit_count"] if same else 0, row["correction_count"] if same else 0, int(rule_id)),
        )
        row = conn.execute("SELECT * FROM custom_rules WHERE id = ?", (int(rule_id),)).fetchone()
        return _row_to_dict(row)


def delete_rule(rule_id: int) -> None:
    with _lock, get_conn() as conn:
        conn.execute("DELETE FROM custom_rules WHERE id = ?", (rule_id,))


# --------------------------------------------------------------------------
# archive_batches 批次
# --------------------------------------------------------------------------
def create_batch(folder_id: int, total_files: int) -> int:
    with _lock, get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO archive_batches(folder_id, created_at, total_files, success_count, status) "
            "VALUES(?, ?, ?, 0, 'applied')",
            (folder_id, now_str(), total_files),
        )
        return cur.lastrowid


def finish_batch(batch_id: int, success_count: int, status: str = "applied") -> None:
    with _lock, get_conn() as conn:
        conn.execute(
            "UPDATE archive_batches SET success_count = ?, status = ? WHERE id = ?",
            (success_count, status, batch_id),
        )


def list_batches() -> list:
    sql = """
        SELECT b.*, f.path AS folder_path, f.alias AS folder_alias,
               (SELECT COUNT(*) FROM file_operations o WHERE o.batch_id = b.id) AS op_count,
               (SELECT COUNT(*) FROM file_operations o WHERE o.batch_id = b.id AND o.op_status IN ('moved','rollback_failed')) AS moved_count,
           (SELECT COUNT(*) FROM file_operations o WHERE o.batch_id=b.id AND o.op_status='rollback_failed') AS retry_count
        FROM archive_batches b
        LEFT JOIN folders f ON b.folder_id = f.id
        ORDER BY b.id DESC
    """
    with get_conn() as conn:
        return [_row_to_dict(r) for r in conn.execute(sql).fetchall()]


def get_batch(batch_id: int) -> dict:
    sql = """
        SELECT b.*, f.path AS folder_path, f.alias AS folder_alias
        FROM archive_batches b LEFT JOIN folders f ON b.folder_id = f.id
        WHERE b.id = ?
    """
    with get_conn() as conn:
        return _row_to_dict(conn.execute(sql, (batch_id,)).fetchone())


def delete_batch(batch_id: int) -> None:
    """删除历史记录（仅删除数据库记录，不改动磁盘上已归档的文件）。"""
    with _lock, get_conn() as conn:
        conn.execute("DELETE FROM file_operations WHERE batch_id = ?", (batch_id,))
        conn.execute("DELETE FROM archive_batches WHERE id = ?", (batch_id,))


# --------------------------------------------------------------------------
# file_operations 文件操作明细
# --------------------------------------------------------------------------
def add_operation(batch_id, original_path, new_path, ai_category, ai_reason,
                  is_duplicate=0, duplicate_group="", op_status="moved", error_msg="",
                  ai_original_folder="", file_identity="", created_dirs=None, decision=None) -> int:
    with _lock, get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO file_operations(batch_id, original_path, new_path, ai_category, ai_reason, "
            "is_duplicate, duplicate_group, op_status, error_msg, ai_original_folder, "
            "file_identity, created_dirs, decision) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (batch_id, original_path, new_path, ai_category, ai_reason,
             1 if is_duplicate else 0, duplicate_group or "", op_status, error_msg or "",
             ai_original_folder or "", file_identity, json.dumps(created_dirs or [], ensure_ascii=False),
             json.dumps(decision or {}, ensure_ascii=False)),
        )
        return cur.lastrowid


def record_move(op_id: int, decision: dict) -> None:
    """一次实移只统计一次规则命中，反复预览不重复计数。"""
    with _lock, get_conn() as conn:
        cur = conn.execute("UPDATE file_operations SET op_status='moved' WHERE id=? AND op_status='moving'",
                           (op_id,))
        if cur.rowcount and decision.get("rule_id"):
            conn.execute("UPDATE custom_rules SET hit_count=hit_count+1, "
                         "correction_count=correction_count+? WHERE id=?",
                         (int(bool(decision.get("folder_changed"))), decision["rule_id"]))


def save_report(batch_id, report):
    with _lock, get_conn() as conn:
        conn.execute("UPDATE archive_batches SET report_json=? WHERE id=?",
                     (json.dumps(report, ensure_ascii=False), int(batch_id)))


def list_operations(batch_id: int) -> list:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM file_operations WHERE batch_id = ? ORDER BY id ASC", (batch_id,)
        ).fetchall()
        return [_row_to_dict(r) for r in rows]


def get_operation(op_id: int) -> dict:
    """按明细 ID 读取单条归档记录，供单文件撤回使用。"""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM file_operations WHERE id = ?", (int(op_id),)).fetchone()
        return _row_to_dict(row)


def update_operation_status(op_id: int, op_status: str, error_msg: str = "") -> None:
    with _lock, get_conn() as conn:
        conn.execute(
            "UPDATE file_operations SET op_status = ?, error_msg = ? WHERE id = ?",
            (op_status, error_msg, op_id),
        )


def search_operations(keyword: str, limit: int = 300) -> list:
    """按文件名 / 分类 / 路径检索已归档的文件；keyword 为空时返回最近归档的文件。"""
    kw = f"%{keyword}%"
    if keyword:
        sql = """
            SELECT o.*, b.created_at, b.status AS batch_status, f.path AS folder_path
            FROM file_operations o
            JOIN archive_batches b ON o.batch_id = b.id
            LEFT JOIN folders f ON b.folder_id = f.id
            WHERE o.op_status = 'moved'
              AND (o.original_path LIKE ? OR o.new_path LIKE ? OR o.ai_category LIKE ?)
            ORDER BY b.id DESC, o.id ASC
            LIMIT ?
        """
        params = (kw, kw, kw, int(limit))
    else:
        sql = """
            SELECT o.*, b.created_at, b.status AS batch_status, f.path AS folder_path
            FROM file_operations o
            JOIN archive_batches b ON o.batch_id = b.id
            LEFT JOIN folders f ON b.folder_id = f.id
            WHERE o.op_status = 'moved'
            ORDER BY b.id DESC, o.id DESC
            LIMIT ?
        """
        params = (int(limit),)
    with get_conn() as conn:
        return [_row_to_dict(r) for r in conn.execute(sql, params).fetchall()]


# --------------------------------------------------------------------------
# 统计看板
# --------------------------------------------------------------------------
def stats() -> dict:
    with get_conn() as conn:
        reports = [json.loads(row["report_json"]) for row in conn.execute(
            "SELECT report_json FROM archive_batches WHERE report_json != '{}'")]
        total_moved = conn.execute(
            "SELECT COUNT(*) AS c FROM file_operations WHERE op_status = 'moved'"
        ).fetchone()["c"]
        duplicate_count = conn.execute(
            "SELECT COUNT(*) AS c FROM file_operations WHERE op_status = 'moved' AND is_duplicate = 1"
        ).fetchone()["c"]
        batch_total = conn.execute("SELECT COUNT(*) AS c FROM archive_batches").fetchone()["c"]
        batch_applied = conn.execute(
            "SELECT COUNT(*) AS c FROM archive_batches WHERE status = 'applied'"
        ).fetchone()["c"]
        folder_count = conn.execute("SELECT COUNT(*) AS c FROM folders").fetchone()["c"]

        cats = conn.execute(
            "SELECT COALESCE(NULLIF(ai_category, ''), '未分类') AS category, COUNT(*) AS c "
            "FROM file_operations WHERE op_status = 'moved' "
            "GROUP BY category ORDER BY c DESC LIMIT 12"
        ).fetchall()
        categories = [{"category": r["category"], "count": r["c"]} for r in cats]

        # 最近 7 天成功归档趋势
        trend = []
        today = datetime.date.today()
        rows = conn.execute(
            "SELECT substr(b.created_at, 1, 10) AS d, SUM(b.success_count) AS c "
            "FROM archive_batches b WHERE b.created_at >= ? GROUP BY d",
            ((today - datetime.timedelta(days=6)).strftime("%Y-%m-%d"),),
        ).fetchall()
        by_day = {r["d"]: (r["c"] or 0) for r in rows}
        for i in range(6, -1, -1):
            day = (today - datetime.timedelta(days=i)).strftime("%Y-%m-%d")
            trend.append({"date": day, "count": int(by_day.get(day, 0))})

    return {
        "total_files": total_moved,
        "ai_considered": sum(r.get("considered", 0) for r in reports),
        "ai_accepted": sum(r.get("accepted", 0) for r in reports),
        "rule_hits": sum(r.get("hits", 0) for r in reports),
        "manual_edits": sum(r.get("manual", 0) for r in reports),
        "duplicate_files": duplicate_count,
        "batch_total": batch_total,
        "batch_applied": batch_applied,
        "folder_count": folder_count,
        "categories": categories,
        "trend": trend,
    }
