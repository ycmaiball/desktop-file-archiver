# -*- coding: utf-8 -*-
"""冷启动示例工具：一键生成一个逼真的“杂乱文件夹”，方便首次体验与演示。

生成约 10 个文件，覆盖 PDF / Word / PPT / TXT / Markdown / 图片，
并特意放入两个内容重复的《实验报告》版本，用于演示“重复识别”。
每个文件独立 try/except，缺某个可选依赖也不影响其它文件生成。
"""
import os


# 同类后缀和无语义文件名使两种方法可以在完全相同的输入上对照。
COMPARISON_TEXTS = (
    "第 4 次课随记\n\n老师在黑板上画了一棵二叉树。用前序遍历时，先访问根结点，再访问左子树和右子树。中序遍历则先走左子树。\n课后练习要求画出三层的例子，并手写两种遍历顺序，检查自己有没有漏掉叶子结点。",
    "习题课订正\n\n我在算变上限积分的导数时漏乘了上限函数的导数。设 F(x) 为 t 的平方从 0 到 x² 的定积分，求导时先把 x² 代入被积函数，再乘 2x，结果为 2x⁵。\n复习时可以直接把积分算出来，再求一次导核对。",
    "周五活动分工\n\n摄影社周五傍晚到操场拍校园夜景。器材组清点三脚架，宣传组准备招新展板，领队结束后回收反光背心。\n如遇降雨，本次外拍改为室内作品交流。",
    "机房实验记录\n\n原来查找哈希表里的值时，遇到第一个不相等的键就直接退出。两个键可能映射到同一个桶，所以查找时还要沿着链表继续比较。\n本次实验补充了冲突、删除和查找失败三组用例。",
    "例题旁注\n\n讨论函数极限时，先看直接代入是否出现 0/0 型。对于 x 趋近于 0 时的 sin(x)/x，可用单位圆和夹逼定理推导极限为 1，注意角度采用弧度制。\n下节课要对比左右极限与连续性的条件。",
    "周四再确认一下。\n先用第二份，另一份留着。",
)


def generate_comparison_folder(parent: str) -> dict:
    """创建独立练习目录，仅写入六份虚构资料，已有目录保持原样。"""
    created = []
    try:
        start = os.path.join(os.path.abspath(parent), "归档练习 · 同后缀对照")
        folder = _unique_path(start)
        os.mkdir(folder)
        for index, text in enumerate(COMPARISON_TEXTS, 1):
            name = f"附件_{index:02d}.txt"
            with open(os.path.join(folder, name), "x", encoding="utf-8") as file:
                file.write(text)
            created.append(name)
        return {"ok": True, "folder": folder, "created": created,
                "instruction": "先读取摘要，仅整理课程资料，按课程分目录。社团通知跳过，信息不足的留待核对。"}
    except OSError as exc:
        return {"ok": False, "error": f"无法完成练习文件生成：{exc}", "created": created}


def _unique_path(path: str) -> str:
    """目标已存在时追加序号，避免覆盖用户目录中已有的同名文件。"""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    i = 1
    while os.path.exists(f"{stem}({i}){ext}"):
        i += 1
    return f"{stem}({i}){ext}"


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


