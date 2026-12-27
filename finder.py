"""本地查找、证据片段、关联文件与受限打开。"""
from collections import Counter
import os
import re

import finder_query as query
from finder_index import Index, OPENABLE, verify
import scanner

_SELECT = "SELECT i.*,s.root FROM items i JOIN sources s ON i.source=s.id"
_PAGE = 20


def _match(words, fts, all_terms):
    """三字及以上走三元组索引，短词保留子串匹配。用户内容不能控制 MATCH 语法。"""
    join = " AND " if all_terms else " OR "
    clauses, args, phrases = [], [], []
    for word in words:
        if fts and len(word) >= 3:
            phrases.append('"' + word.replace('"', '""') + '"')
        else:
            clauses.append("(instr(lower(i.name),?) OR instr(lower(i.folder),?) OR instr(lower(i.body),?))")
            args.extend([word] * 3)
    if phrases:
        clauses.append("i.id IN (SELECT rowid FROM fulltext WHERE fulltext MATCH ?)")
        args.append(join.join(phrases))
    return "(" + join.join(clauses) + ")", args


def _summary(row, words, expanded=()):
    """只向界面提供短片段和命中原因，不发送完整索引文本。"""
    reasons, hits, score, pos = [], [], 0, -1
    tag = "底色估计" if row["ext"] in scanner.IMAGE_EXTS else "正文"
    for key, label, weight in (("name", "名称", 9), ("body", tag, 5), ("folder", "目录", 2)):
        text = row[key].lower()
        if not text:
            continue
        for word in words:
            offset = text.find(word)
            if offset == -1:
                continue
            if key == "body" and pos < 0:
                pos = offset
            if word in hits:
                continue
            hits.append(word)
            score += weight + min(5, len(word)) + (0 if word in expanded else 6)
            reasons.append(("AI 扩展" if word in expanded else label) + " · " + word)
    body = row["body"]
    start = max(0, pos - 32)
    excerpt = ("…" if start else "") + body[start:start + 125] + ("…" if len(body) > start + 125 else "")
    if body and tag != "正文":
        excerpt = "图片边缘主色估计为" + body
    if words and hits and not any(w in expanded for w in hits):
        score += 30
    return {"id": row["id"], "source": row["source"], "path": row["path"], "ext": row["ext"],
            "name": row["name"], "modified": row["mtime"], "size": row["size_text"],
            "excerpt": excerpt, "reasons": reasons[:3], "hits": hits, "score": score,
            "openable": row["ext"] in OPENABLE}


def _related_terms(row):
    """从标题和短摘要提取重复短语，不依赖额外词典或在线向量服务。"""
    ranked = Counter()
    for text, weight in [(os.path.splitext(row["name"])[0], 3), (row["body"][:500], 1)]:
        text = re.sub(r"实验报告|最终版|副本|课程资料|附件|文件|第.章|终版|未命名|v\d+", " ", text.lower())
        for token in re.findall(r"[\u3400-\u9fff]{3,}|[a-z][a-z0-9]{3,}", text):
            if token in ("self", "return", "function", "import", "none", "true", "false", "from"):
                continue
            if token.isascii():
                ranked[token] += weight
            else:
                for i in range(len(token) - 2):
                    ranked[token[i:i + 3]] += weight
    return [t for t, _ in ranked.most_common(60)]


