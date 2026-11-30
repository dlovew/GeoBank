"""技能包：把 skill/ 打包成可直接交给 Agent 的 zip，并生成可粘贴的单文件指令。

「格式化导入」不经过服务端 AI：用户在 WorkBuddy / 豆包 / Claude 等 Agent 里加载本技能，
让 Agent 把 Word / PDF 试卷整理成 JSON Lines，再回到 GeoBank 校验导入。
因此这里只做两件事：把技能文件原样打包、把技能正文与本机知识点词表拼成一段可粘贴的指令。
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

from .config import CONTRACT_VERSION, resolve_catalog_dir, resolve_project_file

PACK_NAME = "geobank-geo-import"
README_NAME = "README.txt"

README = """GeoBank 试卷导入技能包（contract {version}）

1. 把 geobank-geo-import 整个文件夹放进 Agent 的技能目录；
   不支持技能目录时，把 SKILL.md 正文粘贴到对话开头即可。
2. 把 Word / PDF 试卷交给 Agent，要求按 SKILL.md 产出：
       geobank-<主题>-<日期>.zip
       ├─ questions.jsonl
       └─ images/...
   同一段材料下的多道小题必须归入 group（材料与材料图只存一份）。
3. 若环境有 Python 3.10+，Agent 或用户本地执行打包（内含校验）：
       pip install "jsonschema>=4.18"
       python pack.py questions.jsonl -o geobank-主题-日期.zip
4. 回到 GeoBank「试卷导入」上传该 zip；导入后为 draft，需审核。

文件说明：
  SKILL.md       技能说明与输出契约（先读这个，含材料组判定规则）
  schema.json    题目 JSON Schema，与 GeoBank 后端共用同一份
  knowledge.json 本机知识点词表，打标签与校验共用
  validate.py    本地校验脚本（结构 + 语义 + 知识点 + 内容去重 + 组一致性）
  pack.py        把 questions.jsonl 与 images/ 打成可导入 zip（先校验）
  examples/      合格样例（含材料组）与不合格样例
"""

_FRONTMATTER = re.compile(r"\A---\s*\n.*?\n---\s*\n", re.S)


class SkillPackError(RuntimeError):
    pass


def skill_dir() -> Path:
    return resolve_project_file("skill")


def _knowledge_source() -> Path:
    return resolve_catalog_dir() / "knowledge" / "geography.json"


def _files() -> list[tuple[str, Path]]:
    """技能包内相对路径 → 源文件。validate.py 会优先读取同目录的 schema.json 与 knowledge.json。"""
    base = skill_dir()
    files = [
        ("SKILL.md", base / "SKILL.md"),
        ("schema.json", base / "schema.json"),
        ("knowledge.json", _knowledge_source()),
        ("validate.py", base / "validate.py"),
        ("pack.py", base / "pack.py"),
        ("examples/example-questions.jsonl", base / "examples" / "example-questions.jsonl"),
        ("examples/invalid-examples.jsonl", base / "examples" / "invalid-examples.jsonl"),
    ]
    for _, path in files:
        if not path.is_file():
            raise SkillPackError(f"技能包缺少文件：{path}")
    return files


def knowledge_paths() -> list[str]:
    """知识点词表里的全部路径（含中间层级），供指令附录与文件清单使用。"""
    try:
        tree = json.loads(_knowledge_source().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []

    paths: list[str] = []

    def walk(nodes, trail):
        for node in nodes or []:
            current = [*trail, str(node.get("name", "")).strip()]
            if current[-1]:
                paths.append("/".join(current))
            walk(node.get("children") or [], current)

    walk(tree.get("nodes"), [])
    return paths


def build_prompt() -> str:
    """一段可直接粘贴给任意 Agent 的指令：技能正文 + 本机知识点词表。"""
    body = ""
    for name, path in _files():
        if name == "SKILL.md":
            body = _FRONTMATTER.sub("", path.read_text(encoding="utf-8")).strip()
            break
    if not body:
        raise SkillPackError("skill/SKILL.md 为空")

    paths = knowledge_paths()
    if not paths:
        return body
    appendix = [
        "",
        "---",
        "",
        "## 附录 · 本机知识点词表",
        "",
        "题目 `knowledge_points` 优先从下面的路径里选（可只用上级路径；1–3 条，每条 1–4 级）：",
        "",
        "\n".join(f"- {path}" for path in paths),
    ]
    return body + "\n" + "\n".join(appendix)


def describe() -> dict:
    files = _files()
    return {
        "name": PACK_NAME,
        "contract_version": CONTRACT_VERSION,
        "files": [
            {"name": f"{PACK_NAME}/{name}", "bytes": path.stat().st_size} for name, path in files
        ],
        "knowledge_points": len(knowledge_paths()),
        "prompt": build_prompt(),
    }


def build_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, path in _files():
            archive.write(path, f"{PACK_NAME}/{name}")
        archive.writestr(f"{PACK_NAME}/{README_NAME}", README.format(version=CONTRACT_VERSION))
    return buffer.getvalue()
