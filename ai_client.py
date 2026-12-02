# -*- coding: utf-8 -*-
"""AI 客户端：对接任意 OpenAI 兼容接口（云端大模型 / 本地 Ollama）。

AI 只负责“语义”部分：分类、重命名、识别重复版本、给出理由。
任何网络 / 接口异常都封装成 AIError 抛出，由上层捕获并触发“本地规则降级”。
"""
import json
import re
import time
import requests

SYSTEM_PROMPT = """你是一个严谨的桌面文件归档助手。请根据每个文件的名称、扩展名、大小、修改时间与正文摘要，为其推荐归档目录和规范的新文件名。

规则要求：
1. 优先匹配用户提供的【自定义规则】和【目录中已存在的子文件夹】，保持命名与已有风格一致。
2. 目标目录 target_folder 只能是一个简洁的文件夹名称（不要包含路径分隔符 / \\），不要编造深层路径。
3. new_filename 必须是规范化的文件名，保留原扩展名，去掉“新建文本文档(2)”“副本”“(1)”等杂乱后缀，体现文档主题。
4. 若多个文件内容或名称高度相似（同一份文档的多版本），将它们标记 is_duplicate=true，并给出相同的 duplicate_group（可用规范化的主题名）。
5. 若无法判断（例如纯图片、加密 / 损坏文件没有摘要），target_folder 必须设为 "待人工确认"，不得编造内容。
6. reason 为不超过 25 个字的中文分类理由。
7. 同一批待归档文件请尽量归纳合并到 3~5 个语义清晰的一级目录中，避免为单个文件创建孤立的冷门目录，提高目录整洁度。

你必须严格输出纯 JSON（不要包含 Markdown 代码块、不要任何解释文字），格式如下：
{"items": [{"file_id": "文件ID", "target_folder": "目标目录", "new_filename": "新的文件名.扩展名", "is_duplicate": false, "duplicate_group": "", "reason": "分类理由"}]}
只输出 JSON，不要输出其它内容。"""


class AIError(Exception):
    """AI 调用相关的可读异常。"""


def build_messages(folder_path: str, files: list, rules: list, subfolders: list) -> list:
    """构造发送给模型的消息列表。"""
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
        "请为以上每个 file_id 输出一条归档建议，严格按 JSON 格式返回。"
    )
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


def chat_completion(settings: dict, messages: list, timeout: int = 90, max_tokens: int = 2000) -> str:
    """调用 OpenAI 兼容的 /chat/completions 接口，返回文本内容。"""
    base_url = settings.get("api_base_url", "")
    api_key = settings.get("api_key", "")
    model = settings.get("model_name", "") or "gpt-4o-mini"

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
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, ValueError) as e:
        raise AIError(f"接口返回格式异常：{e}")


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


def analyze(settings: dict, folder_path: str, files: list, rules: list, subfolders: list) -> dict:
    """调用 AI 分析文件，返回结构化建议。失败时返回 ok=False 与可读错误。"""
    if not files:
        return {"ok": True, "items": []}
    if not settings.get("api_base_url"):
        return {"ok": False, "error": "尚未配置 AI 接口（Base URL 为空），请到「规则与设置」中填写"}
    if not settings.get("api_key") and "localhost" not in settings.get("api_base_url", "") \
            and "127.0.0.1" not in settings.get("api_base_url", ""):
        return {"ok": False, "error": "尚未配置 API Key，请到「规则与设置」中填写"}

    messages = build_messages(folder_path, files, rules, subfolders)
    raw = chat_completion(settings, messages)
    try:
        data = parse_json_response(raw)
        items = data.get("items", [])
        if not isinstance(items, list):
            raise ValueError("items 字段不是数组")
    except Exception as e:
        return {"ok": False, "error": f"AI 返回内容无法解析为 JSON：{e}", "raw": raw[:1500]}

    valid_ids = {f["file_id"] for f in files}
    clean = []
    for it in items:
        if not isinstance(it, dict):
            continue
        fid = str(it.get("file_id", ""))
        if fid not in valid_ids:
            continue
        target = str(it.get("target_folder") or "").strip() or "待人工确认"
        new_name = str(it.get("new_filename") or "").strip()
        clean.append({
            "file_id": fid,
            "target_folder": target,
            "new_filename": new_name,
            "is_duplicate": bool(it.get("is_duplicate", False)),
            "duplicate_group": str(it.get("duplicate_group") or ""),
            "reason": str(it.get("reason") or "")[:50],
        })
    return {"ok": True, "items": clean, "raw": raw[:1500]}


def test_connection(settings: dict) -> dict:
    """测试接口连通性，返回 ok / message / latency。"""
    start = time.time()
    try:
        chat_completion(
            settings,
            [{"role": "user", "content": "请只回复两个字：正常"}],
            timeout=30,
            max_tokens=20,
        )
        latency = int((time.time() - start) * 1000)
        return {"ok": True, "message": f"连接成功，耗时 {latency} ms", "latency": latency}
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
    stem, _ = __import__("os").path.splitext(name)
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

        # 1) 自定义规则优先
        for r in enabled_rules:
            pattern = (r.get("pattern") or "").strip()
            if not pattern:
                continue
            if r.get("match_type") == "ext":
                p = pattern if pattern.startswith(".") else "." + pattern
                if ext.lower() == p.lower():
                    target = r["target_folder"]
                    reason = f"命中自定义规则：{pattern}"
                    break
            else:
                if pattern.lower() in name.lower():
                    target = r["target_folder"]
                    reason = f"文件名包含「{pattern}」"
                    break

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
            "target_folder": target,
            "new_filename": name,
            "is_duplicate": is_dup,
            "duplicate_group": key if is_dup else "",
            "reason": reason[:25],
        })
    return {"ok": True, "items": items, "mode": "local"}
