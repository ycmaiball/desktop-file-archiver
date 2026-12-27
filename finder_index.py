"""用户明确选择的目录与本机索引。独立文件、独立事务，不锁归档库。"""
from collections import Counter
import colorsys
from contextlib import contextmanager
import logging
import os
import secrets
import sqlite3
import sys
import threading

import db
from finder_query import CODE
import organizer
from paths import DATA_DIR, APP_HOME
import scanner

TEXT_LIMIT = 16000
READABLE = (scanner.TEXT_EXTS | set(CODE.split()) | {".pdf", ".docx", ".pptx"}) - {".ini", ".log"}
OPENABLE = set(".pdf .docx .pptx .xlsx .txt .csv .md .png .jpg .jpeg .bmp .webp .gif .mp4 .mov .mp3 .wav".split())

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT, root TEXT UNIQUE NOT NULL,
    recursive INTEGER NOT NULL, content INTEGER NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT, source INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    path TEXT NOT NULL UNIQUE, identity TEXT NOT NULL, ext TEXT NOT NULL, size_text TEXT NOT NULL,
    mtime TEXT NOT NULL, name TEXT NOT NULL, folder TEXT NOT NULL, body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS item_source_time ON items(source,mtime);
"""
_FTS = """
CREATE VIRTUAL TABLE fulltext USING fts5(name,folder,body,content=items,content_rowid=id,tokenize=trigram);
CREATE TRIGGER add_text AFTER INSERT ON items BEGIN
    INSERT INTO fulltext(rowid,name,folder,body) VALUES(new.id,new.name,new.folder,new.body);
END;
CREATE TRIGGER drop_text AFTER DELETE ON items BEGIN
    INSERT INTO fulltext(fulltext,rowid,name,folder,body) VALUES('delete',old.id,old.name,old.folder,old.body);
END;
CREATE TRIGGER edit_text AFTER UPDATE ON items BEGIN
    INSERT INTO fulltext(fulltext,rowid,name,folder,body) VALUES('delete',old.id,old.name,old.folder,old.body);
    INSERT INTO fulltext(rowid,name,folder,body) VALUES(new.id,new.name,new.folder,new.body);
