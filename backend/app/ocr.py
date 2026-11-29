"""自动导入（方式 A）：图片 / PDF / Word → 多模态模型 → QuestionInput。

可插拔解析器：
  openai  OpenAI 兼容的 chat/completions（DeepSeek、Qwen-VL、GPT 等均可），Key 走环境变量
  mock    离线占位解析器，只用于验证管线，不产生真实题目内容

配置（环境变量）：
  GEOBANK_OCR_PROVIDER   auto | openai | mock，默认 auto
  GEOBANK_OCR_BASE_URL   如 https://dashscope.aliyuncs.com/compatible-mode/v1
  GEOBANK_OCR_API_KEY
  GEOBANK_OCR_MODEL      如 qwen-vl-max
  GEOBANK_OCR_TIMEOUT    默认 120 秒
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import urllib.error
import urllib.request

from .catalog import catalog

QUESTION_TYPES = ["单选", "多选", "填空", "简答", "材料分析", "读图题"]
FORBIDDEN_FIELDS = {"id", "status", "created_at", "updated_at", "content_hash"}


class ProviderUnavailable(RuntimeError):
    pass


class ExtractionFailed(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# 素材 → 文本 / 图片
# --------------------------------------------------------------------------- #
def extract_text(data: bytes, filename: str, media_type: str) -> str | None:
    """PDF / DOCX / 纯文本抽取；图片返回 None（交给多模态看图）。"""
    suffix = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
    if media_type == "application/pdf" or suffix == "pdf":
        try:
            import pymupdf
        except ImportError as exc:  # pragma: no cover - 依赖缺失时给出可读提示
            raise ExtractionFailed(f"缺少 pymupdf，无法解析 PDF：{exc}")
        try:
            with pymupdf.open(stream=data, filetype="pdf") as document:
                pages = [page.get_text().strip() for page in document]
        except Exception as exc:  # noqa: BLE001
            raise ExtractionFailed(f"PDF 解析失败：{exc}")
        text = "\n\n".join(page for page in pages if page)
        if not text.strip():
            raise ExtractionFailed("PDF 没有可提取的文字（可能是扫描件），请改用图片上传走多模态识别")
        return text

    if suffix == "docx" or media_type.endswith("wordprocessingml.document"):
        try:
            import docx
        except ImportError as exc:  # pragma: no cover
            raise ExtractionFailed(f"缺少 python-docx，无法解析 Word：{exc}")
        try:
            document = docx.Document(io.BytesIO(data))
        except Exception as exc:  # noqa: BLE001
            raise ExtractionFailed(f"Word 解析失败：{exc}")
        blocks = [paragraph.text.strip() for paragraph in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                blocks.append(" | ".join(cell for cell in cells if cell))
        text = "\n".join(block for block in blocks if block)
        if not text.strip():
            raise ExtractionFailed("Word 文档没有可提取的文字")
        return text

    if media_type.startswith("text/") or suffix in {"md", "txt", "markdown"}:
        return data.decode("utf-8", errors="replace")
    return None


# --------------------------------------------------------------------------- #
# Prompt
# --------------------------------------------------------------------------- #
def _knowledge_catalog() -> str:
    paths = []
    for node in catalog.nodes.values():
        if node.is_leaf:
            paths.append(node.path_text)
    return "；".join(sorted(paths))


def build_messages(text: str | None, image_data_url: str | None) -> list[dict]:
    system = (
        "你是地理题库录入助手。把用户提供的材料拆成一道道地理题目，"
        "只输出一个 JSON 数组，不要任何解释、不要 Markdown 代码块。\n"
        "每个对象字段：\n"
        "- content：题干（Markdown，公式用 $...$），必须来自材料原文，不要改写数值与问法\n"
        "- options：选择题必填，形如 [{\"label\":\"A\",\"content\":\"...\"}]；非选择题省略\n"
        "- answer：必填；材料没给答案时写 \"原始材料未给出答案\"，不要编造\n"
        "- analysis：解析，材料有则摘录，没有可省略\n"
        "- difficulty：整数 1-5（1 极易，5 极难）\n"
        "- question_type：单选 / 多选 / 填空 / 简答 / 材料分析 / 读图题 之一\n"
        "- knowledge_points：知识点路径数组，每条形如 [\"自然地理\",\"地球上的大气\",\"大气的受热过程\"]，"
        "必须从下面的词表里选，1-3 条\n"
        "- source_ref：材料中的题号或出处，如 \"第12题\"\n"
        "不要输出 id、status、created_at 等字段。若材料中没有题目，输出 []。\n\n"
        f"知识点词表（用 / 分隔层级）：{_knowledge_catalog()}"
    )
    if image_data_url:
        user_content = [
            {"type": "text", "text": "请解析这张图片中的地理题目。"},
            {"type": "image_url", "image_url": {"url": image_data_url}},
        ]
    else:
        excerpt = (text or "").strip()[:24000]
        user_content = [
            {"type": "text", "text": f"请解析下面的材料中的地理题目：\n\n{excerpt}"},
        ]
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user_content},
    ]


# --------------------------------------------------------------------------- #
# Provider
# --------------------------------------------------------------------------- #
def _config() -> dict:
    return {
        "provider": os.environ.get("GEOBANK_OCR_PROVIDER", "auto").strip().lower() or "auto",
        "base_url": os.environ.get("GEOBANK_OCR_BASE_URL", "").strip(),
        "api_key": os.environ.get("GEOBANK_OCR_API_KEY", "").strip(),
        "model": os.environ.get("GEOBANK_OCR_MODEL", "").strip(),
        "timeout": int(os.environ.get("GEOBANK_OCR_TIMEOUT", "120") or 120),
    }


def providers_info() -> list[dict]:
    config = _config()
    openai_ready = bool(config["base_url"] and config["api_key"] and config["model"])
    return [
        {
            "name": "openai",
            "label": "OpenAI 兼容多模态接口",
            "available": openai_ready,
            "model": config["model"] or None,
            "base_url": config["base_url"] or None,
            "hint": None
            if openai_ready
            else "需要设置 GEOBANK_OCR_BASE_URL / GEOBANK_OCR_API_KEY / GEOBANK_OCR_MODEL",
        },
        {
            "name": "mock",
            "label": "离线占位解析（仅验证管线，不产生真实题目）",
            "available": True,
            "model": None,
            "base_url": None,
            "hint": "显式指定 provider=mock 时使用",
        },
    ]


def resolve_provider(requested: str = "") -> str:
    config = _config()
    name = (requested or config["provider"] or "auto").strip().lower()
    if name == "auto":
        return "openai" if (config["base_url"] and config["api_key"] and config["model"]) else ""
    if name == "mock":
        return "mock"
    if name == "openai":
        if not (config["base_url"] and config["api_key"] and config["model"]):
            raise ProviderUnavailable(
                "多模态接口未配置：请设置 GEOBANK_OCR_BASE_URL / GEOBANK_OCR_API_KEY / GEOBANK_OCR_MODEL"
            )
        return "openai"
    raise ProviderUnavailable(f"未知的解析器：{name}")


def _call_openai(messages: list[dict], config: dict) -> str:
    url = config["base_url"].rstrip("/") + "/chat/completions"
    payload = {
        "model": config["model"],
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
            "Authorization": f"Bearer {config['api_key']}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=config["timeout"]) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise ExtractionFailed(f"解析服务返回 {exc.code}：{detail}")
    except urllib.error.URLError as exc:
        raise ExtractionFailed(f"解析服务不可达：{exc.reason}")
    try:
        return body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ExtractionFailed(f"解析服务返回格式异常：{str(body)[:300]}")


def _mock_payload(filename: str) -> list[dict]:
    """占位解析结果：结构与真实解析一致，内容明确标注为模拟。"""
    title = filename.rsplit(".", 1)[0] if filename else "上传材料"
    return [
        {
            "content": f"（模拟解析）根据材料「{title}」判断，下列地理现象主要由内力作用形成的是（  ）",
            "options": [
                {"label": "A", "content": "火山喷发"},
                {"label": "B", "content": "流水侵蚀"},
                {"label": "C", "content": "风力搬运"},
                {"label": "D", "content": "冰川堆积"},
            ],
            "answer": "A",
            "analysis": "火山喷发是岩浆活动的直接表现，属于内力作用；其余为外力作用。",
            "difficulty": 2,
            "question_type": "单选",
            "knowledge_points": [["自然地理", "地貌", "内力作用与地表形态"]],
            "source_ref": "模拟解析（仅用于验证管线）",
        }
    ]


# --------------------------------------------------------------------------- #
# 结果解析与归一化
# --------------------------------------------------------------------------- #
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
    raise ExtractionFailed("解析结果不是合法 JSON，无法拆题")


def _leaf_path_by_name(name: str) -> list[str] | None:
    for node in catalog.nodes.values():
        if node.is_leaf and (node.name == name or name in (node.aliases or [])):
            return node.path
    return None


def normalize(record: dict) -> tuple[dict | None, list[str]]:
    """清洗模型输出：丢弃服务端字段、修正知识点路径、补齐默认值。"""
    warnings: list[str] = []
    cleaned = {key: value for key, value in record.items() if key not in FORBIDDEN_FIELDS}
    cleaned["schema_version"] = "1.0.0"
    cleaned.setdefault("source", "批量导入")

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
        cleaned["question_type"] = "单选" if cleaned.get("options") else "简答"
    return cleaned, warnings


def extract(data: bytes, filename: str, media_type: str, provider: str = "") -> dict:
    """返回 {provider, records, warnings}；records 已归一化但未入库。"""
    chosen = resolve_provider(provider)
    if not chosen:
        raise ProviderUnavailable(
            "没有可用的解析器：请配置 GEOBANK_OCR_* 环境变量，或显式使用 provider=mock 验证管线"
        )

    text = extract_text(data, filename, media_type)
    image_url = None
    if text is None:
        if not media_type.startswith("image/"):
            raise ExtractionFailed(f"不支持的材料类型：{media_type or filename}")
        image_url = f"data:{media_type};base64,{base64.b64encode(data).decode()}"

    if chosen == "mock":
        payload = _mock_payload(filename)
    else:
        config = _config()
        raw = _call_openai(build_messages(text, image_url), config)
        payload = _parse_payload(raw)

    records: list[dict] = []
    warnings: list[str] = []
    for index, item in enumerate(payload, start=1):
        cleaned, item_warnings = normalize(item)
        warnings.extend(f"第 {index} 题：{message}" for message in item_warnings)
        if cleaned:
            records.append(cleaned)
    return {"provider": chosen, "records": records, "warnings": warnings}
