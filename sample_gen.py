# -*- coding: utf-8 -*-
"""冷启动示例工具：一键生成一个逼真的“杂乱文件夹”，方便首次体验与演示。

生成约 10 个文件，覆盖 PDF / Word / PPT / TXT / Markdown / 图片，
并特意放入两个内容重复的《实验报告》版本，用于演示“重复识别”。
每个文件独立 try/except，缺某个可选依赖也不影响其它文件生成。
"""
import os


def _write_pdf(path: str, title: str, paragraphs: list) -> bool:
    """优先用 reportlab 生成可解析的中文 PDF，失败则退化为内置最小 PDF。"""
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.pdfgen import canvas
        from reportlab.lib.pagesizes import A4

        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        c = canvas.Canvas(path, pagesize=A4)
        width, height = A4
        y = height - 70
        c.setFont("STSong-Light", 18)
        c.drawString(60, y, title)
        y -= 40
        c.setFont("STSong-Light", 12)
        for para in paragraphs:
            for line in _wrap(para, 34):
                if y < 70:
                    c.showPage()
                    c.setFont("STSong-Light", 12)
                    y = height - 60
                c.drawString(60, y, line)
                y -= 22
            y -= 6
        c.save()
        return True
    except Exception:
        return _minimal_pdf(path, title, paragraphs)


def _wrap(text: str, width: int) -> list:
    return [text[i:i + width] for i in range(0, len(text), width)] or [""]


def _minimal_pdf(path: str, title: str, paragraphs: list) -> bool:
    """无第三方依赖的最小 PDF 生成（拉丁字符，用于兜底）。"""
    def esc(s):
        return s.encode("latin-1", "replace").decode("latin-1").replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")

    lines = [title] + paragraphs
    content_lines = ["BT", "/F1 16 Tf", "60 780 Td"]
    first = True
    for para in lines:
        for chunk in _wrap(para, 80):
            if not first:
                content_lines.append("0 -22 Td")
            content_lines.append(f"({esc(chunk)}) Tj")
            first = False
    content_lines.append("ET")
    stream = "\n".join(content_lines)

    objects = []
    objects.append("<< /Type /Catalog /Pages 2 0 R >>")
    objects.append("<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objects.append("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                   "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>")
    objects.append(f"<< /Length {len(stream.encode('latin-1'))} >>\nstream\n{stream}\nendstream")
    objects.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = "%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out.encode("latin-1")))
        out += f"{i} 0 obj\n{obj}\nendobj\n"
    xref_pos = len(out.encode("latin-1"))
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n"
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
    try:
        with open(path, "w", encoding="latin-1") as f:
            f.write(out)
        return True
    except Exception:
        return False


def _write_docx(path: str, title: str, paragraphs: list, table_rows=None) -> bool:
    try:
        import docx
        doc = docx.Document()
        doc.add_heading(title, level=1)
        for p in paragraphs:
            doc.add_paragraph(p)
        if table_rows:
            table = doc.add_table(rows=0, cols=2)
            table.style = "Table Grid"
            for k, v in table_rows:
                cells = table.add_row().cells
                cells[0].text = k
                cells[1].text = v
        doc.save(path)
        return True
    except Exception:
        return False


def _write_pptx(path: str, title: str, slides: list) -> bool:
    try:
        from pptx import Presentation
        from pptx.util import Pt
        prs = Presentation()
        # 封面
        title_slide = prs.slides.add_slide(prs.slide_layouts[0])
        title_slide.shapes.title.text = title
        title_slide.placeholders[1].text = "课程项目汇报 · 演示文稿"
        # 内容页
        for heading, bullets in slides:
            slide = prs.slides.add_slide(prs.slide_layouts[1])
            slide.shapes.title.text = heading
            tf = slide.placeholders[1].text_frame
            tf.text = bullets[0] if bullets else ""
            for b in bullets[1:]:
                p = tf.add_paragraph()
                p.text = b
                p.font.size = Pt(18)
        prs.save(path)
        return True
    except Exception:
        return False


def _write_text(path: str, content: str) -> bool:
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return True
    except Exception:
        return False


def _write_image(path: str, text: str, color=(240, 244, 250)) -> bool:
    try:
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (720, 440), color)
        draw = ImageDraw.Draw(img)
        draw.rectangle([30, 30, 690, 410], outline=(120, 140, 170), width=2)
        draw.text((60, 80), text, fill=(40, 60, 90))
        draw.text((60, 140), "Amount / No. / Date (sample scan)", fill=(90, 100, 120))
        img.save(path)
        return True
    except Exception:
        # 最小合法 PNG 兜底
        try:
            import base64
            png = base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
            )
            with open(path, "wb") as f:
                f.write(png)
            return True
        except Exception:
            return False


