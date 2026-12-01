"""多模态 AI 导入：材料直传已配置的 OpenAI 兼容 chat/completions 接口。

不做本地识别、不做 PDF/Word 文本抽取、不提供 mock：服务端只负责把材料编码成
data URL（或纯文本）发给模型，再把返回的 JSON 清洗成题目草稿。配置只需要
GEOBANK_AI_BASE_URL / GEOBANK_AI_API_KEY / GEOBANK_AI_MODEL（超时可选）。
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request

from .catalog import catalog
from .config import CONTRACT_VERSION

QUESTION_TYPES = ["单项选择", "综合题"]
FORBIDDEN_FIELDS = {"id", "status", "created_at", "updated_at", "content_hash"}
log = logging.getLogger("geobank.multimodal")

DEFAULT_TIMEOUT = 120
MIN_TIMEOUT = 10
MAX_TIMEOUT = 900
PROVIDER_NAME = "multimodal"

TEXT_SUFFIXES = {"md", "txt", "markdown"}
BINARY_SUFFIXES = {"pdf", "docx"}


class AiUnavailable(RuntimeError):
    """未配置多模态接口。"""


class AiRequestFailed(RuntimeError):
    """接口调用或返回格式异常。"""


def _read_timeout() -> int:
    raw = os.environ.get("GEOBANK_AI_TIMEOUT", "").strip()
    if not raw:
        return DEFAULT_TIMEOUT
    try:
        value = int(raw)
    except ValueError:
        log.warning("GEOBANK_AI_TIMEOUT 不是整数，已回退默认值；请检查配置")
        return DEFAULT_TIMEOUT
    if not MIN_TIMEOUT <= value <= MAX_TIMEOUT:
        log.warning("GEOBANK_AI_TIMEOUT 超出 %s-%s 秒范围，已回退默认值", MIN_TIMEOUT, MAX_TIMEOUT)
        return DEFAULT_TIMEOUT
    return value


def config() -> dict:
    return {
        "base_url": os.environ.get("GEOBANK_AI_BASE_URL", "").strip(),
        "api_key": os.environ.get("GEOBANK_AI_API_KEY", "").strip(),
        "model": os.environ.get("GEOBANK_AI_MODEL", "").strip(),
        "timeout": _read_timeout(),
    }


def is_configured() -> bool:
    values = config()
    return bool(values["base_url"] and values["api_key"] and values["model"])


def status() -> dict:
    values = config()
    ready = bool(values["base_url"] and values["api_key"] and values["model"])
    return {
        "configured": ready,
        "provider": PROVIDER_NAME,
        "model": values["model"] or None,
        "base_url": values["base_url"] or None,
        "timeout": values["timeout"],
        "hint": None
        if ready
        else "需要设置 GEOBANK_AI_BASE_URL / GEOBANK_AI_API_KEY / GEOBANK_AI_MODEL",
    }


def _knowledge_catalog() -> str:
    paths = [node.path_text for node in catalog.nodes.values() if node.is_leaf]
    return "；".join(sorted(paths))


def _system_prompt() -> str:
    return (
        "你是地理题库录入助手。把用户提供的材料拆成一道道地理题目，"
        "只输出一个 JSON 数组，不要任何解释、不要 Markdown 代码块。\n"
        "每个对象字段：\n"
        "- content：题干（Markdown，公式用 $...$），必须来自材料原文，不要改写数值与问法\n"
        "- options：选择题必填，形如 [{\"label\":\"A\",\"content\":\"...\"}]；非选择题省略\n"
        "- answer：必填；材料没给答案时写 \"原始材料未给出答案\"，不要编造\n"
        "- analysis：解析，材料有则摘录，没有可省略\n"
        "- difficulty：整数 1-5（1 极易，5 极难）\n"
        "- question_type：单项选择 / 综合题 之一（多选、填空、简答、材料分析、读图题均归为综合题）\n"
        "- knowledge_points：知识点路径数组，每条形如 [\"自然地理\",\"地球上的大气\",\"大气的受热过程\"]，"
        "必须从下面的词表里选，1-3 条\n"
        "- source_ref：材料中的题号或出处，如 \"第12题\"\n"
        "- region / year：材料能看出来源地区与年份时填写，如 \"江苏\" / 2025；看不出就省略，不要编造\n"
        "- group：如果一段材料下有多道独立小题，每道小题都带 group 对象："
        "{\"ref\":\"g1\",\"material\":\"材料原文\",\"images\":[...]}；content 只写小题题干，"
        "同组题目用同一个 ref。没有共用材料时省略 group。\n"
        "不要输出 id、status、created_at 等字段。若材料中没有题目，输出 []。\n\n"
        f"知识点词表（用 / 分隔层级）：{_knowledge_catalog()}"
    )


def build_messages(data: bytes, filename: str, media_type: str) -> list[dict]:
    """把材料原样交给模型：图片/PDF/Word 用 data URL，纯文本直接放正文。"""
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if media_type.startswith("text/") or suffix in TEXT_SUFFIXES:
        text = data.decode("utf-8", errors="replace")[:24000]
        user_content = [{"type": "text", "text": f"请解析下面的材料中的地理题目：\n\n{text}"}]
    elif media_type.startswith("image/") or suffix in BINARY_SUFFIXES or "pdf" in media_type or "wordprocessingml" in media_type:
        mime = media_type or ("application/pdf" if suffix == "pdf" else "application/octet-stream")
        data_url = f"data:{mime};base64,{base64.b64encode(data).decode()}"
        note = "请解析附件中的地理题目。"
        if suffix == "pdf" or "pdf" in mime:
            note += " 如果附件是 PDF，请逐页识别题目。"
        elif suffix == "docx" or "wordprocessingml" in mime:
            note += " 如果附件是 Word，请识别其中的文字与图片。"
        user_content = [
            {"type": "text", "text": note},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]
    else:
        raise AiRequestFailed(f"不支持的材料类型：{media_type or filename}")
    return [
        {"role": "system", "content": _system_prompt()},
        {"role": "user", "content": user_content},
    ]


def chat(messages: list[dict]) -> str:
    """通用文本/多模态请求；导入拆题与学情 AI 诊断共用。"""
    values = config()
    if not is_configured():
        raise AiUnavailable(
            "多模态接口未配置：请设置 GEOBANK_AI_BASE_URL / GEOBANK_AI_API_KEY / GEOBANK_AI_MODEL"
        )
    url = values["base_url"].rstrip("/") + "/chat/completions"
    payload = {
        "model": values["model"],
        "messages": messages,
        "temperature": 0.1,
        "stream": False,
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {values['api_key']}",
        },
    )
    # 只对连接阶段失败重试：HTTP 错误说明请求已送达且可能已计费，不能盲目重发 POST。
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=values["timeout"]) as response:
                body = json.loads(response.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            request_id = (exc.headers.get("x-request-id") if exc.headers else "") or ""
            raise AiRequestFailed(
                f"多模态接口返回 {exc.code}" + (f"（request_id={request_id[:40]}）" if request_id else "")
            ) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 2:
                raise AiRequestFailed(f"多模态接口不可达：{exc}") from exc
            time.sleep(0.5 * (2**attempt))
    try:
        return body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise AiRequestFailed(f"多模态接口返回格式异常：{str(body)[:300]}")


def _parse_payload(raw: str) -> list[dict]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    candidates = [text]
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(data, dict):
            for key in ("questions", "items", "data"):
                if isinstance(data.get(key), list):
                    return [item for item in data[key] if isinstance(item, dict)]
            return [data]
    raise AiRequestFailed("模型返回不是合法 JSON，无法拆题")


def _leaf_path_by_name(name: str) -> list[str] | None:
    for node in catalog.nodes.values():
        if node.is_leaf and (node.name == name or name in (node.aliases or [])):
            return node.path
    return None


def normalize(record: dict) -> tuple[dict | None, list[str]]:
    """清洗模型输出：丢弃服务端字段、修正知识点路径、补齐默认值。"""
    warnings: list[str] = []
    cleaned = {key: value for key, value in record.items() if key not in FORBIDDEN_FIELDS}
    cleaned["schema_version"] = CONTRACT_VERSION
    cleaned.setdefault("source", "批量导入")

    group = cleaned.get("group")
    if isinstance(group, dict) and str(group.get("material") or "").strip():
        cleaned["group"] = {
            key: group[key]
            for key in ("ref", "material", "images")
            if key in group and group[key] not in (None, "", [])
        }
    else:
        cleaned.pop("group", None)

    points = []
    for raw_path in cleaned.get("knowledge_points") or []:
        if isinstance(raw_path, str):
            raw_path = [part.strip() for part in re.split(r"[/>]", raw_path) if part.strip()]
        if not isinstance(raw_path, list) or not raw_path:
            continue
        path = [str(part).strip() for part in raw_path]
        if catalog.code_for_path(path):
            points.append(path)
            continue
        fallback = _leaf_path_by_name(path[-1])
        if fallback:
            points.append(fallback)
            warnings.append(f"知识点「{'/'.join(path)}」不在词表，按叶子名改为「{'/'.join(fallback)}」")
        else:
            warnings.append(f"知识点「{'/'.join(path)}」不在词表，已忽略")
    if not points:
        return None, warnings + ["没有可用知识点路径，已跳过该题"]
    cleaned["knowledge_points"] = points[:3]

    if not str(cleaned.get("content") or "").strip():
        return None, warnings + ["题干为空，已跳过该题"]
    if not str(cleaned.get("answer") or "").strip():
        cleaned["answer"] = "原始材料未给出答案"
        warnings.append("答案缺失，已填入占位说明")
    try:
        difficulty = int(cleaned.get("difficulty") or 3)
    except (TypeError, ValueError):
        difficulty = 3
    cleaned["difficulty"] = max(1, min(5, difficulty))
    if cleaned.get("question_type") not in QUESTION_TYPES:
        warnings.append(f"题型「{cleaned.get('question_type')}」不合法，按材料是否带选项推断")
        cleaned["question_type"] = "单项选择" if cleaned.get("options") else "综合题"
    return cleaned, warnings


def extract(data: bytes, filename: str, media_type: str) -> dict:
    """返回 {provider, records, warnings}；records 已归一化但未入库。"""
    if not is_configured():
        raise AiUnavailable(
            "多模态接口未配置：请设置 GEOBANK_AI_BASE_URL / GEOBANK_AI_API_KEY / GEOBANK_AI_MODEL"
        )
    raw = chat(build_messages(data, filename, media_type))
    records: list[dict] = []
    warnings: list[str] = []
    for index, item in enumerate(_parse_payload(raw), start=1):
        cleaned, item_warnings = normalize(item)
        warnings.extend(f"第 {index} 题：{message}" for message in item_warnings)
        if cleaned:
            records.append(cleaned)
    return {"provider": PROVIDER_NAME, "records": records, "warnings": warnings}
