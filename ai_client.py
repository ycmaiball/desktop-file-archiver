# -*- coding: utf-8 -*-
"""AI 客户端：对接任意 OpenAI 兼容接口（云端大模型 / 本地 Ollama）。

第 3 轮迭代新增两类能力：
  1) Agent 规划：用户可输入自然语言整理指令，模型返回 plan_summary + 每条 action；
     未输入指令时行为与旧版完全一致（全量智能归档）。
  2) 视觉多模态：开启后把图片压缩为 Base64 JPEG，调用视觉模型识别真实内容，
     单张图片失败只降级该图片，绝不中断同批次其它文件。

AI 只负责“语义”部分：分类、重命名、识别重复版本、给出理由。
任何网络 / 接口异常都封装成 AIError 抛出，由上层捕获并触发“本地规则降级”。
"""
import json
import logging
import os
import re
import time
import requests

SYSTEM_PROMPT = """你是一个严谨的桌面文件归档助手。请根据每个文件的名称、扩展名、大小、修改时间与正文摘要，为其推荐归档目录和规范的新文件名。

规则要求：
1. 优先匹配用户提供的【自定义规则】和【目录中已存在的子文件夹】，保持命名与已有风格一致。
2. 目标目录 target_folder 只能是一个简洁的文件夹名称（不要包含路径分隔符 / \\\\），不要编造深层路径。
3. new_filename 必须是规范化的文件名，保留原扩展名，去掉“新建文本文档(2)”“副本”“(1)”等杂乱后缀，体现文档主题。
4. 若多个文件内容或名称高度相似（同一份文档的多版本），将它们标记 is_duplicate=true，并给出相同的 duplicate_group（可用规范化的主题名）。
5. 若无法判断（例如纯图片、加密 / 损坏文件没有摘要），target_folder 必须设为 "待人工确认"，不得编造内容。
6. reason 为不超过 25 个字的中文分类理由。
7. 同一批待归档文件请尽量归纳合并到 3~5 个语义清晰的一级目录中，避免为单个文件创建孤立的冷门目录，提高目录整洁度。

你必须严格输出纯 JSON（不要包含 Markdown 代码块、不要任何解释文字），格式如下：
{"items": [{"file_id": "文件ID", "target_folder": "目标目录", "new_filename": "新的文件名.扩展名", "is_duplicate": false, "duplicate_group": "", "reason": "分类理由"}]}
只输出 JSON，不要输出其它内容。"""

# 视觉模型的独立提示词：只处理单张图片
VISION_SYSTEM_PROMPT = """你是一个视觉归档助手。请识别用户图片的真实内容（可能是课堂板书、PPT 截图、报销发票、证件照、聊天截图、扫描件等），并给出归档建议。

要求：
1. target_folder 是一个简洁的中文一级目录名称，不要包含路径分隔符。
2. new_filename 是规范化的中文文件名，必须保留原扩展名；尽量体现图片主题与日期，例如「截图-数智编程笔记-20261202.png」。
3. reason 为不超过 25 个字的中文说明，指出你从图片中看到了什么。
4. 若图片模糊、纯色或无法辨认，target_folder 设为 "待人工确认"，并在 reason 说明。
5. 若用户给出了整理指令且这张图片不符合指令范围，action 填 "ignore" 并在 reason 说明被跳过的原因。

严格输出纯 JSON，不要 Markdown 代码块：
{"action": "move 或 ignore", "target_folder": "目标目录", "new_filename": "文件名.扩展名", "reason": "说明"}
只输出 JSON。"""

# 单次最多请求视觉模型识别的图片数量，避免一次分析耗时过长
MAX_VISION_FILES = 6

# 文本分析的最大输出额度。思考型模型（如 deepseek-flash）会先用掉一部分
# 额度生成 reasoning_content，再输出最终 JSON；2000 在几十个文件时会被
# 思考过程耗尽，导致 content 为空，所以这里给足额度。
TEXT_MAX_TOKENS = 8000


class AIError(Exception):
    """AI 调用相关的可读异常。"""


class AIOutputError(AIError):
    """模型有响应，但没有返回可用的最终内容（例如思考耗尽输出额度）。"""


