# -*- coding: utf-8 -*-
"""第 3 轮迭代自检：自然语言 Agent 指令 + 图片视觉多模态识别。

覆盖点：
  1. 图片压缩：长边 ≤ 768、输出为 JPEG Base64、可解码；
  2. 损坏图片抛异常（由上层单文件降级）；
  3. 缩略图 data URL 生成；
  4. 填写指令时 prompt 含指令与 plan_summary 要求；
  5. 指令模式下 action=ignore 被正确解析；
  6. 视觉识别单张失败时，仅该图片降级，文档分类不受影响；
  7. 视觉模型返回的文件名保留原扩展名；
  8. 数据库新增 vision_enabled / vision_model 默认值与持久化。
"""
import os
import io
import sys
import base64
import tempfile

# Windows 控制台默认 GBK，统一成 UTF-8 避免中文测试项显示乱码
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# 与 smoke_test 一样使用独立测试数据库，避免动到用户真实数据
TEST_DB = os.path.join(tempfile.gettempdir(), "archiver_agent_vision_test.db")
if os.path.exists(TEST_DB):
    os.remove(TEST_DB)
os.environ["ARCHIVER_DB"] = TEST_DB

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ai_client
import db
import scanner
from paths import ensure_dirs

ok_count = 0


def check(name, cond, extra=""):
    global ok_count
    if cond:
        ok_count += 1
        print(f"[PASS] {name}" + (f"  ({extra})" if extra else ""))
    else:
        print(f"[FAIL] {name}" + (f"  ({extra})" if extra else ""))
        raise AssertionError(name)


def make_image(path, size=(1600, 1200), color=(240, 244, 250)):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", size, color)
    d = ImageDraw.Draw(img)
    d.rectangle([40, 40, size[0] - 40, size[1] - 40], outline=(80, 100, 140), width=4)
    d.text((80, 80), "VISION SAMPLE", fill=(30, 40, 60))
    img.save(path)


