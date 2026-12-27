"""本机文件版本库。只保存确认过的文件，完整内容按 SHA-256 去重。"""
from contextlib import contextmanager
from datetime import datetime
import hashlib
import logging
import os
import re
import secrets
import sqlite3
import sys
import threading
import time

import db
import organizer
from paths import DATA_DIR
import scanner
import version_diff

BLOCK = 1024 * 1024
MAX_GROUP = 30
AUTO_LIMIT = 20
_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL, path_key TEXT UNIQUE NOT NULL,
    identity TEXT NOT NULL, serial INTEGER NOT NULL DEFAULT 0,
    auto_save INTEGER NOT NULL DEFAULT 0, notice TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS objects (
    id INTEGER PRIMARY KEY, sha TEXT UNIQUE NOT NULL, size INTEGER NOT NULL, content BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL, name TEXT NOT NULL, captured TEXT NOT NULL, modified TEXT NOT NULL,
    oid INTEGER NOT NULL REFERENCES objects(id), note TEXT NOT NULL,
    final INTEGER NOT NULL DEFAULT 0, automatic INTEGER NOT NULL DEFAULT 0,
    UNIQUE(doc,seq)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_final ON revisions(doc) WHERE final=1;
CREATE INDEX IF NOT EXISTS object_use ON revisions(oid);
"""
_REV = """SELECT r.*,o.sha,o.size FROM revisions r JOIN objects o ON o.id=r.oid """
_SUFFIX = re.compile(
    r"(?:[\s._\-·]*(?:[(（]\s*\d+\s*[)）]|v(?:er(?:sion)?)?\s*\d+(?:\.\d+)*|"
    r"第[一二三四五六七八九十\d]+[版稿]|初稿|草稿|定稿|终稿|修订版|终版|最终版|最新版|"
    r"修改版|正式版|副本|备份|final|copy|rev\d+))+$", re.I)


def family(name):
    stem, ext = os.path.splitext(name)
    return _SUFFIX.sub("", stem).strip().casefold(), ext.lower()


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _doc(con, doc):
    row = con.execute("SELECT * FROM documents WHERE id=?", (int(doc),)).fetchone()
    if not row:
        raise ValueError("记录已移除，请刷新版本列表")
    return row


def _revision(con, rev):
    row = con.execute(_REV + "WHERE r.id=?", (int(rev),)).fetchone()
    if not row:
        raise ValueError("版本已移除，请刷新后重试")
    return row


def _note(text):
    if not isinstance(text, str) or len(text.strip()) > 120:
        raise ValueError("备注最多 120 个字")
    return text.strip()


def _metadata(path):
    path = os.path.abspath(path)
    if _key(os.path.realpath(path)) != _key(path) or scanner.is_link(os.lstat(path)):
        raise ValueError("请选择原文件，不能通过链接或目录联接点保存版本")
    if organizer._within(DATA_DIR, path) or _key(path) == _key(sys.executable):
        raise ValueError("不能收录程序自身或数据目录")
    for suffix in ("", ".finder.sqlite3", ".versions.sqlite3"):
        name = _key(str(db.DB_PATH) + suffix)
        if _key(path) in {name, name + "-journal", name + "-wal", name + "-shm"}:
            raise ValueError("不能收录应用数据库")
    if os.path.splitext(path)[1].lower() in (".lnk", ".url"):
        raise ValueError("请直接选择原文件")
    identity = scanner.identity(path)
    stat = os.stat(path, follow_symlinks=False)
    if stat.st_size > scanner.MAX_FILE_SIZE_MB * BLOCK:
        raise ValueError(f"单份文件最大 {scanner.MAX_FILE_SIZE_MB} MB")
    return {"path": path, "identity": identity, "size": stat.st_size,
            "name": os.path.basename(path), "mtime": stat.st_mtime,
            "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")}


def _verify(info):
    if _metadata(info["path"])["identity"] != info["identity"]:
        raise ValueError("文件在确认期间发生变化，请重新选择或保存")


def _snapshot(con, doc, info, note, automatic=False):
    _verify(info)
    total = info["size"]
    digest = hashlib.sha256()
    with open(info["path"], "rb") as file:
        # 先核对内容，重复保存不写入大型 BLOB。
        for block in iter(lambda: file.read(BLOCK), b""):
            digest.update(block)
        sha = digest.hexdigest()
        _verify(info)
        obj = con.execute("SELECT id FROM objects WHERE sha=?", (sha,)).fetchone()
        if obj:
            oid = obj["id"]
        else:
            oid = con.execute("INSERT INTO objects(sha,size,content) VALUES(?,?,zeroblob(?))",
                              (sha, total, total)).lastrowid
            if total:
                file.seek(0)
                check = hashlib.sha256()
                with con.blobopen("objects", "content", oid) as blob:
                    for block in iter(lambda: file.read(BLOCK), b""):
                        blob.write(block)
                        check.update(block)
                if check.hexdigest() != sha:
                    raise ValueError("保存期间文件内容发生变化，本次未写入版本库")
            _verify(info)
    latest = con.execute("SELECT oid FROM revisions WHERE doc=? ORDER BY seq DESC LIMIT 1", (doc,)).fetchone()
    if latest and latest["oid"] == oid:
        return False
    seq = _doc(con, doc)["serial"] + 1
    con.execute("""INSERT INTO revisions(doc,seq,name,captured,modified,oid,note,automatic)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (doc, seq, info["name"], db.now_str(), info["modified"], oid, note, int(automatic)))
    con.execute("UPDATE documents SET serial=? WHERE id=?", (seq, doc))
    return True


