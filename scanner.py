# -*- coding: utf-8 -*-
"""目录扫描与文档内容解析模块。

职责（代码侧控制权）：
  - 遍历目录、过滤隐藏文件 / 忽略后缀 / 超大文件；
  - 从 PDF / Word / PPT / 纯文本中提取前 500 字作为摘要；
  - 解析失败（文件损坏、加密、无权限）一律降级为空摘要，绝不抛异常中断整批扫描。
"""
import os
import io
import base64
import hashlib
import stat
import datetime

# 可直接读取的纯文本后缀
TEXT_EXTS = {".txt", ".md", ".markdown", ".csv", ".json", ".log", ".ini", ".py", ".js", ".html", ".htm"}
PDF_EXTS = {".pdf"}
DOCX_EXTS = {".docx", ".doc"}
PPTX_EXTS = {".pptx", ".ppt"}
# 可交给视觉模型识别的图片后缀（第 3 轮迭代）
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

MAX_FILE_SIZE_MB = 200  # 超过 200MB 的文件不再解析/归档
VISION_MAX_SIDE = 768   # 视觉识别前等比缩放的最大边长
VISION_QUALITY = 75     # 转 JPEG 的质量


def file_id_for(path: str) -> str:
    """基于完整路径生成稳定且唯一的文件标识。"""
    return "f" + hashlib.md5(os.path.abspath(path).encode("utf-8")).hexdigest()[:10]


def identity(path: str) -> str:
    """按文件系统标识和最后写入信息核对原件，字符串避免 JS 大整数丢精度。"""
    st = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(st.st_mode) or is_link(st):
        raise OSError("文件已变成快捷方式、链接或目录")
    return f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}"