class Finder(Index):
    def search(self, text, filters=None, expanded=None, page=1):
        opts = filters or {}
        plan = query.parse(text, opts.get("kind") or "", opts.get("period") or "")
        words, extra = plan["terms"], query.clean_words(expanded)
        extra = [t for t in extra if t not in words]
        conditions, params = ["1"], []
        if opts.get("source"):
            conditions.append("i.source=?")
            params.append(int(opts["source"]))
        if plan["extensions"]:
            conditions.append("i.ext IN (" + ",".join("?" * len(plan["extensions"])) + ")")
            params.extend(plan["extensions"])
        if plan["bounds"]:
            conditions.append("i.mtime>=? AND i.mtime<?")
            params.extend(plan["bounds"])
        with self.connect() as con:
            options = []
            for terms, required in ((words, True), (extra, False)):
                if terms:
                    sql, args = _match(terms, self.fts, required)
                    options.append(sql)
                    params.extend(args)
            if options:
                conditions.append("(" + " OR ".join(options) + ")")
            where = " WHERE " + " AND ".join(conditions)
            total = con.execute("SELECT count(*) FROM items i" + where, params).fetchone()[0]
            pages = max(1, (total + _PAGE - 1) // _PAGE)
            page = min(pages, max(1, int(page)))
            offset = (page - 1) * _PAGE
            sql = _SELECT + where + " ORDER BY i.mtime DESC,i.id DESC"
            if opts.get("sort") == "newest" or not options:
                rows = con.execute(sql + " LIMIT ? OFFSET ?", [*params, _PAGE, offset]).fetchall()
            else:
                # 仅保留排序键，避免大范围命中时把所有正文放入内存。
                scores = [(_summary(row, words + extra, extra)["score"], row["id"])
                          for row in con.execute(sql, params)]
                scores.sort(key=lambda item: -item[0])
                rows = [con.execute(_SELECT + " WHERE i.id=?", (ident,)).fetchone()
                        for _, ident in scores[offset:offset + _PAGE]]
            results = []
            for row in rows:
                if not row:
                    continue
                item = _summary(row, words + extra, extra)
                try:
                    verify(row)
                except ValueError:
                    item.update(stale=True, excerpt="", openable=False, reasons=["文件已变化，请刷新索引"])
                results.append(item)
        return {"ok": True, "items": results, "total": total, "page": page, "pages": pages,
                "terms": words, "extra": extra, "kind": plan["kind"], "period": plan["period"]}

    @staticmethod
    def _get(con, ident):
        row = con.execute(_SELECT + " WHERE i.id=?", (int(ident),)).fetchone()
        if row is None:
            raise ValueError("记录已移除，请重新搜索")
        verify(row)
        return row

    def locate(self, ident, reveal):
        with self.connect() as con:
            row = self._get(con, ident)
            if not reveal and row["ext"] not in OPENABLE:
                raise ValueError("请在文件夹中查看此类文件")
            return row["path"]

    def version_candidates(self, ident):
        """仅从同一已授权目录提示同名稿件，不为此遍历磁盘。"""
        from version_store import family, MAX_GROUP
        with self.connect() as con:
            selected = self._get(con, ident)
            signature = family(selected["name"])
            paths = [selected["path"]]
            if signature[0]:
                rows = con.execute(_SELECT + """ WHERE i.source=? AND i.folder=? AND i.ext=? AND i.id<>?
                                   ORDER BY i.mtime DESC""",
                                   (selected["source"], selected["folder"], selected["ext"], selected["id"]))
                for row in rows:
                    if family(row["name"]) != signature:
                        continue
                    try:
                        verify(row)
                    except ValueError:
                        continue
                    paths.append(row["path"])
                    if len(paths) == MAX_GROUP:
                        break
            return paths, selected["path"]

    def related(self, ident):
        with self.connect() as con:
            origin = self._get(con, ident)
            tokens = _related_terms(origin)
            same = os.path.dirname(origin["path"]) != origin["root"]
            filters, args = [], []
            if tokens:
                part, args = _match(tokens, self.fts, False)
                filters.append(part)
            if same:
                filters.append("(i.source=? AND i.folder=?)")
                args.extend([origin["source"], origin["folder"]])
            if not filters:
                return {"ok": True, "items": []}
            sql = _SELECT + " WHERE i.id<>? AND (" + " OR ".join(filters) + ") ORDER BY i.mtime DESC"
            ranked = []
            for row in con.execute(sql, [origin["id"], *args]):
                title, body = row["name"].lower(), row["body"][:6000].lower()
                common = [t for t in tokens if t in title or t in body]
                same_folder = same and row["source"] == origin["source"] and row["folder"] == origin["folder"]
                if not common and not same_folder:
                    continue
                score = sum(4 if t in title else 1 for t in common) + 2 * same_folder
                ranked.append((score, row["id"], common[:2], same_folder))
            ranked.sort(key=lambda item: -item[0])
            items = []
            for _, other, words, nearby in ranked:
                try:
                    row = self._get(con, other)
                except ValueError:
                    continue
                item = _summary(row, words)
                item["reasons"] = (["共同提到「" + words[0] + "」"] if words else []) + (["同一子目录"] if nearby else [])
                items.append(item)
                if len(items) >= 5:
                    break
            return {"ok": True, "items": items}