END;
INSERT INTO fulltext(fulltext) VALUES('rebuild');
"""


def _colour(rgb):
    hue, saturation, value = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    if value < .16:
        return "黑"
    if saturation < .16:
        return "白" if value > .9 else "灰"
    for limit, name in [(15, "红"), (42, "橙"), (68, "黄"), (167, "绿"),
                        (255, "蓝"), (297, "紫"), (345, "粉"), (361, "红")]:
        if hue * 360 < limit:
            return name


def _background(path):
    """缩小后统计四边的主色。透明、混合背景不做猜测，原图不入库。"""
    from PIL import Image
    with Image.open(path) as image:
        if image.width * image.height > 24_000_000:
            return ""
        image.thumbnail((64, 64))
        small = image.convert("RGBA")
        w, h = small.size
        edges = [(x, y) for x in range(w) for y in (0, h - 1)]
        edges.extend((x, y) for y in range(h) for x in (0, w - 1))
        colours = Counter()
        for xy in edges:
            r, g, b, a = small.getpixel(xy)
            if a >= 180:
                colours[_colour((r, g, b))] += 1
        if colours:
            colour, count = colours.most_common(1)[0]
            if count >= len(edges) * .55:
                return colour + "色背景"
    return ""


def _read(file):
    ext, path = file["ext"], file["path"]
    if ext in scanner.IMAGE_EXTS:
        try:
            return _background(path)
        except Exception:
            return ""
    if ext not in READABLE:
        return ""
    if ext in CODE.split() and ext not in scanner.TEXT_EXTS:
        text = scanner._read_text_plain(path, TEXT_LIMIT)
    else:
        text = scanner.extract_text(path, TEXT_LIMIT)
    return " ".join(text.replace("\x00", " ").split())[:TEXT_LIMIT]


def _dir(path):
    return os.path.normcase(os.path.realpath(path))


def _folder(root, path):
    return os.path.normpath(os.path.join(os.path.basename(root),
                                         os.path.relpath(os.path.dirname(path), root)))


def _validate_root(folder):
    if not folder or not os.path.isabs(folder) or not os.path.isdir(folder):
        raise ValueError("目录暂不可用，请检查路径或连接设备")
    if scanner.is_link(os.lstat(folder)) or organizer._within(DATA_DIR, folder):
        raise ValueError("请选择真实的资料目录，不能选择链接或软件数据目录")
    return os.path.realpath(folder)


def verify(row):
    try:
        if _dir(row["root"]) != os.path.normcase(row["root"]) or scanner.is_link(os.lstat(row["root"])):
            raise ValueError
        organizer.check_unchanged(row["root"], row["path"], row["identity"])
    except (OSError, ValueError):
        raise ValueError("文件已变化或无法访问，请刷新所在目录的索引") from None


class Stopped(Exception):
    pass


class Index:
    def __init__(self):
        self.path = str(db.DB_PATH) + ".finder.sqlite3"
        self._lock = threading.Lock()
        self._init = threading.Lock()
        self._cancel = threading.Event()
        self._progress = {}
        self._choice = None
        self.fts = None

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA secure_delete=ON")
            with self._init:
                if self.fts is None:
                    con.execute("PRAGMA journal_mode=WAL")
                    con.executescript(_SCHEMA)
                    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='fulltext'").fetchone():
                        try:
                            con.executescript("BEGIN;" + _FTS + "COMMIT;")
                        except sqlite3.OperationalError as exc:
                            con.rollback()
                            if "tokenizer" not in str(exc) and "module" not in str(exc):
                                raise
                            self.fts = False
                    if self.fts is None:
                        if sqlite3.sqlite_version_info >= (3, 42):
                            con.execute("INSERT INTO fulltext(fulltext,rank) VALUES('secure-delete',1)")
                            con.commit()
                        self.fts = True
            with con:
                yield con
        finally:
            con.close()

    def status(self):
        with self.connect() as con:
            rows = con.execute("""SELECT s.*, count(i.id) AS count, sum(CASE WHEN i.body<>'' THEN 1 ELSE 0 END) AS enriched
                FROM sources s LEFT JOIN items i ON s.id=i.source GROUP BY s.id ORDER BY s.id""")
            return {"ok": True, "sources": [dict(r) for r in rows], "fts": self.fts,
                    "progress": self.progress()}

    def progress(self, stop=False):
        if stop and self._progress:
            self._cancel.set()
        return {"ok": True, "busy": bool(self._progress), **self._progress}

    def choose(self, folder):
        root = _validate_root(folder)
        token = secrets.token_urlsafe(24)
        self._choice = (token, root)
        return {"ok": True, "root": root, "token": token}

    @contextmanager
    def exclusive(self):
        if not self._lock.acquire(blocking=False):
            raise ValueError("正在更新索引或移动文件，请稍后再试")
        try:
            yield
        finally:
            self._lock.release()

    def remove(self, source):
        with self.exclusive(), self.connect() as con:
            removed = con.execute("DELETE FROM sources WHERE id=?", (int(source),)).rowcount
            if not removed:
                raise ValueError("索引已移除")
        return {"ok": True}

    def add(self, token, recursive, content):
        with self.exclusive():
            if not self._choice or not token or self._choice[0] != token:
                raise ValueError("请重新选择要建立索引的目录")
            _, root = self._choice
            self._choice = None
            return self._update(root, recursive is True, content is True)

    def refresh(self, source):
        with self.exclusive(), self.connect() as con:
            row = con.execute("SELECT * FROM sources WHERE id=?", (int(source),)).fetchone()
            if not row:
                raise ValueError("索引已移除")
            return self._update(row["root"], bool(row["recursive"]), bool(row["content"]), row["id"])

    def _update(self, root, recursive, content, source=None):
        if _validate_root(root) != root:
            raise ValueError("目录指向发生变化，请重新选择")
        self._cancel.clear()
        self._progress = {"root": root, "total": 0, "done": 0}
        try:
            with self.connect() as con:
                con.execute("BEGIN IMMEDIATE")
                if source is None:
                    for r in con.execute("SELECT * FROM sources"):
                        if (_dir(root) == _dir(r["root"])
                                or (r["recursive"] and organizer._within(r["root"], root))
                                or (recursive and organizer._within(root, r["root"]))):
                            raise ValueError("目录与已有索引重叠，请刷新已有目录或先移除旧索引")
                    source = con.execute("INSERT INTO sources(root,recursive,content,updated) VALUES(?,?,?,?)",
                                         (root, recursive, content, db.now_str())).lastrowid
                return self._scan(con, source, root, recursive, content)
        except Stopped:
            return {"ok": True, "cancelled": True}
        finally:
            self._progress = {}

    def _scan(self, con, source, root, recursive, content):
        cfg = db.get_settings()
        excluded = [DATA_DIR, db.DB_PATH, sys.executable, os.path.join(APP_HOME, "data"), self.path]
        versions = str(db.DB_PATH) + ".versions.sqlite3"
        excluded.append(versions)
        excluded += [str(p) + suffix for p in (db.DB_PATH, self.path, versions) for suffix in ("-wal", "-shm", "-journal")]
        scan = scanner.scan_folder(root, ignore_exts=cfg["ignore_exts"].split(","),
                                   recursive=recursive, skip_empty=cfg["skip_empty"] == "1",
                                   exclude=excluded, read_content=False, cancelled=self._cancel.is_set)
        if scan.get("cancelled"):
            raise Stopped
        if not scan["ok"]:
            raise ValueError(scan["error"])
        files = scan["files"]
        self._progress["total"] = len(files)
        stats = dict(added=0, changed=0, unchanged=0, removed=0,
                     skipped=sum(n for k, n in scan["skipped"].items() if k != "dirs"))
        old = {row["path"]: row for row in con.execute(
            "SELECT id,path,identity FROM items WHERE source=?", (source,))}
        for i, f in enumerate(files):
            if self._cancel.is_set():
                raise Stopped
            self._progress["done"] = i + 1
            path = f["path"]
            prev = old.get(path)
            if prev and prev["identity"] == f["identity"]:
                stats["unchanged"] += 1
                old.pop(path)
                continue
            body = ""
            if content:
                try:
                    organizer.check_unchanged(root, path, f["identity"])
                    body = _read(f)
                    organizer.check_unchanged(root, path, f["identity"])
                except (ValueError, OSError):
                    stats["skipped"] += 1
                    continue
            con.execute("""INSERT INTO items(source,path,identity,ext,size_text,mtime,name,folder,body)
                           VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET
                           identity=excluded.identity,ext=excluded.ext,size_text=excluded.size_text,
                           mtime=excluded.mtime,body=excluded.body""",
                        (source, path, f["identity"], f["ext"], f["size_text"], f["mtime"],
                         f["name"], _folder(root, path), body))
            stats["changed" if prev else "added"] += 1
            old.pop(path, None)
        con.executemany("DELETE FROM items WHERE id=?", [(r["id"],) for r in old.values()])
        stats["removed"] = len(old)
        if self._cancel.is_set():
            raise Stopped
        if _validate_root(root) != root:
            raise ValueError("目录已变化，未保存本次更新")
        con.execute("UPDATE sources SET updated=? WHERE id=?", (db.now_str(), source))
        return {"ok": True, "source": source, **stats}

    def sync_moves(self, result):
        """只沿用已授权且身份未变的条目。移出授权范围的记录直接撤销收录。"""
        if not os.path.isfile(self.path):
            return result
        moves = []
        for item in result.get("results", []):
            if item["status"] == "moved":
                moves.append((item["original_path"], item["new_path"]))
            elif item["status"] == "rolled_back":
                moves.append((item["new_path"], item["restored_path"]))
        if not moves:
            return result
        try:
            with self.connect() as con:
                for src, dst in moves:
                    row = con.execute("""SELECT i.*,s.root,s.recursive FROM items i
                                         JOIN sources s ON i.source=s.id WHERE i.path=?""", (src,)).fetchone()
                    if not row:
                        continue
                    root = row["root"]
                    try:
                        if not row["recursive"] and _dir(os.path.dirname(dst)) != _dir(root):
                            raise ValueError
                        organizer.check_unchanged(root, dst, row["identity"])
                    except (ValueError, OSError):
                        con.execute("DELETE FROM items WHERE id=?", (row["id"],))
                        continue
                    con.execute("DELETE FROM items WHERE path=? AND id<>?", (dst, row["id"]))
                    con.execute("UPDATE items SET path=?,name=?,folder=? WHERE id=?",
                                (dst, os.path.basename(dst), _folder(root, dst), row["id"]))
        except (OSError, sqlite3.Error, ValueError):
            logging.exception("同步寻档目录失败，归档记录已独立保存")
            result["index_warning"] = "请刷新智能寻档索引"
        return result
