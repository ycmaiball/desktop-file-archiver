"""受限的多轮归档规划。模型只能请求批内证据，没有移动工具或任意路径入口。"""
import datetime as dt
import hashlib
import os
import re
from collections import Counter, defaultdict

import ai_client as ai
import organizer
import scanner

BATCH_SIZE = 20
MAX_FILES = 100
MAX_ROUNDS = 3
MAX_COMPARE_BYTES = 128 * 1024 * 1024
READABLE = scanner.TEXT_EXTS | scanner.DOCX_EXTS | scanner.PPTX_EXTS | scanner.PDF_EXTS


class Cancelled(Exception):
    pass


def time_filter(files, instruction, now=None):
    """最近 N 天指含今天的 N 个本地自然日。只对明确的正向范围提前过滤。"""
    now = now or dt.datetime.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    matches = list(re.finditer(
        r"(?:最近|近|过去)\s*(\d{1,3}|一|二|两|三|四|五|六|七|八|九|十|十四|三十)\s*天|上周|本周|今天|昨天",
        instruction))
    if len(matches) != 1:
        return files, [], ""
    match = matches[0]
    if re.search(r"(排除|跳过|不要|不含|除了?|忽略|保留).{0,6}$", instruction[:match.start()]):
        return files, [], ""
    if re.match(r"\s*(前|以前|之前|以外|外|之外|后|及以前)", instruction[match.end():]):
        return files, [], ""
    if re.match(r"[^，。；,;]{0,9}(?:排除|跳过|不用|不要|不整理|忽略|保留原位)", instruction[match.end():]):
        return files, [], ""
    what = match.group(0)
    end = now
    if match.group(1):
        raw = match.group(1)
        count = int(raw) if raw.isdecimal() else {
            "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
            "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "十四": 14, "三十": 30}[raw]
        if count < 1:
            raise ValueError("最近天数必须大于零")
        start = today - dt.timedelta(days=count - 1)
    elif what in ("本周", "上周"):
        start = today - dt.timedelta(days=today.weekday())
        if what == "上周":
            end = start - dt.timedelta(microseconds=1)
            start -= dt.timedelta(days=7)
    elif what == "昨天":
        start, end = today - dt.timedelta(days=1), today - dt.timedelta(microseconds=1)
    else:
        start = today
    allowed, skipped = [], []
    for f in files:
        when = dt.datetime.fromtimestamp(f["mtime_ts"])
        (allowed if start <= when <= end else skipped).append(f)
    return allowed, skipped, f"修改时间 {start:%Y-%m-%d %H:%M} 至 {end:%Y-%m-%d %H:%M}"


def review(file, reason, action="review"):
    return {"file_id": file["file_id"], "reason": reason, "action": action,
            "target_folder": "待人工确认", "new_filename": file["name"],
            "is_duplicate": False, "duplicate_group": "", "matched_rule": False}


def _verify(root, f):
    if f.get("identity"):
        organizer.check_unchanged(root, f["path"], f["identity"])


def _validated(f, item):
    """失败、缺项、乱写路径或后缀异常均等待明确复核。"""
    if not item:
        return review(f, "模型未返回唯一建议")
    if item["action"] == "ignore":
        return review(f, item["reason"] or "按本次指令跳过", "ignore")
    if item["action"] != "move" or item["target_folder"] == "待人工确认":
        return review(f, item["reason"] or "信息不足")
    try:
        folder = item["target_folder"]
        if organizer.safe_rel_folder(folder) != folder or re.search(r"[/\\]", folder):
            return review(f, "建议目录不规范，请自行选择")
        name = item.get("new_filename") or f["name"]
        if (organizer.safe_filename(name) != name or
                os.path.splitext(name)[1].casefold() != f["ext"].casefold()):
            return review(f, "文件名或扩展名异常，请核对")
        item["new_filename"] = name
    except (ValueError, organizer.PathValidationError):
        return review(f, "建议含非法路径，请重新指定")
    return item


class Evidence:
    def __init__(self, root, settings, mode, vision, instruction, update, cancelled):
        self.root = root
        self.settings = settings
        self.mode = mode
        self.vision = vision and mode != "names"
        self.instruction = instruction
        self.update = update
        self.cancelled = cancelled
        self.images = {}
        self.bad_images = set()
        self.budget = MAX_COMPARE_BYTES
        self.usage = Counter()
        self.steps = []

    def check(self):
        if self.cancelled():
            raise Cancelled()

    def log(self, message):
        self.check()
        self.steps.append(message)
        self.update(message)

    def tools(self, files, evidence):
        if self.mode == "names":
            return {}
        available = defaultdict(list)
        for f in files:
            fid = f["file_id"]
            existing = evidence.get(fid, {})
            if f["ext"] in READABLE and "summary" not in existing:
                available["read_summary"].append(fid)
            if self.vision and ai.is_image_file(f) and fid not in self.images:
                available["inspect_image"].append(fid)
            if "same_content_as" not in existing:
                available["compare_content"].append(fid)
        if len(available["compare_content"]) < 2 or self.budget <= 0:
            del available["compare_content"]
        return dict(available)

    def image(self, f):
        fid = f["file_id"]
        if fid in self.images:
            return self.images[fid]
        fallback = "视觉识别失败，需人工核对"
        if self.usage["images"] >= ai.MAX_VISION_FILES:
            item = review(f, "本次已达到 6 张图片上限")
        else:
            self.usage["images"] += 1
            self.log(f"视觉模型识别第 {self.usage['images']} 张图片")
            try:
                _verify(self.root, f)
                item = _validated(f, ai.analyze_image(self.settings, f, self.instruction))
            except Exception:
                item = review(f, fallback)
        if item["action"] == "review":
            self.bad_images.add(fid)
        self.images[fid] = item
        return item

    def compare(self, files, evidence):
        """只向模型返回相同内容的临时编号，不发送原始字节或文件哈希。"""
        same = defaultdict(list)
        sizes = Counter(f.get("size") for f in files)
        for f in files:
            self.check()
            fid = f["file_id"]
            row = evidence.setdefault(fid, {})
            row["same_content_as"] = []
            if sizes[f.get("size")] < 2:
                continue
            if f.get("size", 0) > self.budget:
                row["same_content_as"] = "超出本次比对额度，未验证"
                continue
            try:
                _verify(self.root, f)
                digest = hashlib.sha256()
                with open(f["path"], "rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        self.check()
                        self.budget -= len(chunk)
                        if self.budget < 0:
                            raise OSError("比对额度不足")
                        digest.update(chunk)
                _verify(self.root, f)
                same[digest.digest()].append(fid)
            except (OSError, organizer.PathValidationError):
                row["same_content_as"] = "无法读取，未验证"
        for ids in same.values():
            for fid in ids:
                evidence[fid]["same_content_as"] = [x for x in ids if x != fid]
        self.usage["compared"] += len(files)
        self.log(f"本机核对 {len(files)} 份文件，发现 {sum(len(v) > 1 for v in same.values())} 组相同内容")

    def collect(self, requests, available, index, evidence):
        selected = defaultdict(set)
        for req in requests[:20]:
            if not isinstance(req, dict):
                continue
            tool = req.get("tool")
            ids = req.get("file_ids")
            if not isinstance(tool, str) or tool not in available or not isinstance(ids, list):
                continue
            selected[tool].update(str(fid) for fid in ids if str(fid) in available[tool])
        used = False
        for tool, ids in selected.items():
            if not ids:
                continue
            group = [f for key, f in index.items() if key in ids]
            if tool == "compare_content":
                if len(group) < 2:
                    continue
                self.compare(group, evidence)
            elif tool == "read_summary":
                self.log(f"在本机提取 {len(group)} 份文档的正文节选")
                for f in group:
                    self.check()
                    row = evidence.setdefault(f["file_id"], {})
                    try:
                        _verify(self.root, f)
                        body = f.get("summary") or scanner.extract_text(f["path"], 500)
                        _verify(self.root, f)
                        row["summary"] = body[:500] or "无可用正文"
                        self.usage["summaries"] += int(bool(body))
                    except (OSError, organizer.PathValidationError):
                        row["summary"] = "文件无法读取，请人工核对"
            elif tool == "inspect_image":
                for f in group:
                    image = self.image(f)
                    evidence.setdefault(f["file_id"], {})["image"] = {
                        k: image[k] for k in ("reason", "action", "target_folder", "new_filename")}
            used = True
        return used


def _plan_batch(agent, group, number, total):
    evidence = {}
    index = {f["file_id"]: f for f in group}
    records = group if agent.mode != "names" else [
        {"file_id": f["file_id"], "name": f["name"]} for f in group]
    title = ""
    output = {}
    last = False
    for turn in range(MAX_ROUNDS):
        final = last or turn == MAX_ROUNDS - 1
        available = {} if final else agent.tools(group, evidence)
        agent.log(f"第 {number}/{total} 组 · 第 {turn + 1} 轮" +
                  ("，请模型汇总建议" if final or evidence else "，请模型判断需要哪些资料"))
        messages = ai.build_messages("", records, [], [], agent.instruction, tools=available,
                                     evidence=evidence, final=final or not available)
        agent.usage["rounds"] += 1
        raw = ai.chat_completion(agent.settings, messages, max_tokens=ai.TEXT_MAX_TOKENS, timeout=60)
        agent.check()
        data = ai.parse_json_response(raw)
        if not isinstance(data, dict):
            raise ValueError("模型返回的格式不正确")
        title = str(data.get("plan_summary") or title)[:90]
        requests = data.get("requests", [])
        if isinstance(requests, list) and requests and not final:
            if title:
                agent.log(f"规划 · {title}")
            if not agent.collect(requests, available, index, evidence):
                agent.log("没有可授权的新资料，要求模型根据现有信息收尾")
                last = True
            continue
        items = ai._normalize_items(data, set(index), allow_ignore=True)
        counts = Counter(it["file_id"] for it in items)
        output = {it["file_id"]: it for it in items if counts[it["file_id"]] == 1}
        break

    rows = []
    for f in group:
        fid = f["file_id"]
        # 某些模型只返回文档条目。仅在已经授权图片且缺项时单独补一次。
        if fid not in output and agent.vision and ai.is_image_file(f) and counts.get(fid, 0) == 0:
            item = agent.image(f)
        elif fid in agent.bad_images or (fid in agent.images and agent.images[fid]["action"] == "ignore"):
            item = agent.images[fid]
        else:
            item = _validated(f, output.get(fid))
        if fid in agent.images:
            item.update(vision=True, vision_ok=fid not in agent.bad_images)
        matching = evidence.get(fid, {}).get("same_content_as")
        if isinstance(matching, list) and matching:
            ids = [fid, *matching]
            item.update(is_duplicate=True, duplicate_group="相同内容 " + min(ids), exact_copy=True)
            if (re.search(r"只(?:保)?留最新|仅(?:保)?留最新", agent.instruction)
                    and "旧版归入" not in agent.instruction and item["action"] == "move"):
                newest = max(index[k].get("mtime_ts", 0) for k in ids)
                if f.get("mtime_ts", 0) < newest:
                    item.update(action="ignore", reason="相同内容已有较新版本，原件保留在原处")
                elif sum(index[k].get("mtime_ts", 0) == newest for k in ids) > 1:
                    item.update(action="review", reason="相同内容的修改时间一致，请选择要移动的版本")
        rows.append(item)
    return rows, title


def run(settings, folder, files, rules, instruction="", vision=False, *, mode="summary",
        update=lambda message: None, cancelled=lambda: False):
    if mode not in ("names", "summary", "local"):
        return {"ok": False, "error": "请选择有效的分析方式"}
    if mode == "local" and not ai._is_local_url(settings.get("api_base_url", "")):
        return {"ok": False, "error": "本机模式只允许连接本机模型"}
    if len(files) > MAX_FILES:
        return {"ok": False, "error": f"请分批处理，每次最多勾选 {MAX_FILES} 份"}
    agent = Evidence(folder, settings, mode, vision, instruction[:500], update, cancelled)
    results, summaries, warnings = [], [], []
    total = (len(files) + BATCH_SIZE - 1) // BATCH_SIZE
    successful = 0
    try:
        for start in range(0, len(files), BATCH_SIZE):
            batch = files[start:start + BATCH_SIZE]
            number = start // BATCH_SIZE + 1
            try:
                values, title = _plan_batch(agent, batch, number, total)
                results.extend(values)
                if title and title not in summaries:
                    summaries.append(title)
                successful += 1
            except (ai.AIError, ValueError, TypeError, KeyError) as exc:
                prefix = "AI 分析未完成" if isinstance(exc, ai.AIOutputError) else (
                    "AI 服务连接失败" if isinstance(exc, ai.AIError) else "AI 返回格式异常")
                message = f"{prefix}：{exc}" if isinstance(exc, ai.AIError) else prefix
                if not successful:
                    return {"ok": False, "error": message, "steps": agent.steps}
                warnings.append(f"第 {number} 组{message}，其余文件留待核对")
                results.extend(review(f, "未获得可用建议") for f in files[start:])
                break
        if agent.bad_images:
            warnings.append(f"{len(agent.bad_images)} 张图片未识别，已保留在原处")
        ai.apply_custom_rules(results, files, rules)
        for item in results:
            if (item.get("matched_rule")
                    and item["model_folder"].casefold() != item["rule_folder"].casefold()):
                item["rule_conflict"] = True
                item["action"] = "review"
                item["reason"] = "规则与模型建议不同，请选择去向"
        ready = sum(it["action"] == "move" for it in results)
        ignored = sum(it["action"] == "ignore" for it in results)
        agent.log(f"计划完成 · 可归档 {ready}，跳过 {ignored}，待核对 {len(results) - ready - ignored}")
    except Cancelled:
        return {"ok": False, "cancelled": True, "error": "已停止分析，原预览保持不变"}
    return {
        "ok": True, "mode": "ai", "items": results, "plan_summary": " / ".join(summaries)[:180],
        "vision_used": bool(agent.images), "vision_failed": sorted(agent.bad_images),
        "steps": agent.steps, "usage": dict(agent.usage),
        "warning": "。".join(warnings), "can_fallback": bool(warnings),
    }