def is_image_file(file: dict) -> bool:
    """按扩展名判断是否为可视觉识别的图片。"""
    return (file.get("ext") or "").lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def _is_local_url(url: str) -> bool:
    """本地模型地址允许不填 API Key。"""
    return any(host in (url or "") for host in ("localhost", "127.0.0.1", "0.0.0.0", "[::1]"))


def build_messages(folder_path: str, files: list, rules: list, subfolders: list,
                   user_instruction: str = "") -> list:
    """构造发送给模型的消息列表（支持可选的自然语言整理指令）。"""
    rule_lines = []
    for r in rules or []:
        if not r.get("enabled"):
            continue
        if r.get("match_type") == "ext":
            rule_lines.append(f"- 扩展名为 {r['pattern']} 的文件 → 归入「{r['target_folder']}」")
        else:
            rule_lines.append(f"- 文件名包含「{r['pattern']}」的文件 → 归入「{r['target_folder']}」")
    rules_text = "\n".join(rule_lines) if rule_lines else "（无自定义规则）"

    sub_text = "、".join(subfolders) if subfolders else "（暂无子文件夹）"

    file_items = []
    for f in files:
        summary = f.get("summary") or "（无可用正文摘要，请仅依据文件名判断）"
        file_items.append({
            "file_id": f["file_id"],
            "name": f["name"],
            "ext": f.get("ext", ""),
            "size_text": f.get("size_text", ""),
            "mtime": f.get("mtime", ""),
            "summary": summary,
        })

    user_prompt = (
        f"【目标目录】{folder_path}\n"
        f"【目录中已存在的子文件夹】{sub_text}\n"
        f"【自定义规则】\n{rules_text}\n\n"
        f"【待归档文件（共 {len(files)} 个）】\n"
        f"{json.dumps(file_items, ensure_ascii=False, indent=2)}\n\n"
    )

    # 只有用户填写了自然语言指令时，才追加规划要求与扩展字段，
    # 留空时保持旧版全量归档逻辑不变。
    if user_instruction:
        user_prompt += (
            "【用户自定义整理指令（最高优先级，必须严格遵守）】\n"
            f"{user_instruction}\n\n"
            "请先把该指令转化为本次归档策略，并在 JSON 顶层给出 plan_summary（不超过 40 字的中文策略说明）。\n"
            "对每个文件额外给出 action 字段：符合指令、需要正常归档的填 \"move\"；"
            "按指令本次应跳过不处理的填 \"ignore\"，并在 reason 中说明跳过原因。\n\n"
            "请严格按以下 JSON 格式返回（items 中每条都必须带 action）：\n"
            '{"plan_summary": "本次策略说明（不超过40字）", "items": '
            '[{"file_id": "文件ID", "action": "move 或 ignore", "target_folder": "目标目录", '
            '"new_filename": "新的文件名.扩展名", "is_duplicate": false, "duplicate_group": "", '
            '"reason": "分类或跳过理由"}]}\n'
        )
    else:
        user_prompt += "请为以上每个 file_id 输出一条归档建议，严格按 JSON 格式返回。"

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]


def _chat_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise AIError("未配置 Base URL")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def chat_completion(settings: dict, messages: list, timeout: int = 90,
                    max_tokens: int = 2000, model: str = None) -> str:
    """调用 OpenAI 兼容的 /chat/completions 接口，返回文本内容。

    model 参数用于视觉模型与主模型分离：传 None 时使用主模型。
    """
    base_url = settings.get("api_base_url", "")
    api_key = settings.get("api_key", "")
    model = model or settings.get("model_name", "") or "gpt-4o-mini"

    url = _chat_url(base_url)
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "stream": False,
    }

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.exceptions.Timeout:
        raise AIError("请求超时，AI 服务在规定时间内未响应")
    except requests.exceptions.ConnectionError:
        raise AIError("无法连接到 AI 服务，请检查网络或 Base URL 是否正确")
    except requests.exceptions.RequestException as e:
        raise AIError(f"网络请求异常：{e}")

    if resp.status_code != 200:
        detail = ""
        try:
            body = resp.json()
            detail = body.get("error", {}).get("message") or json.dumps(body, ensure_ascii=False)
        except Exception:
            detail = resp.text[:300]
        raise AIError(f"接口返回 HTTP {resp.status_code}：{detail}")

    try:
        data = resp.json()
        choice = data["choices"][0]
        content = choice["message"].get("content")
    except (KeyError, IndexError, ValueError) as e:
        raise AIError(f"接口返回格式异常：{e}")
    if not isinstance(content, str) or not content.strip():
        finish = choice.get("finish_reason", "unknown")
        usage = data.get("usage") or {}
        details = usage.get("completion_tokens_details") or {}
        reasoning_tokens = details.get("reasoning_tokens")
        extra = f"，思考已用 {reasoning_tokens} token" if reasoning_tokens else ""
        if finish == "length":
            raise AIOutputError(
                f"模型思考耗尽了输出额度（max_tokens={max_tokens}{extra}，finish_reason=length），"
                "未生成最终 JSON；请减少单批文件数或换用非思考模型"
            )
        raise AIOutputError(f"模型返回内容为空（finish_reason={finish}{extra}）")
    return content