def _load_font(size: int):
    """优先加载 Windows 中文字体，保证示例图片里的中文可正常显示。"""
    from PIL import ImageFont

    win_dir = os.environ.get("WINDIR", r"C:\Windows")
    for name in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc"):
        path = os.path.join(win_dir, "Fonts", name)
        try:
            if os.path.exists(path):
                return ImageFont.truetype(path, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default()
    except Exception:
        return None


def _write_ppt_screenshot(path: str) -> bool:
    """生成一张模拟「课堂 PPT 截图」的测试图片（用于演示视觉识别）。"""
    try:
        from PIL import Image, ImageDraw

        img = Image.new("RGB", (1000, 620), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        f_title = _load_font(34)
        f_sub = _load_font(22)
        f_body = _load_font(20)
        f_small = _load_font(16)

        # 顶部标题栏
        draw.rectangle([0, 0, 1000, 96], fill=(79, 70, 229))
        draw.text((48, 28), "数智编程技术基础", font=f_title, fill=(255, 255, 255))
        draw.text((760, 40), "第 3 章 · 文件与数据", font=f_small, fill=(224, 231, 255))
        # 正文要点
        draw.text((60, 138), "3.1  文件系统的组织方式", font=f_sub, fill=(30, 41, 59))
        bullets = [
            "• 目录树：以文件夹为节点的层级结构",
            "• 路径：绝对路径与相对路径的区别",
            "• 文件操作：创建、读取、移动、删除",
            "• 用 Python 的 os / pathlib 批量处理文件",
        ]
        y = 196
        for line in bullets:
            draw.text((84, y), line, font=f_body, fill=(51, 65, 85))
            y += 44
        # 代码块
        draw.rounded_rectangle([84, 392, 916, 520], radius=10, fill=(241, 245, 249), outline=(203, 213, 225))
        draw.text((104, 410), "import os", font=f_body, fill=(30, 64, 175))
        draw.text((104, 444), "for name in os.listdir('资料'):", font=f_body, fill=(30, 64, 175))
        draw.text((124, 478), "print(name)", font=f_body, fill=(30, 64, 175))
        # 页脚
        draw.line([48, 566, 952, 566], fill=(226, 232, 240), width=2)
        draw.text((48, 578), "数智编程技术基础 · 课件", font=f_small, fill=(100, 116, 139))
        draw.text((886, 578), "12 / 24", font=f_small, fill=(100, 116, 139))
        img.save(path, quality=88)
        return True
    except Exception:
        return False


def _write_invoice_image(path: str) -> bool:
    """生成一张模拟「报销发票」的测试图片（用于演示视觉识别）。"""
    try:
        from PIL import Image, ImageDraw

        img = Image.new("RGB", (900, 620), (252, 250, 244))
        draw = ImageDraw.Draw(img)
        f_title = _load_font(30)
        f_label = _load_font(18)
        f_body = _load_font(18)
        f_total = _load_font(24)
        f_small = _load_font(14)

        draw.rectangle([18, 18, 882, 602], outline=(196, 178, 140), width=2)
        draw.text((300, 40), "电子发票（普通发票）", font=f_title, fill=(120, 53, 15))
        draw.text((60, 96), "发票代码：044001900111", font=f_label, fill=(87, 83, 78))
        draw.text((470, 96), "发票号码：25880036", font=f_label, fill=(87, 83, 78))
        draw.text((60, 128), "开票日期：2024 年 03 月 15 日", font=f_label, fill=(87, 83, 78))
        draw.line([50, 164, 850, 164], fill=(214, 196, 160), width=1)

        draw.text((60, 180), "购买方：某某大学  ·  纳税人识别号：1234567890ABCDEF", font=f_body, fill=(68, 64, 60))
        draw.text((60, 214), "项目名称", font=f_label, fill=(120, 113, 108))
        draw.text((560, 214), "金额（元）", font=f_label, fill=(120, 113, 108))
        draw.line([50, 244, 850, 244], fill=(214, 196, 160), width=1)

        rows = [
            ("办公用品 · 打印纸 A4（2 包）", "120.00"),
            ("实验耗材 · 电子元件套装", "860.00"),
            ("图书资料 ·《数智编程技术基础》", "300.00"),
        ]
        y = 262
        for name, amount in rows:
            draw.text((60, y), name, font=f_body, fill=(41, 37, 36))
            draw.text((600, y), amount, font=f_body, fill=(41, 37, 36))
            y += 48
        draw.line([50, y + 6, 850, y + 6], fill=(214, 196, 160), width=1)
        draw.text((60, y + 24), "价税合计（大写）：壹仟贰佰捌拾元整", font=f_body, fill=(120, 53, 15))
        draw.text((600, y + 24), "¥ 1,280.00", font=f_total, fill=(185, 28, 28))

        # 右下角红色发票专用章（示意）
        draw.ellipse([660, 470, 848, 586], outline=(220, 38, 38), width=3)
        draw.text((702, 504), "发票专用章", font=f_small, fill=(220, 38, 38))
        draw.text((712, 526), "（示意）", font=f_small, fill=(220, 38, 38))
        draw.text((60, 540), "收款人：李会计      复核：王老师      开票人：张同学", font=f_small, fill=(120, 113, 108))
        img.save(path, quality=88)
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

    def build(name, writer):
        """按实际写入路径记录结果；同名文件自动避让，不静默覆盖。"""
        path = _unique_path(os.path.join(folder, name))
        record(os.path.basename(path), writer(path))

    # 1. 课程 PDF
    build("课程《数据结构》第3章_树与二叉树.pdf", lambda p: _write_pdf(
        p,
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
    build("实验报告.docx", lambda p: _write_docx(
        p, "实验报告", report_paras,
        table_rows=[("姓名", "同学"), ("学号", "20230001"), ("成绩", "")],
    ))
    build("实验报告_终版(1).docx", lambda p: _write_docx(
        p, "实验报告（终版）", report_paras,
        table_rows=[("姓名", "同学"), ("学号", "20230001"), ("成绩", "优秀")],
    ))

    # 4. 项目汇报 PPT
    build("项目结项汇报.pptx", lambda p: _write_pptx(
        p, "桌面文件智能归档管家",
        [
            ("项目背景", ["信息课程个人标志性成果", "解决桌面文件杂乱、难以归类的问题", "结合 AI 实现智能分类"]),
            ("核心功能", ["目录扫描与 AI 归档预览", "安全移动与一键回滚", "历史统计与规则设置"]),
            ("技术方案", ["Python + pywebview 桌面应用", "SQLite 本地数据库", "OpenAI 兼容接口"]),
        ],
    ))

    # 5. 会议纪要 TXT
    build("会议纪要_20240315.txt", lambda p: _write_text(
        p,
        "项目周会纪要\n时间：2024-03-15 14:00\n"
        "议题：确定文件归档工具的需求范围。\n"
        "结论：第一期先实现目录扫描、AI 分类、批量移动与撤销；"
        "第二期再补充规则引擎与统计看板。\n负责人：张同学、李同学。\n",
    ))

    # 6. 新建文本文档 (2)（命名混乱）
    build("新建文本文档 (2).txt", lambda p: _write_text(
        p,
        "随手记录：\n1. 周三前提交课程设计初稿\n2. 打印实验报告两份\n"
        "3. 联系老师确认答辩时间\n4. 整理桌面文件，别再用‘新建文件夹’了。\n",
    ))

    # 7. 采购清单 Markdown
    build("采购清单.md", lambda p: _write_text(
        p,
        "# 采购清单\n\n- U 盘 64G × 1\n- 打印纸 A4 × 2 包\n- 白板笔（黑/蓝）各 3 支\n- 文件夹 20 个\n\n预算合计约 200 元。\n",
    ))

    # 8. 需求说明书 Word
    build("需求说明书V2.docx", lambda p: _write_docx(
        p, "需求说明书 V2",
        [
            "一、项目目标：帮助用户在本地快速整理杂乱文件并支持安全回滚。",
            "二、功能需求：目录扫描、AI 智能分类、批量归档、撤销、历史检索、统计看板。",
            "三、非功能需求：完全离线可用、异常不崩溃、数据库持久化。",
        ],
    ))

    # 9、10. 两张「多模态演示」图片：课堂 PPT 截图 + 报销发票
    #       （开启视觉识别后，模型能读懂图片内容并给出精准归档建议）
    build("课堂PPT截图_数智编程_第3章.png", lambda p: _write_ppt_screenshot(p))
    build("报销发票_2024年3月.png", lambda p: _write_invoice_image(p))

    return {"ok": True, "folder": folder, "created": created, "errors": errors}


def generate_finder_folder(parent):
    """七件虚构的课程与社团资料，特意保留几个没有主题信息的文件名。"""
    from datetime import datetime, timedelta
    from PIL import Image, ImageDraw

    folder = _unique_path(os.path.join(os.path.abspath(parent), "寻档练习 · 校园资料"))
    os.mkdir(folder)
    course = os.path.join(folder, "数据结构")
    os.mkdir(course)
    report = os.path.join(course, "实验三 · 递归与迭代.docx")
    if not _write_docx(report, "数据结构实验报告 · 二叉树遍历", [
            "任务是分别用递归和栈实现二叉树的前序遍历，比较输出顺序。",
            "测试时发现，只有先把右子树压栈，才能优先访问左子树。"],
            [("输入", "根节点 A，左孩子 B，右孩子 C"), ("期望输出", "A B C")]):
        raise ValueError("无法生成示例报告")
    now = datetime.now()
    last_month = now.replace(day=1) - timedelta(days=1)
    os.utime(report, (last_month.timestamp(), last_month.timestamp()))
    slides = os.path.join(folder, "课堂分享 · 第四讲.pptx")
    if not _write_pptx(slides, "人工智能入门", [("搜索与决策树", ["用二叉树表示一个简单的判断过程。"])]):
        raise ValueError("无法生成示例课件")
    last_week = now - timedelta(days=7)
    os.utime(slides, (last_week.timestamp(), last_week.timestamp()))
    materials = [
        (course, "preorder.py", '"""二叉树的前序遍历，节点格式为 (值, 左子树, 右子树)。"""\n\n'
         'def preorder(tree):\n    if tree:\n        yield tree[0]\n'
         '        yield from preorder(tree[1])\n        yield from preorder(tree[2])\n'),
        (course, "附件_03.txt", "实验三提交要求　请提交二叉树遍历源码、运行截图与实验报告。注明时间复杂度。"),
        (course, "二叉树遍历笔记.md", "# 二叉树遍历笔记\n先序访问根、左、右。思考如何借助栈把递归改成循环。"),
        (folder, "复习提纲.txt", "高等数学　复习定积分、换元积分和分部积分法。"),
    ]
    for path, name, text in materials:
        if not _write_text(os.path.join(path, name), text):
            raise ValueError("无法生成示例文本")
    poster = Image.new("RGB", (600, 820), "#194498")
    draw = ImageDraw.Draw(poster)
    draw.ellipse([310, 330, 680, 700], fill="#eaac58")
    draw.arc([60, 380, 680, 980], 180, 340, fill="white", width=5)
    draw.text((45, 60), "校园摄影社", font=_load_font(50), fill="white")
    draw.text((45, 155), "黄昏外拍计划", font=_load_font(32), fill="white")
    draw.text((45, 750), "17:00  /  图书馆南门集合", font=_load_font(23), fill="white")
    poster.save(os.path.join(folder, "摄影社活动海报.png"))
    return folder


def generate_version_files(parent):
    """四份虚构作业，包括一个内容完全相同的副本。"""
    import time
    folder = _unique_path(os.path.join(os.path.abspath(parent), "版本练习 · 实验报告"))
    os.mkdir(folder)
    title = "# 二叉树遍历实验报告\n\n"
    first = title + "实验目标　掌握前序遍历。\n实验方法　使用递归。\n待补充测试结果。\n"
    second = title + "实验目标　对比递归和迭代。\n实验方法　递归与显式栈。\n测试结果　示例树输出 A B C。\n"
    third = (title + "实验目标　对比递归和迭代。\n实验方法　使用递归和显式栈，先将右子树压栈。\n"
             "测试结果　示例树输出 A B C。\n边界测试　空树返回空序列，单节点输出根节点。\n"
             "结论　两种方法均访问每个节点一次，时间复杂度为 O(n)。\n")
    files = []
    for i, (suffix, body) in enumerate([("初稿", first), ("v2", second), ("v2(1)", second), ("终版", third)]):
        path = os.path.join(folder, f"二叉树实验报告_{suffix}.md")
        with open(path, "x", encoding="utf-8") as file:
            file.write(body)
        stamp = time.time() - (4 - i) * 3600
        os.utime(path, (stamp, stamp))
        files.append(path)
    return files
