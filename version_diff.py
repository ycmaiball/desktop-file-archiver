"""从本地快照生成受限预览。文本按行或文档段落比较，不调用模型。"""
import base64
import difflib
from io import BytesIO
import os

from finder_index import READABLE
import scanner

TEXT_LIMIT = 80000
LINES_LIMIT = 2000
DISPLAY_LIMIT = 160
BINARY_LIMIT = 32 * 1024 * 1024


def _text(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _parts(buffer, ext):
    if ext == ".docx":
        from docx import Document
        doc = Document(buffer)
        for paragraph in doc.paragraphs:
            yield paragraph.text
        for table in doc.tables:
            for row in table.rows:
                yield "  |  ".join(c.text for c in row.cells)
    elif ext == ".pptx":
        from pptx import Presentation
        for slide in Presentation(buffer).slides:
            for shape in slide.shapes:
                if getattr(shape, "has_text_frame", False):
                    yield shape.text
    elif ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(buffer)
        for page in reader.pages[:40]:
            yield page.extract_text() or ""
    else:
        yield _text(buffer.read())


def _thumb(data):
    from PIL import Image, ImageOps
    with Image.open(BytesIO(data)) as src:
        if src.width * src.height > 24_000_000:
            return ""
        src.thumbnail((520, 360))
        small = ImageOps.exif_transpose(src).convert("RGBA")
        out = BytesIO()
        small.save(out, "PNG")
        return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def _preview(con, version):
    ext = os.path.splitext(version["name"])[1].lower()
    is_image = ext in scanner.IMAGE_EXTS
    document = ext in (".docx", ".pptx", ".pdf")
    if ext not in READABLE and not is_image:
        return {}
    if (is_image or document) and version["size"] > BINARY_LIMIT:
        return {}
    try:
        if not version["size"]:
            return {"lines": [], "partial": False} if not (is_image or document) else {}
        with con.blobopen("objects", "content", version["oid"], readonly=True) as blob:
            data = blob.read(BINARY_LIMIT if is_image or document else TEXT_LIMIT * 4)
        if is_image:
            return {"image": _thumb(data)}
        partial = len(data) != version["size"]
        lines, chars = [], 0
        for part in _parts(BytesIO(data), ext):
            if "\0" in part:
                return {}
            for line in part.splitlines() or [""]:
                if chars >= TEXT_LIMIT or len(lines) >= LINES_LIMIT:
                    return {"lines": lines, "partial": True}
                chunk = line[:TEXT_LIMIT - chars]
                lines.append(chunk)
                chars += len(chunk)
                partial |= len(chunk) != len(line)
        if document and not any(s.strip() for s in lines):
            return {}
        return {"lines": lines, "partial": partial}
    except Exception:
        # 加密、损坏、不支持的格式均不影响文件级比较与恢复。
        return {}


def compare(con, before, after):
    report = {"ok": True, "before": before["id"], "after": after["id"],
              "same": before["sha"] == after["sha"], "delta": after["size"] - before["size"],
              "mode": "binary"}
    if report["same"]:
        return report
    old, new = _preview(con, before), _preview(con, after)
    if old.get("image") and new.get("image"):
        return dict(report, mode="images", left=old["image"], right=new["image"])
    if "lines" not in old or "lines" not in new:
        return report
    a, b = old["lines"], new["lines"]
    counts = {"added": 0, "removed": 0, "changed": 0}
    rows = []
    # 避免在正文靠后才出现改动时，显示上限全部被相同的开头占用。
    for tag, i, end_i, j, end_j in difflib.SequenceMatcher(None, a, b).get_opcodes():
        if tag == "equal":
            continue
        for offset in range(max(end_i - i, end_j - j)):
            x, y = i + offset, j + offset
            kind = "added" if x >= end_i else "removed" if y >= end_j else "changed"
            counts[kind] += 1
            if len(rows) >= DISPLAY_LIMIT:
                continue
            left = a[x] if x < end_i else ""
            right = b[y] if y < end_j else ""
            # 在长行中优先显示第一个不同处。
            at = 0
            while at < min(len(left), len(right)) and left[at] == right[at]:
                at += 1
            start = max(0, at - 90)

            def clip(value):
                if not value:
                    return ""
                return ("…" if start else "") + value[start:start+480] + ("…" if len(value) > start+480 else "")

            rows.append({"kind": kind, "old": x + 1 if x < end_i else None,
                         "new": y + 1 if y < end_j else None, "left": clip(left), "right": clip(right)})
    return dict(report, mode="text", rows=rows, counts=counts, partial=old["partial"] or new["partial"],
                omitted=sum(counts.values()) - len(rows))