def parse_json_response(raw: str) -> dict:
    """从模型输出中稳健提取 JSON（正则兜底 { ... }，并修复常见尾逗号）。"""
    if not raw:
        raise ValueError("模型返回内容为空")
    text = raw.strip()
    text = re.sub(r"```(?:json)?", "", text, flags=re.IGNORECASE).replace("```", "").strip()

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start:end + 1]

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        fixed = re.sub(r",\s*([}\]])", r"\1", text)  # 去掉尾逗号
        return json.loads(fixed)


def _normalize_items(data: dict, valid_ids: set, allow_ignore: bool) -> list:
    """清洗模型返回的 items，保证 file_id 合法、字段类型安全。"""
    items = data.get("items", [])
    if not isinstance(items, list):
        raise ValueError("items 字段不是数组")
    clean = []
    for it in items:
        if not isinstance(it, dict):
            continue
        fid = str(it.get("file_id", ""))
        if fid not in valid_ids:
            continue
        action = str(it.get("action") or "move").strip().lower()
        if action not in ("move", "ignore") or not allow_ignore:
            action = "move"  # 未填写指令时忽略模型多给的 action，保持旧逻辑
        target = str(it.get("target_folder") or "").strip() or "待人工确认"
        new_name = str(it.get("new_filename") or "").strip()
        clean.append({
            "file_id": fid,
            "action": action,
            "target_folder": target,
            "new_filename": new_name,
            "is_duplicate": bool(it.get("is_duplicate", False)),
            "duplicate_group": str(it.get("duplicate_group") or ""),
            "reason": str(it.get("reason") or "")[:50],
        })
    return clean


def _rule_matches_file(file: dict, rule: dict) -> bool:
    """判断单个文件是否命中自定义规则（关键字 / 扩展名）。"""
    pattern = (rule.get("pattern") or "").strip()
    if not pattern:
        return False
    name = file.get("name") or ""
    if rule.get("match_type") == "ext":
        p = pattern if pattern.startswith(".") else "." + pattern
        ext = (file.get("ext") or os.path.splitext(name)[1] or "").lower()
        return ext == p.lower()
    return pattern.lower() in name.lower()


def _find_custom_rule(file: dict, rules: list):
    """返回第一条命中的启用规则；规则顺序与 db.list_rules() 一致（新规则在前）。"""
    for rule in rules or []:
        if rule.get("enabled") and _rule_matches_file(file, rule):
            return rule
    return None


def apply_custom_rules(items: list, files: list, rules: list) -> list:
    """让用户自定义规则在 AI 结果中优先命中，并给每条建议打上 matched_rule 标记。

    AI 仍负责语义分类与重命名；但“用户已经教过”的目标目录优先于模型建议，
    这样下次扫描时才能直观看到“软件真的学会了”。
    """
    by_id = {f.get("file_id"): f for f in (files or [])}
    enabled = [r for r in (rules or []) if r.get("enabled")]
    for it in items or []:
        file = by_id.get(it.get("file_id"))
        rule = _find_custom_rule(file, enabled) if file else None
        # 被用户指令要求跳过的文件，不再用规则贴“规则命中”标签
        if rule and it.get("action") != "ignore":
            it["target_folder"] = rule.get("target_folder") or it.get("target_folder") or "待人工确认"
            it["reason"] = f"命中自定义规则：{rule.get('pattern', '')}"[:25]
            it["matched_rule"] = True
        else:
            it["matched_rule"] = False
    return items