class Versions:
    def __init__(self):
        self.path = str(db.DB_PATH) + ".versions.sqlite3"
        self.lock = threading.RLock()
        self._pending = None
        self._ready = False

    @contextmanager
    def _connect(self, write=False):
        with self.lock:
            con = sqlite3.connect(self.path, timeout=10)
            con.row_factory = sqlite3.Row
            try:
                con.execute("PRAGMA foreign_keys=ON")
                con.execute("PRAGMA secure_delete=ON")
                if not self._ready:
                    con.executescript(_SCHEMA)
                    self._ready = True
                with con:
                    con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                    yield con
            finally:
                con.close()

    def prepare(self, paths=None, doc=0, relink=False, focus=""):
        doc = int(doc)
        if doc:
            with self._connect() as con:
                prior = _doc(con, doc)
                if not relink:
                    paths = [prior["path"]]
        if not paths or len(paths) > MAX_GROUP or (doc and len(paths) != 1):
            raise ValueError(f"每组请选择 1 到 {MAX_GROUP} 份文件")
        files = []
        for path in paths:
            try:
                files.append(_metadata(path))
            except OSError:
                raise ValueError("文件无法访问。请检查位置或重新关联工作文件") from None
        exts = {os.path.splitext(f["name"])[1].lower() for f in files}
        if len(exts) != 1 or (doc and os.path.splitext(prior["path"])[1].lower() not in exts):
            raise ValueError("同一份文件的不同版本应使用相同扩展名")
        files.sort(key=lambda f: (f["mtime"], f["name"].casefold()))
        working = next((i for i, f in enumerate(files) if f["path"] == focus), len(files) - 1)
        token = secrets.token_urlsafe(24)
        with self.lock:
            self._pending = (token, doc, files, prior["path"] if doc else "")
        return {"ok": True, "token": token, "working": working, "doc": doc,
                "files": [{k: f[k] for k in ("name", "path", "size", "modified")} for f in files]}

    def save(self, token, selected, working, note):
        note = _note(note)
        with self._connect(write=True) as con:
            if not self._pending or token != self._pending[0]:
                raise ValueError("选择已失效，请重新确认文件")
            _, doc, files, prior = self._pending
            self._pending = None
            if (not isinstance(selected, list) or type(working) is not int or working not in selected
                    or not all(type(i) is int and 0 <= i < len(files) for i in selected)
                    or len(set(selected)) != len(selected)):
                raise ValueError("请指定一份已勾选的工作文件")
            current = files[working]
            path = current["path"]
            if doc and _doc(con, doc)["path"] != prior:
                raise ValueError("工作文件已移动，请重新选择")
            exists = con.execute("SELECT id FROM documents WHERE path_key=?", (_key(path),)).fetchone()
            if exists and exists["id"] != doc:
                raise ValueError("该工作文件已在版本管理中，请打开已有记录保存新版本")
            if not doc:
                doc = con.execute("INSERT INTO documents(path,path_key,identity) VALUES(?,?,?)",
                                  (path, _key(path), current["identity"])).lastrowid
            added = 0
            for i in sorted(j for j in selected if j != working) + [working]:
                label = note if i == working else "导入旧稿"
                added += _snapshot(con, doc, files[i], label)
            con.execute("""UPDATE documents SET path=?,path_key=?,identity=?,notice='',
                        auto_save=CASE WHEN path_key=? THEN auto_save ELSE 0 END WHERE id=?""",
                        (path, _key(path), current["identity"], _key(path), doc))
            return {"ok": True, "doc": doc, "added": added, "skipped": len(selected) - added}

    def library(self, selected=0):
        with self._connect() as con:
            documents = []
            rows = con.execute("""SELECT d.*,count(r.id) AS count,max(r.id) AS newest,
                               max(CASE WHEN r.final THEN r.seq END) AS final_seq
                               FROM documents d JOIN revisions r ON r.doc=d.id
                               GROUP BY d.id ORDER BY newest DESC""")
            for r in rows:
                item = dict(r)
                item["name"] = os.path.basename(r["path"])
                try:
                    same = scanner.identity(r["path"]) == r["identity"]
                    item["state"] = "saved" if same else "changed"
                except OSError:
                    item["state"] = "missing"
                item.pop("identity")
                item.pop("path_key")
                documents.append(item)
            active = next((d for d in documents if d["id"] == int(selected)), None)
            if not active and documents:
                active = documents[0]
            revisions = []
            if active:
                for row in con.execute(_REV + "WHERE r.doc=? ORDER BY r.seq DESC", (active["id"],)):
                    item = dict(row)
                    item.pop("oid")
                    revisions.append(item)
            size = con.execute("SELECT coalesce(sum(size),0) FROM objects").fetchone()[0]
            return {"ok": True, "documents": documents, "active": active, "items": revisions,
                    "bytes": size, "count": sum(d["count"] for d in documents)}

    def compare(self, a, b):
        with self._connect() as con:
            left, right = _revision(con, a), _revision(con, b)
            if left["doc"] != right["doc"] or left["id"] == right["id"]:
                raise ValueError("请选择同一文件的两个不同版本")
            return version_diff.compare(con, left, right)

    def annotate(self, rev, note, final):
        with self._connect(write=True) as con:
            row = _revision(con, rev)
            if final is True:
                con.execute("UPDATE revisions SET final=0 WHERE doc=?", (row["doc"],))
            con.execute("UPDATE revisions SET note=?,final=? WHERE id=?",
                        (_note(note), int(final is True), row["id"]))
            return {"ok": True}

    def remove(self, doc, rev, newest):
        with self._connect(write=True) as con:
            item = _doc(con, doc)
            last = con.execute("SELECT max(id) FROM revisions WHERE doc=?", (item["id"],)).fetchone()[0]
            if last != int(newest):
                raise ValueError("版本记录已变化，请刷新后重新确认")
            if rev:
                r = _revision(con, rev)
                if r["doc"] != item["id"] or r["final"]:
                    raise ValueError("请先取消定稿标记，再删除对应版本")
                n = con.execute("SELECT count(*) FROM revisions WHERE doc=?", (r["doc"],)).fetchone()[0]
                if n <= 1:
                    raise ValueError("仅剩一个版本。如需清理，请移除整组记录")
                con.execute("DELETE FROM revisions WHERE id=?", (r["id"],))
                if last == r["id"]:
                    con.execute("UPDATE documents SET identity='',auto_save=0 WHERE id=?", (r["doc"],))
            else:
                con.execute("DELETE FROM documents WHERE id=?", (item["id"],))
            con.execute("DELETE FROM objects WHERE NOT EXISTS(SELECT 1 FROM revisions WHERE oid=objects.id)")
            return {"ok": True}

    def locate(self, doc):
        with self._connect() as con:
            path = _doc(con, doc)["path"]
            _metadata(path)
            return path

    def restore(self, rev, folder):
        """先在目标目录写临时文件并校验。就位时原子拒绝覆盖任何同名文件。"""
        import tempfile
        if (not folder or not os.path.isdir(folder) or organizer._within(DATA_DIR, folder)
                or _key(folder) != _key(os.path.realpath(folder)) or scanner.is_link(os.lstat(folder))):
            raise ValueError("请选一个可写的普通文件夹，不能选择链接或数据目录")
        with self._connect() as con:
            row = _revision(con, rev)
            stem, ext = os.path.splitext(organizer.safe_filename(row["name"]))
            label = f"{stem}_恢复_V{row['seq']:02d}"
            temp = tempfile.NamedTemporaryFile(dir=folder, prefix=".archiver-", suffix=".tmp", delete=False)
            try:
                check = hashlib.sha256()
                with temp:
                    if row["size"]:
                        with con.blobopen("objects", "content", row["oid"], readonly=True) as blob:
                            for block in iter(lambda: blob.read(BLOCK), b""):
                                check.update(block)
                                temp.write(block)
                    temp.flush()
                    os.fsync(temp.fileno())
                if check.hexdigest() != row["sha"] or os.path.getsize(temp.name) != row["size"]:
                    raise ValueError("版本内容校验失败，未生成副本")
                for n in range(1000):
                    path = os.path.join(folder, label + (f"_{n}" if n else "") + ext)
                    try:
                        organizer._move_file(temp.name, path)
                    except FileExistsError:
                        continue
                    return {"ok": True, "path": path}
                raise ValueError("目标目录中重名文件过多，请换一个目录")
            finally:
                if os.path.exists(temp.name):
                    os.unlink(temp.name)

    def set_auto(self, doc, enabled):
        with self._connect(write=True) as con:
            item = _doc(con, doc)
            if enabled is True:
                _metadata(item["path"])
                if self._auto_total(con, doc) >= AUTO_LIMIT:
                    raise ValueError("本组已保存 20 份自动版本，清理不需要的自动版本后可重新开启")
            con.execute("UPDATE documents SET auto_save=?,notice='' WHERE id=?",
                        (int(enabled is True), item["id"]))
            return {"ok": True}

    @staticmethod
    def _auto_total(con, doc):
        return con.execute("SELECT count(*) FROM revisions WHERE doc=? AND automatic=1", (doc,)).fetchone()[0]

    def tick(self):
        """仅检查逐项启用的路径，不遍历目录。一次失败后暂停该项，交由用户核对。"""
        if not os.path.isfile(self.path):
            return {"ok": True, "added": 0, "paused": 0}
        with self._connect() as con:
            ids = [r["id"] for r in con.execute("SELECT id FROM documents WHERE auto_save=1")]
        added = paused = 0
        for ident in ids:
            try:
                with self._connect(write=True) as con:
                    row = con.execute("SELECT * FROM documents WHERE id=? AND auto_save=1", (ident,)).fetchone()
                    if not row:
                        continue
                    info = _metadata(row["path"])
                    if info["identity"] == row["identity"] or time.time() - info["mtime"] < 5:
                        continue
                    saved = _snapshot(con, ident, info, "自动保存", automatic=True)
                    full = self._auto_total(con, ident) >= AUTO_LIMIT
                    con.execute("UPDATE documents SET identity=?,auto_save=?,notice=? WHERE id=?",
                                (info["identity"], int(not full), "已有 20 份自动版本，已暂停" if full else "", ident))
                added += saved
                paused += full
            except (OSError, ValueError, sqlite3.Error):
                with self._connect(write=True) as con:
                    con.execute("UPDATE documents SET auto_save=0,notice=? WHERE id=?",
                                ("无法读取或写入版本，已暂停。请检查文件位置和磁盘空间", ident))
                paused += 1
        return {"ok": True, "added": added, "paused": paused}

    def sync_moves(self, result):
        """跟随本软件内的改名、移动和撤回。历史快照保留当时的名称。"""
        if not os.path.isfile(self.path):
            return result
        try:
            with self._connect(write=True) as con:
                for item in result.get("results", []):
                    if item.get("status") == "moved":
                        src, dst = item["original_path"], item["new_path"]
                    elif item.get("status") == "rolled_back":
                        src, dst = item["new_path"], item["restored_path"]
                    else:
                        continue
                    row = con.execute("SELECT id FROM documents WHERE path_key=?", (_key(src),)).fetchone()
                    if not row:
                        continue
                    if con.execute("SELECT 1 FROM documents WHERE path_key=? AND id<>?",
                                   (_key(dst), row["id"])).fetchone():
                        con.execute("UPDATE documents SET auto_save=0,notice=? WHERE path_key IN (?,?)",
                                    ("工作路径冲突，已暂停自动保存，请重新关联", _key(src), _key(dst)))
                        continue
                    con.execute("UPDATE documents SET path=?,path_key=? WHERE id=?", (dst, _key(dst), row["id"]))
        except (OSError, ValueError, sqlite3.Error):
            logging.exception("同步版本记录位置失败")
            result["index_warning"] = "文件操作已完成，请检查版本管理和智能寻档中的路径"
        return result