def main():
    tmp = tempfile.mkdtemp(prefix="archiver_v3_")

    # ---------- 1. 图片压缩 ----------
    big = os.path.join(tmp, "big_photo.png")
    make_image(big, (1600, 1200))
    b64 = scanner.prepare_image_b64(big)
    raw = base64.b64decode(b64)
    from PIL import Image
    im = Image.open(io.BytesIO(raw))
    check("大图压缩后长边 ≤ 768", max(im.size) <= 768, f"{im.size}")
    check("压缩输出为 JPEG（FFD8 头）", raw[:2] == b"\xff\xd8")

    # ---------- 2. 损坏图片 ----------
    bad = os.path.join(tmp, "broken.jpg")
    with open(bad, "wb") as f:
        f.write(b"not-a-real-jpeg-header")
    raised = False
    try:
        scanner.prepare_image_b64(bad)
    except Exception:
        raised = True
    check("损坏图片读取抛异常（可降级）", raised)

    # ---------- 3. 缩略图 ----------
    thumb = scanner.make_thumbnail_data_url(big)
    check("缩略图为 data URL", thumb.startswith("data:image/jpeg;base64,") and len(thumb) > 200)
    check("损坏图片缩略图返回空字符串", scanner.make_thumbnail_data_url(bad) == "")

    # ---------- 4. 指令进入 Prompt ----------
    files = [
        {"file_id": "f1", "name": "课件_第3章.pdf", "ext": ".pdf",
         "size_text": "1.2 MB", "mtime": "2026-12-05 10:00", "summary": "第3章 文件系统"},
    ]
    msgs = ai_client.build_messages("D:\\demo", files, [], [], "只整理最近 7 天的文件")
    prompt = msgs[-1]["content"]
    check("Prompt 含用户指令原文", "只整理最近 7 天的文件" in prompt)
    check("Prompt 要求 plan_summary / action", "plan_summary" in prompt and "action" in prompt)
    msgs2 = ai_client.build_messages("D:\\demo", files, [], [], "")
    check("留空指令时不追加规划要求", "plan_summary" not in msgs2[-1]["content"])

    # ---------- 5/6. 指令解析 + 视觉失败隔离 ----------
    original_chat = ai_client.chat_completion

    def fake_chat(settings, messages, timeout=90, max_tokens=2000, model=None):
        content = messages[-1].get("content")
        if isinstance(content, list):  # 视觉请求（content 数组）
            raise ai_client.AIError("接口返回 HTTP 400：unsupported image input")
        return (
            '{"plan_summary":"仅保留最近7天课件，其余跳过",'
            '"items":[{"file_id":"f1","action":"move","target_folder":"课件资料",'
            '"new_filename":"课件_第3章_文件系统.pdf","is_duplicate":false,'
            '"duplicate_group":"","reason":"最近7天课件"},'
            '{"file_id":"f2","action":"ignore","target_folder":"","new_filename":"旧版.docx",'
            '"is_duplicate":false,"duplicate_group":"","reason":"超过7天，按指令跳过"}]}'
        )

    ai_client.chat_completion = fake_chat
    doc = {"file_id": "f1", "name": "课件_第3章.pdf", "ext": ".pdf", "path": os.path.join(tmp, "a.pdf"),
           "size_text": "1 MB", "mtime": "2026-12-05 10:00", "summary": "文件系统"}
    doc2 = {"file_id": "f2", "name": "旧版.docx", "ext": ".docx", "path": os.path.join(tmp, "b.docx"),
            "size_text": "20 KB", "mtime": "2026-11-01 10:00", "summary": "旧文档"}
    img_file = {"file_id": "f3", "name": "截图.png", "ext": ".png", "path": big,
                "size_text": "1.6 MB", "mtime": "2026-12-05 10:00", "summary": "", "vision": True}
    settings = {"api_base_url": "https://x/v1", "api_key": "sk-test", "model_name": "qwen-plus",
                "vision_enabled": "1", "vision_model": ""}
    res = ai_client.analyze(settings, "D:\\demo", [doc, doc2, img_file], [], [], "只整理最近 7 天的文件", True)
    check("指令分析整体 ok", res["ok"], res.get("error", ""))
    check("plan_summary 被解析", res.get("plan_summary") == "仅保留最近7天课件，其余跳过")
    by_id = {it["file_id"]: it for it in res["items"]}
    check("action=ignore 正确保留", by_id["f2"]["action"] == "ignore", by_id["f2"]["reason"])
    check("视觉失败图片降级为待人工确认", by_id["f3"]["target_folder"] == "待人工确认")
    check("视觉失败原因可读", "视觉识别失败" in by_id["f3"]["reason"])
    check("文档分类不受图片失败影响", by_id["f1"]["target_folder"] == "课件资料")
    check("vision_failed 记录失败图片", "f3" in res.get("vision_failed", []))

    # ---------- 7. 视觉成功时保留扩展名 ----------
    def fake_vision_ok(settings, messages, timeout=90, max_tokens=2000, model=None):
        content = messages[-1].get("content")
        if isinstance(content, list):
            return '{"action":"move","target_folder":"课堂截图","new_filename":"截图-数智编程笔记-20261202","reason":"课堂PPT截图"}'
        return '{"items":[]}'

    ai_client.chat_completion = fake_vision_ok
    item = ai_client.analyze_image(settings, img_file)
    check("视觉识别结果保留原扩展名", item["new_filename"].endswith(".png"), item["new_filename"])
    check("视觉识别标记 vision_ok", item["vision_ok"] is True and item["vision"] is True)
    check("视觉识别目录正确", item["target_folder"] == "课堂截图")

    ai_client.chat_completion = original_chat

    # ---------- 8. 数据库配置 ----------
    ensure_dirs()
    db.init_db()
    st = db.get_settings()
    check("默认包含 vision_enabled", st.get("vision_enabled") == "0")
    check("默认包含 vision_model", st.get("vision_model") == "")
    db.save_settings({"vision_enabled": "1", "vision_model": "qwen-vl-plus"})
    st2 = db.get_settings()
    check("视觉配置可持久化", st2.get("vision_enabled") == "1" and st2.get("vision_model") == "qwen-vl-plus")
    db.save_settings({"vision_enabled": "0", "vision_model": ""})  # 还原

    try:
        os.remove(TEST_DB)
    except OSError:
        pass

    print("\n" + "=" * 60)
    print(f"第 3 轮迭代自检全部通过 OK —— 共 {ok_count} 项检查")
    print("=" * 60)


if __name__ == "__main__":
    main()