def _analyze_text(settings: dict, folder_path: str, files: list, rules: list,
                  subfolders: list, user_instruction: str) -> dict:
    """文本模型分析（文档类文件）。解析失败会抛出异常，由 analyze 统一兜底。"""
    messages = build_messages(folder_path, files, rules, subfolders, user_instruction)
    raw = chat_completion(settings, messages, max_tokens=TEXT_MAX_TOKENS)
    data = parse_json_response(raw)
    valid_ids = {f["file_id"] for f in files}
    items = _normalize_items(data, valid_ids, allow_ignore=bool(user_instruction))
    return {
        "items": items,
        "plan_summary": str(data.get("plan_summary") or "")[:40],
        "raw": raw[:1500],
    }


def _fallback_item(file: dict, reason: str) -> dict:
    """视觉失败时的降级条目：保留文件在列表中，标记为待人工确认。"""
    return {
        "file_id": file["file_id"],
        "action": "move",
        "target_folder": "待人工确认",
        "new_filename": file.get("name", ""),
        "is_duplicate": False,
        "duplicate_group": "",
        "reason": reason[:50],
        "vision": True,
        "vision_ok": False,
    }


def analyze_image(settings: dict, file: dict, user_instruction: str = "") -> dict:
    """调用视觉模型识别单张图片。失败时抛出异常，由 analyze 单文件降级。"""
    import scanner  # 延迟导入，避免与扫描模块相互耦合

    b64 = scanner.prepare_image_b64(file["path"])
    model = settings.get("vision_model") or settings.get("model_name")
    ext = file.get("ext", "") or ""

    text_hint = (
        f"文件信息：名称「{file.get('name', '')}」，扩展名 {ext}，"
        f"大小 {file.get('size_text', '')}，修改时间 {file.get('mtime', '')}。\n"
        "请识别这张图片的真实内容，并给出归档建议。"
    )
    if user_instruction:
        text_hint += (
            f"\n用户整理指令（需一并遵守）：{user_instruction}\n"
            "若该图片不符合指令范围，action 填 ignore 并说明原因。"
        )

    messages = [
        {"role": "system", "content": VISION_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": text_hint},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}},
            ],
        },
    ]
    raw = chat_completion(settings, messages, timeout=90, max_tokens=400, model=model)
    data = parse_json_response(raw)
    # 兼容模型返回 {"items":[{...}]} 或直接返回单个对象
    if isinstance(data.get("items"), list) and data["items"]:
        data = data["items"][0]

    action = str(data.get("action") or "move").strip().lower()
    if action not in ("move", "ignore"):
        action = "move"
    target = str(data.get("target_folder") or "").strip() or "待人工确认"
    new_name = str(data.get("new_filename") or "").strip()
    if new_name:
        # 保证保留原扩展名，避免模型把后缀丢掉
        if ext and not new_name.lower().endswith(ext.lower()):
            new_name += ext
    else:
        new_name = file.get("name", "")
    return {
        "file_id": file["file_id"],
        "action": action,
        "target_folder": target,
        "new_filename": new_name,
        "is_duplicate": False,
        "duplicate_group": "",
        "reason": str(data.get("reason") or "视觉识别完成")[:50],
        "vision": True,
        "vision_ok": True,
    }