def is_link(st) -> bool:
    return (stat.S_ISLNK(st.st_mode)
            or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def _read_text_plain(path: str, max_chars: int) -> str:
    for enc in ("utf-8", "gbk", "utf-16", "latin-1"):
        try:
            with open(path, "r", encoding=enc, errors="strict") as f:
                return f.read(max_chars)
        except (UnicodeDecodeError, UnicodeError):
            continue
        except Exception:
            break
    # 最后一次宽松读取
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read(max_chars)
    except Exception:
        return ""


def _read_pdf(path: str, max_chars: int) -> str:
    from pypdf import PdfReader

    reader = PdfReader(path)
    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")
        except Exception:
            return ""
    chunks = []
    for page in reader.pages[:2 if max_chars <= 500 else 40]:
        try:
            chunks.append(page.extract_text() or "")
        except Exception:
            continue
        if sum(len(c) for c in chunks) >= max_chars:
            break
    return "\n".join(chunks)


def _read_docx(path: str, max_chars: int) -> str:
    import docx

    doc = docx.Document(path)
    chunks = []
    length = 0
    for para in doc.paragraphs:
        line = para.text.strip()
        if line:
            chunks.append(line)
            length += len(line)
        if length >= max_chars:
            break
    if max_chars > 500 and length < max_chars:
        for table in doc.tables:
            for row in table.rows:
                line = " ".join(cell.text.strip() for cell in row.cells)
                chunks.append(line)
                length += len(line)
                if length >= max_chars:
                    return "\n".join(chunks)
    return "\n".join(chunks)


def _read_pptx(path: str, max_chars: int) -> str:
    from pptx import Presentation

    prs = Presentation(path)
    chunks = []
    for slide in prs.slides:
        for shape in slide.shapes:
            text = getattr(shape, "text", None)
            if text and text.strip():
                chunks.append(text.strip())
            if sum(len(c) for c in chunks) >= max_chars:
                break
        if sum(len(c) for c in chunks) >= max_chars:
            break
    return "\n".join(chunks)


def extract_text(path: str, max_chars: int = 500) -> str:
    """统一入口：根据后缀解析文本摘要。任何异常都降级为空字符串。"""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in PDF_EXTS:
            text = _read_pdf(path, max_chars)
        elif ext in DOCX_EXTS:
            text = _read_docx(path, max_chars)
        elif ext in PPTX_EXTS:
            text = _read_pptx(path, max_chars)
        elif ext in TEXT_EXTS:
            text = _read_text_plain(path, max_chars)
        else:
            return ""
    except Exception:
        # 文件损坏 / 加密 / 无权限 -> 空摘要，仅依据文件名分析
        return ""

    text = " ".join((text or "").split())
    return text[:max_chars]


def _is_hidden(path: str, name: str) -> bool:
    if name.startswith("."):
        return True
    if os.name == "nt":
        try:
            import ctypes

            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
            if attrs != -1 and (attrs & 0x2):  # FILE_ATTRIBUTE_HIDDEN
                return True
        except Exception:
            pass
    return False


def _human_size(num: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024.0:
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} TB"


def is_image_ext(ext: str) -> bool:
    """判断后缀是否属于可视觉识别的图片类型。"""
    return (ext or "").lower() in IMAGE_EXTS


def _open_image(path: str):
    """打开图片并统一转为 RGB（保留 EXIF 方向、透明底补白）。失败抛出异常由调用方降级。"""
    from PIL import Image, ImageOps

    img = Image.open(path)
    img.load()
    try:
        img = ImageOps.exif_transpose(img)  # 手机照片方向修正
    except Exception:
        pass
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        background = Image.new("RGB", img.size, (255, 255, 255))
        background.paste(img, mask=img.split()[-1])
        img = background
    elif img.mode != "RGB":
        img = img.convert("RGB")
    return img


def prepare_image_b64(path: str, max_side: int = VISION_MAX_SIDE,
                      quality: int = VISION_QUALITY) -> str:
    """把图片等比缩放到长边不超过 max_side，转 RGB JPEG 并做 Base64 编码。

    这样可避免原图过大导致多模态接口超时或超限。图片损坏时抛出异常，
    由上层单文件捕获并降级为「待人工确认」，绝不中断整批任务。
    """
    from PIL import Image

    img = _open_image(path)
    w, h = img.size
    long_side = max(w, h) or 1
    if long_side > max_side:
        scale = max_side / float(long_side)
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def make_thumbnail_data_url(path: str, max_side: int = 108) -> str:
    """生成前端预览用的极小缩略图（data URL）。失败返回空字符串。"""
    try:
        b64 = prepare_image_b64(path, max_side=max_side, quality=62)
        return "data:image/jpeg;base64," + b64
    except Exception:
        return ""


def scan_folder(folder: str, ignore_exts=None, recursive: bool = False,
                skip_empty: bool = False, vision_enabled: bool = False, exclude=(), read_content=True,
                cancelled=None) -> dict:
    """扫描目录，返回文件元数据与摘要列表。

    返回：
      {
        "ok": True,
        "folder": 目录绝对路径,
        "files": [ {file_id, name, path, ext, size, size_text, mtime, summary} ],
        "skipped": {"hidden": n, "ignored": n, "too_large": n, "dirs": n, "empty": n, "unreadable": n}
      }
    skip_empty=True 时，0 字节的空文件会被计入 skipped["empty"] 并跳过。
    """
    ignore_exts = ignore_exts or []
    ignore_set = set()
    for e in ignore_exts:
        token = (e or "").strip().lower()
        if token:
            if not token.startswith("."):
                token = "." + token  # 兼容用户填写 tmp 而不是 .tmp
            ignore_set.add(token)
    folder = os.path.abspath(folder)

    if not os.path.isdir(folder):
        return {"ok": False, "error": "目录不存在或不是文件夹", "folder": folder, "files": [], "skipped": {}}

    excluded = {os.path.normcase(os.path.realpath(p)) for p in exclude if p}
    files = []
    skipped = {"hidden": 0, "ignored": 0, "too_large": 0, "dirs": 0, "empty": 0, "unreadable": 0}
    root_error = []

    def handle_dir(current, is_root=False):
        try:
            entries = list(os.scandir(current))
        except (PermissionError, OSError) as e:
            skipped["unreadable"] += 1
            if is_root:
                root_error.append(str(e))
            return
        for entry in entries:
            if cancelled and cancelled():
                return
            try:
                if (is_link(entry.stat(follow_symlinks=False))
                        or (excluded and os.path.normcase(os.path.realpath(entry.path)) in excluded)):
                    skipped["ignored"] += 1
                    continue
                if _is_hidden(entry.path, entry.name):
                    skipped["hidden"] += 1
                    continue
                if entry.is_dir(follow_symlinks=False):
                    skipped["dirs"] += 1
                    if recursive:
                        handle_dir(entry.path)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                name = entry.name
                ext = os.path.splitext(name)[1].lower()
                if ext in ignore_set:
                    skipped["ignored"] += 1
                    continue
                st = entry.stat()
                if skip_empty and st.st_size == 0:
                    skipped["empty"] += 1
                    continue
                if st.st_size > MAX_FILE_SIZE_MB * 1024 * 1024:
                    skipped["too_large"] += 1
                    continue
                record = {
                    "file_id": file_id_for(entry.path),
                    "name": name,
                    "path": entry.path,
                    "ext": ext,
                    "size": st.st_size,
                    "size_text": _human_size(st.st_size),
                    "mtime": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    "summary": extract_text(entry.path, 500) if read_content else "",
                    "identity": identity(entry.path),
                    "mtime_ts": st.st_mtime,
                    "vision": False,
                    "thumb": "",
                }
                # 开启视觉识别时，为图片文件生成极小缩略图并打上视觉候选标记
                # （完整 Base64 在分析阶段按需生成，避免一次性把大图塞进前端）
                if vision_enabled and is_image_ext(ext):
                    record["vision"] = True
                    if read_content:
                        record["thumb"] = make_thumbnail_data_url(entry.path)
                files.append(record)
            except (OSError, OverflowError, ValueError):
                skipped["unreadable"] += 1
                continue

    handle_dir(folder, True)
    if cancelled and cancelled():
        return {"ok": False, "cancelled": True, "error": "已停止扫描"}
    if root_error:
        return {"ok": False, "error": f"无法读取目录：{root_error[0]}",
                "folder": folder, "files": [], "skipped": skipped}
    files.sort(key=lambda x: x["name"].lower())
    return {"ok": True, "folder": folder, "files": files, "skipped": skipped}


def list_subfolders(folder: str) -> list:
    """列出目录下已存在的子文件夹名称（提供给 AI 作为分类参考）。"""
    result = []
    try:
        for entry in os.scandir(folder):
            if entry.is_dir(follow_symlinks=False) and not entry.name.startswith("."):
                result.append(entry.name)
    except (PermissionError, OSError):
        pass
    return sorted(result)