def generate_sample_folder(folder: str) -> dict:
    """在指定目录生成约 10 个杂乱示例文件，返回生成结果。"""
    folder = os.path.abspath(folder)
    try:
        os.makedirs(folder, exist_ok=True)
    except Exception as e:
        return {"ok": False, "error": f"无法创建示例目录：{e}", "created": []}

    created, errors = [], []

    def record(name, ok, err=""):
        if ok:
            created.append(name)
        else:
            errors.append(f"{name}: {err or '生成失败'}")

    # 1. 课程 PDF
    record("课程《数据结构》第3章_树与二叉树.pdf", _write_pdf(
        os.path.join(folder, "课程《数据结构》第3章_树与二叉树.pdf"),
        "数据结构 第三章：树与二叉树",
        [
            "本章介绍树的基本概念、二叉树的定义与性质，以及二叉搜索树的插入、查找、删除操作。",
            "二叉树每个结点最多有两个子结点，分为左子树与右子树。遍历方式包括先序、中序、后序与层序遍历。",
            "二叉搜索树满足：左子树所有结点小于根结点，右子树所有结点大于根结点，中序遍历可得到有序序列。",
            "平衡二叉树（AVL）通过旋转操作维持左右子树高度差不超过 1，从而保证查找效率为 O(log n)。",
        ],
    ))

    # 2、3. 两个内容重复的实验报告（用于演示重复识别）
    report_paras = [
        "实验名称：基于 Python 的文件整理工具设计与实现。",
        "实验目的：掌握文件系统操作、文本解析与简单数据库应用。",
        "实验内容：遍历目录、读取文档摘要、按类别移动文件并记录日志。",
        "实验结论：程序运行稳定，能够正确分类并支持撤销回滚。",
    ]
    record("实验报告.docx", _write_docx(
        os.path.join(folder, "实验报告.docx"), "实验报告", report_paras,
        table_rows=[("姓名", "同学"), ("学号", "20230001"), ("成绩", "")],
    ))
    record("实验报告_终版(1).docx", _write_docx(
        os.path.join(folder, "实验报告_终版(1).docx"), "实验报告（终版）", report_paras,
        table_rows=[("姓名", "同学"), ("学号", "20230001"), ("成绩", "优秀")],
    ))

    # 4. 项目汇报 PPT
    record("项目结项汇报.pptx", _write_pptx(
        os.path.join(folder, "项目结项汇报.pptx"), "桌面文件智能归档管家",
        [
            ("项目背景", ["信息课程个人标志性成果", "解决桌面文件杂乱、难以归类的问题", "结合 AI 实现智能分类"]),
            ("核心功能", ["目录扫描与 AI 归档预览", "安全移动与一键回滚", "历史统计与规则设置"]),
            ("技术方案", ["Python + pywebview 桌面应用", "SQLite 本地数据库", "OpenAI 兼容接口"]),
        ],
    ))

    # 5. 会议纪要 TXT
    record("会议纪要_20240315.txt", _write_text(
        os.path.join(folder, "会议纪要_20240315.txt"),
        "项目周会纪要\n时间：2024-03-15 14:00\n"
        "议题：确定文件归档工具的需求范围。\n"
        "结论：第一期先实现目录扫描、AI 分类、批量移动与撤销；"
        "第二期再补充规则引擎与统计看板。\n负责人：张同学、李同学。\n",
    ))

    # 6. 新建文本文档 (2)（命名混乱）
    record("新建文本文档 (2).txt", _write_text(
        os.path.join(folder, "新建文本文档 (2).txt"),
        "随手记录：\n1. 周三前提交课程设计初稿\n2. 打印实验报告两份\n"
        "3. 联系老师确认答辩时间\n4. 整理桌面文件，别再用‘新建文件夹’了。\n",
    ))

    # 7. 采购清单 Markdown
    record("采购清单.md", _write_text(
        os.path.join(folder, "采购清单.md"),
        "# 采购清单\n\n- U 盘 64G × 1\n- 打印纸 A4 × 2 包\n- 白板笔（黑/蓝）各 3 支\n- 文件夹 20 个\n\n预算合计约 200 元。\n",
    ))

    # 8. 需求说明书 Word
    record("需求说明书V2.docx", _write_docx(
        os.path.join(folder, "需求说明书V2.docx"), "需求说明书 V2",
        [
            "一、项目目标：帮助用户在本地快速整理杂乱文件并支持安全回滚。",
            "二、功能需求：目录扫描、AI 智能分类、批量归档、撤销、历史检索、统计看板。",
            "三、非功能需求：完全离线可用、异常不崩溃、数据库持久化。",
        ],
    ))

    # 9、10. 两张图片（无正文，用于演示“待人工确认”）
    record("发票_2024年3月.png", _write_image(
        os.path.join(folder, "发票_2024年3月.png"), "INVOICE 2024-03  (scan image)",
        color=(250, 246, 238),
    ))
    record("现场照片_扫描件.jpg", _write_image(
        os.path.join(folder, "现场照片_扫描件.jpg"), "SITE PHOTO  (scan image)",
        color=(238, 244, 240),
    ))

    return {"ok": True, "folder": folder, "created": created, "errors": errors}