def analyze(settings: dict, folder_path: str, files: list, rules: list,
            subfolders: list, user_instruction: str = "",
            vision_enabled: bool = False) -> dict:
    """调用 AI 分析文件，返回结构化建议。失败时返回 ok=False 与可读错误。

    控制流：
      1) 文档类文件走文本模型（带可选的自然语言指令）；
      2) 开启视觉时，图片逐张调用视觉模型，单张失败只降级该图片；
      3) 未填写指令时保持全量归档，action 一律按 move 处理。
    """
    files = files or []
    user_instruction = (user_instruction or "").strip()[:500]
    if not files:
        return {"ok": True, "items": [], "plan_summary": ""}
    if not settings.get("api_base_url"):
        return {"ok": False, "error": "尚未配置 AI 接口（Base URL 为空），请到「规则与设置」中填写"}
    if not settings.get("api_key") and not _is_local_url(settings.get("api_base_url", "")):
        return {"ok": False, "error": "尚未配置 API Key，请到「规则与设置」中填写"}

    images = [f for f in files if vision_enabled and is_image_file(f)]
    text_files = [f for f in files if not (vision_enabled and is_image_file(f))]

    plan_summary = ""
    items = []
    text_error = None
    raw_preview = ""

    # ---- 1) 文档类文件：文本模型 ----
    if text_files:
        try:
            res = _analyze_text(settings, folder_path, text_files, rules, subfolders, user_instruction)
            items.extend(res["items"])
            plan_summary = res.get("plan_summary", "")
            raw_preview = res.get("raw", "")
        except Exception as e:  # 保留已扫描列表，由上层提示并降级
            if isinstance(e, AIOutputError):
                # 模型有响应但没给出最终 JSON（多数是思考耗尽输出额度）
                text_error = f"AI 分析未完成：{e}"
            elif isinstance(e, AIError):
                # 断网 / 超时 / 401 等接口错误，保留原始原因以便界面给出具体提示
                text_error = f"AI 服务连接失败：{e}。请检查网络、Base URL 或 API Key。"
            else:
                # 模型输出不是合法 JSON（parse_json_response / _normalize_items 抛出）
                text_error = f"AI 返回内容无法解析为 JSON：{e}"
            logging.warning("[ai] 文本文件分析失败：%s", e)

    # ---- 2) 图片：逐张视觉识别，单文件异常隔离 ----
    vision_failed = []
    for idx, f in enumerate(images):
        if idx >= MAX_VISION_FILES:
            items.append(_fallback_item(f, "超出本次视觉识别数量上限，请人工确认"))
            vision_failed.append(f["file_id"])
            continue
        try:
            items.append(analyze_image(settings, f, user_instruction))
        except Exception as e:
            # 图片损坏 / 模型不支持图片（HTTP 400 等）→ 仅该图片降级
            logging.warning("[vision] 第 %d 张图片识别失败：%s", idx + 1, e)
            items.append(_fallback_item(f, "视觉识别失败或当前模型不支持图片"))
            vision_failed.append(f["file_id"])

    # ---- 3) 按原文件顺序合并结果 ----
    by_id = {it["file_id"]: it for it in items}
    ordered = []
    for f in files:
        it = by_id.get(f["file_id"])
        if it:
            ordered.append(it)
        else:
            ordered.append({
                "file_id": f["file_id"], "action": "move",
                "target_folder": "待人工确认", "new_filename": f.get("name", ""),
                "is_duplicate": False, "duplicate_group": "",
                "reason": "AI 未返回该文件建议",
                "vision": bool(f.get("vision")), "vision_ok": False,
            })

    # 自定义规则优先级最高：即使模型给出别的目录，也统一覆盖并打上“规则命中”
    apply_custom_rules(ordered, files, rules)

    if text_error and not items:
        return {"ok": False, "error": text_error, "raw": raw_preview}
    warnings = []
    if text_error:
        warnings.append(text_error)
    if vision_failed:
        warnings.append(f"{len(vision_failed)} 张图片识别失败，已标记为「待人工确认」")
    result = {
        "ok": True,
        "items": ordered,
        "plan_summary": plan_summary,
        "vision_used": bool(images),
        "vision_failed": vision_failed,
        "raw": raw_preview,
    }
    if warnings:
        result["warning"] = "；".join(warnings)
        result["can_fallback"] = True
    return result


def _tiny_test_image_b64() -> str:
    """生成一张 96x96 的白底测试小图，用于视觉接口连通性测试。"""
    try:
        import io
        import base64
        from PIL import Image, ImageDraw

        img = Image.new("RGB", (96, 96), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle([12, 12, 84, 84], outline=(120, 140, 170), width=2)
        draw.text((26, 40), "VISION TEST", fill=(40, 60, 90))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=70)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return ""


def test_vision(settings: dict) -> dict:
    """测试视觉模型是否可用（发送一张极小的测试图片）。"""
    b64 = _tiny_test_image_b64()
    if not b64:
        return {"ok": False, "message": "无法生成测试图片（Pillow 不可用）"}
    model = settings.get("vision_model") or settings.get("model_name")
    messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": "请只回复两个字：正常"},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}},
        ],
    }]
    try:
        chat_completion(settings, messages, timeout=30, max_tokens=20, model=model)
        return {"ok": True, "message": "视觉模型可用"}
    except AIError as e:
        return {"ok": False, "message": str(e)}


def test_connection(settings: dict) -> dict:
    """测试接口连通性，返回 ok / message / latency（若开启视觉则一并测试）。"""
    start = time.time()
    try:
        chat_completion(
            settings,
            [{"role": "user", "content": "请只回复两个字：正常"}],
            timeout=30,
            max_tokens=20,
        )
        latency = int((time.time() - start) * 1000)
        message = f"连接成功，耗时 {latency} ms"
        # 视觉开关打开时，额外验证视觉模型是否支持图片输入
        if str(settings.get("vision_enabled", "0")) == "1":
            vr = test_vision(settings)
            message += "；视觉模型：" + ("可用" if vr.get("ok") else f"不可用（{vr.get('message')}）")
        return {"ok": True, "message": message, "latency": latency}
    except AIError as e:
        return {"ok": False, "message": str(e)}


# --------------------------------------------------------------------------
# 本地规则降级（断网 / 未配置 AI 时仍可完整走通流程）
# --------------------------------------------------------------------------
EXT_CATEGORY = [
    ({".pdf", ".doc", ".docx", ".txt", ".md", ".csv", ".rtf"}, "文档资料"),
    ({".ppt", ".pptx", ".key"}, "演示文稿"),
    ({".xls", ".xlsx"}, "表格数据"),
    ({".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".ico"}, "图片素材"),
    ({".mp4", ".mov", ".avi", ".mkv", ".mp3", ".wav", ".flac"}, "音视频"),
    ({".zip", ".rar", ".7z", ".tar", ".gz"}, "压缩包"),
    ({".py", ".js", ".html", ".css", ".json", ".java", ".cpp", ".c", ".sh"}, "代码文件"),
]

_DUP_SUFFIX = re.compile(r"(?:_?终版|_?最终版|_?副本|_?copy|_?final|\(\d+\)|（\d+）)+$", re.IGNORECASE)


def _normalize_stem(name: str) -> str:
    stem, _ = os.path.splitext(name)
    stem = _DUP_SUFFIX.sub("", stem).strip(" _-")
    return stem.lower()


def local_suggestion(files: list, rules: list) -> dict:
    """基于本地规则与扩展名给出建议，用于 AI 不可用时的降级整理。"""
    enabled_rules = [r for r in (rules or []) if r.get("enabled")]

    # 先统计基于文件名（去版本后缀）的重复组
    groups = {}
    for f in files:
        key = _normalize_stem(f["name"])
        groups.setdefault(key, []).append(f["file_id"])
    dup_files = {k: v for k, v in groups.items() if len(v) > 1}

    items = []
    for f in files:
        name = f["name"]
        ext = f.get("ext", "")
        target = ""
        reason = ""
        matched_rule = False

        # 1) 自定义规则优先
        rule = _find_custom_rule(f, enabled_rules)
        if rule:
            target = rule["target_folder"]
            reason = f"命中自定义规则：{rule.get('pattern', '')}"
            matched_rule = True

        # 2) 扩展名归类
        if not target:
            for exts, folder in EXT_CATEGORY:
                if ext.lower() in exts:
                    target = folder
                    reason = f"按扩展名 {ext} 归类"
                    break
        if not target:
            target = "等其他文件"
            reason = "无法识别类型，按扩展名兜底"

        key = _normalize_stem(name)
        is_dup = key in dup_files
        items.append({
            "file_id": f["file_id"],
            "action": "move",
            "target_folder": target,
            "new_filename": name,
            "is_duplicate": is_dup,
            "duplicate_group": key if is_dup else "",
            "reason": reason[:25],
            "matched_rule": matched_rule,
        })
    return {"ok": True, "items": items, "mode": "local"}
