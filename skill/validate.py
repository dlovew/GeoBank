#!/usr/bin/env python3
"""GeoBank 题目契约校验器（contract v1.0.0）。

用于本地 skill 输出自检，也可在服务端导入前复用同一套规则：

    python skill/validate.py skill/examples/example-questions.jsonl
    python skill/validate.py out.jsonl --mode import --json
    python skill/validate.py record.json --mode record --show-hash

校验分两层：
    1. JSON Schema 结构校验（schemas/question.schema.json）；
    2. JSON Schema 表达不了的语义校验（答案与选项是否对齐、选项字母是否重复、读图题配图是否齐全等）。

依赖：jsonschema >= 4.18（pip install "jsonschema>=4.18"）。

退出码：0 通过（可能带 warning），1 存在 error，2 参数或环境错误。
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import sys
from pathlib import Path

CONTRACT_VERSION = "1.1.0"
SKILL_DIR = Path(__file__).resolve().parent
# 便携模式：优先找 skill 同级的 schema.json（适合独立分发给 Agent）；
# 仓库内运行时退回到 ../schemas/question.schema.json。
_SCHEMA_CANDIDATES = [
    SKILL_DIR / "schema.json",
    SKILL_DIR.parent / "schemas" / "question.schema.json",
]
DEFAULT_SCHEMA_PATH = next((p for p in _SCHEMA_CANDIDATES if p.is_file()), _SCHEMA_CANDIDATES[-1])
# 知识点词表同理：技能包内自带 knowledge.json，仓库内运行时回退到 data/knowledge。
_KNOWLEDGE_CANDIDATES = [
    SKILL_DIR / "knowledge.json",
    SKILL_DIR.parent / "data" / "knowledge" / "geography.json",
]
DEFAULT_KNOWLEDGE_PATH = next(
    (p for p in _KNOWLEDGE_CANDIDATES if p.is_file()), _KNOWLEDGE_CANDIDATES[-1]
)

CHOICE_TYPES = {"单项选择"}
MAP_LIKE_ROLES = {"地图", "示意图", "图表"}
PLACEHOLDER_ANSWERS = {"略", "见解析", "略见解析", "同上", "无"}
ANSWER_SEPARATOR = re.compile(r"[\s,，、;；/]+")


class ContractError(Exception):
    """输入文件或 schema 本身不可用，属于环境/格式错误而非内容校验失败。"""


# --------------------------------------------------------------------------- #
# 契约加载
# --------------------------------------------------------------------------- #
def load_schema(path: Path) -> tuple[dict, str]:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ContractError(f"找不到 schema 文件：{path}")
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ContractError(f"schema 文件不是合法 JSON：{path}（{exc.msg}，行 {exc.lineno}）")
    if "$defs" not in document:
        raise ContractError(f"schema 缺少 $defs：{path}")
    # 与 /api/health 的 schema.sha256 保持一致：对同一文件取原始文本哈希
    return document, hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_validator(document: dict, mode: str):
    from jsonschema import Draft202012Validator

    target = "QuestionInput" if mode == "import" else "QuestionRecord"
    if target not in document["$defs"]:
        raise ContractError(f"schema 缺少 $defs.{target}")
    root = {
        "$schema": document.get("$schema", "https://json-schema.org/draft/2020-12/schema"),
        "$defs": document["$defs"],
        "$ref": f"#/$defs/{target}",
    }
    Draft202012Validator.check_schema(root)
    return Draft202012Validator(root)


# --------------------------------------------------------------------------- #
# 记录读取
# --------------------------------------------------------------------------- #
def read_records(path: Path):
    """返回 [(行号, 对象)]。.json 支持数组或单个对象，其余按 JSON Lines 逐行读取。"""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise ContractError(f"找不到文件：{path}")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ContractError(f"{path} 不是 UTF-8 编码：{exc}")

    if not text.strip():
        return []

    if path.suffix.lower() == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ContractError(f"{path} 不是合法 JSON：{exc.msg}（行 {exc.lineno} 列 {exc.colno}）")
        if isinstance(data, list):
            return [(index + 1, item) for index, item in enumerate(data)]
        if isinstance(data, dict):
            return [(1, data)]
        raise ContractError(f"{path} 顶层必须是对象或对象数组")

    records = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ContractError(f"{path}:{lineno} 不是合法 JSON：{exc.msg}")
        if not isinstance(item, dict):
            raise ContractError(f"{path}:{lineno} 每行必须是单个 JSON 对象（JSON Lines 不允许数组）")
        records.append((lineno, item))
    return records


# --------------------------------------------------------------------------- #
# 内容哈希（服务端阶段 2 去重必须复用同一实现）
# --------------------------------------------------------------------------- #
def normalize_text(value: str) -> str:
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def content_hash(record: dict) -> str:
    """对题干、选项、答案做确定性哈希，忽略空白差异与选项书写顺序，忽略图像。

    算法冻结：
        payload = {"content": n(content),
                   "options": sorted([{"label", "content": n(...)}], key=label),
                   "answer": n(answer)}
        sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    """
    options = record.get("options") or []
    normalized_options = sorted(
        (
            {
                "label": str(opt.get("label", "")),
                "content": normalize_text(opt.get("content", "")),
            }
            for opt in options
            if isinstance(opt, dict)
        ),
        key=lambda item: item["label"],
    )
    payload = {
        "content": normalize_text(record.get("content", "")),
        "options": normalized_options,
        "answer": normalize_text(record.get("answer", "")),
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# 语义校验
# --------------------------------------------------------------------------- #
def answer_letters(answer: str) -> str:
    return ANSWER_SEPARATOR.sub("", str(answer)).upper()


def load_knowledge_index(path: Path) -> dict | None:
    """把知识点树摊平成 {路径文本: code} 与叶子名称表，用于校验题目标签。"""
    try:
        tree = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except json.JSONDecodeError as exc:
        raise ContractError(f"知识点词表不是合法 JSON：{path}（{exc.msg}）")

    paths: dict[str, str] = {}
    leaves: dict[str, str] = {}

    def walk(nodes, trail):
        for node in nodes or []:
            current = [*trail, str(node.get("name", ""))]
            key = "/".join(current)
            paths[key] = str(node.get("code", ""))
            children = node.get("children") or []
            if not children:
                leaves[current[-1]] = str(node.get("code", ""))
            walk(children, current)

    walk(tree.get("nodes"), [])
    return {"path": str(path), "paths": paths, "leaves": leaves}


def check_knowledge(points, index: dict) -> list[tuple[str, str]]:
    warnings: list[tuple[str, str]] = []
    for position, point in enumerate(points or []):
        if not isinstance(point, list):
            continue
        key = "/".join(str(part).strip() for part in point)
        if key in index["paths"]:
            continue
        leaf = str(point[-1]).strip() if point else ""
        suggestion = ""
        close = difflib.get_close_matches(leaf, index["leaves"].keys(), n=1, cutoff=0.6)
        if close:
            suggestion = f"，是否想用 {index['leaves'][close[0]]}（{close[0]}）"
        warnings.append(
            (
                f"/knowledge_points/{position}",
                f"知识点路径「{key}」不在词表中{suggestion}。新词请先加入 data/knowledge 词表再打标签",
            )
        )
    return warnings


def iter_images(record: dict):
    images = record.get("images")
    return images if isinstance(images, list) else []


def check_semantics(
    record: dict,
    mode: str,
    base_dir: Path | None,
    check_files: bool,
    knowledge: dict | None = None,
):
    errors: list[tuple[str, str]] = []
    warnings: list[tuple[str, str]] = []

    qtype = record.get("question_type")
    options = record.get("options") if isinstance(record.get("options"), list) else []
    images = iter_images(record)
    answer = str(record.get("answer", ""))
    labels = [str(opt.get("label", "")) for opt in options if isinstance(opt, dict)]

    if labels:
        if len(set(labels)) != len(labels):
            errors.append(("/options", f"选项字母重复：{labels}"))
        elif labels != sorted(labels):
            warnings.append(("/options", f"选项未按字母顺序排列：{labels}，前端按数组顺序展示"))

    if qtype in CHOICE_TYPES and labels:
        letters = answer_letters(answer)
        if not letters:
            errors.append(("/answer", "选择题答案为空"))
        elif not set(letters) <= set(labels):
            errors.append(("/answer", f"答案 {answer!r} 不在选项 {labels} 中"))
        elif qtype == "单项选择" and len(letters) != 1:
            errors.append(("/answer", f"单项选择答案必须是单个选项字母，当前 {answer!r}"))

    for index, image in enumerate(images):
        if not isinstance(image, dict):
            continue
        if image.get("role") == "地图" and not image.get("spatial_meta"):
            warnings.append(
                (f"/images/{index}", "地图类图像未填写 spatial_meta，按区域/方位检索会退化")
            )
        relative = image.get("file")
        if check_files and isinstance(relative, str) and relative:
            target = (base_dir or Path(".")) / relative
            if not target.is_file():
                errors.append((f"/images/{index}/file", f"导入包内找不到图像文件：{target}"))

    group = record.get("group")
    if isinstance(group, dict):
        if not normalize_text(group.get("material") or ""):
            errors.append(("/group/material", "材料组缺少材料正文"))
        group_images = group.get("images") if isinstance(group.get("images"), list) else []
        for index, image in enumerate(group_images):
            if not isinstance(image, dict):
                continue
            if image.get("role") == "地图" and not image.get("spatial_meta"):
                warnings.append(
                    (f"/group/images/{index}", "材料图是地图但未填写 spatial_meta，按区域/方位检索会退化")
                )
            relative = image.get("file")
            if check_files and isinstance(relative, str) and relative:
                target = (base_dir or Path(".")) / relative
                if not target.is_file():
                    errors.append(
                        (f"/group/images/{index}/file", f"导入包内找不到材料图：{target}")
                    )

    difficulty = record.get("difficulty")
    if isinstance(difficulty, int) and difficulty >= 4 and not str(record.get("analysis") or "").strip():
        warnings.append(("/analysis", "难度≥4 但未提供解析，审核阶段大概率退回"))

    if mode == "import" and not record.get("source"):
        warnings.append(("/source", "未填写 source，服务端会按导入通道补默认来源"))

    if knowledge is not None:
        warnings.extend(check_knowledge(record.get("knowledge_points"), knowledge))

    if normalize_text(answer) in PLACEHOLDER_ANSWERS:
        warnings.append(("/answer", f"答案为占位文本 {answer!r}，应写明确说明而不是占位词"))

    return errors, warnings


def format_pointer(error) -> str:
    parts = [str(item) for item in error.absolute_path]
    return "/" + "/".join(parts) if parts else "/"


def check_group_batch(records) -> list[tuple[int, str, str, str]]:
    """跨记录的组一致性：同组材料一致、题目连续、组内至少 2 题。

    records: [(行号, 记录)]；返回 [(行号, 指针, 说明, level)]。
    """
    found: dict[str, list[tuple[int, str]]] = {}
    for lineno, record in records:
        group = record.get("group")
        if not isinstance(group, dict):
            continue
        material = normalize_text(group.get("material") or "")
        ref = str(group.get("ref") or "").strip()
        if not ref:
            ref = "材料:" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]
        found.setdefault(ref, []).append((lineno, material))

    issues: list[tuple[int, str, str, str]] = []
    for ref, items in found.items():
        materials = {material for _, material in items}
        if len(materials) > 1:
            lines = "、".join(str(lineno) for lineno, _ in items)
            issues.append((items[0][0], "/group", f"同一材料组 {ref} 的材料文本不一致（第 {lines} 行）", "error"))
        lines = [lineno for lineno, _ in items]
        if len(lines) == 1:
            issues.append(
                (lines[0], "/group", f"材料组 {ref} 只有 1 道题，建议把材料并入题干并删除 group", "warn")
            )
        elif lines != list(range(lines[0], lines[0] + len(lines))):
            text = "、".join(str(lineno) for lineno in lines)
            issues.append((lines[0], "/group", f"材料组 {ref} 的题目不连续（第 {text} 行）", "error"))
    return issues


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="validate.py",
        description="校验 GeoBank 题目文件是否符合契约 v1.0.0",
    )
    parser.add_argument("files", nargs="+", help="待校验的 .jsonl / .json 文件")
    parser.add_argument(
        "--mode",
        choices=["import", "record"],
        default="import",
        help="import=客户端导入记录（默认，不含 id/status 等服务端字段）；record=服务端完整记录",
    )
    parser.add_argument("--schema", default=str(DEFAULT_SCHEMA_PATH), help="schema 文件路径")
    parser.add_argument(
        "--knowledge-tree",
        default="",
        help="知识点词表路径（默认使用技能包内 knowledge.json 或仓库 data/knowledge/geography.json，存在即启用）",
    )
    parser.add_argument("--no-knowledge", action="store_true", help="跳过知识点词表校验")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON 报告")
    parser.add_argument("--strict", action="store_true", help="把 warning 也视为失败")
    parser.add_argument("--check-files", action="store_true", help="校验 images[].file 指向的文件是否存在")
    parser.add_argument("--show-hash", action="store_true", help="人类可读输出中附带 content_hash")
    parser.add_argument("--quiet", action="store_true", help="只输出问题与总结")
    return parser.parse_args(argv)


def main(argv) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    args = parse_args(argv)

    try:
        document, digest = load_schema(Path(args.schema))
        validator = build_validator(document, args.mode)
        if args.no_knowledge:
            knowledge_index = None
        elif args.knowledge_tree:
            knowledge_index = load_knowledge_index(Path(args.knowledge_tree))
            if knowledge_index is None:
                raise ContractError(f"找不到知识点词表：{args.knowledge_tree}")
        else:
            knowledge_index = load_knowledge_index(DEFAULT_KNOWLEDGE_PATH)
    except ContractError as exc:
        print(f"[fatal] {exc}", file=sys.stderr)
        return 2
    except ImportError:
        print(
            "[fatal] 缺少依赖 jsonschema，请先安装：pip install \"jsonschema>=4.18\"",
            file=sys.stderr,
        )
        return 2
    except Exception as exc:  # schema 自检失败
        print(f"[fatal] schema 不可用：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    issues: list[dict] = []
    file_reports: list[dict] = []
    record_reports: list[dict] = []
    seen: dict[str, str] = {}
    batch_by_file: dict[str, list[tuple[int, dict]]] = {}

    for pattern in args.files:
        path = Path(pattern)
        try:
            records = read_records(path)
        except ContractError as exc:
            print(f"[fatal] {exc}", file=sys.stderr)
            return 2

        file_errors = 0
        file_warnings = 0

        for lineno, record in records:
            location = f"{path}:{lineno}"
            ref = record.get("client_ref") or record.get("id") or ""
            label = f"{path.as_posix()}:{lineno}" + (f" ({ref})" if ref else "")

            for error in sorted(validator.iter_errors(record), key=lambda e: list(e.absolute_path)):
                issues.append(
                    {
                        "file": path.as_posix(),
                        "line": lineno,
                        "level": "error",
                        "pointer": format_pointer(error),
                        "message": error.message,
                    }
                )
                file_errors += 1

            semantic_errors, semantic_warnings = check_semantics(
                record, args.mode, path.resolve().parent, args.check_files, knowledge_index
            )
            for pointer, message in semantic_errors:
                issues.append(
                    {"file": path.as_posix(), "line": lineno, "level": "error", "pointer": pointer, "message": message}
                )
                file_errors += 1
            for pointer, message in semantic_warnings:
                issues.append(
                    {"file": path.as_posix(), "line": lineno, "level": "warn", "pointer": pointer, "message": message}
                )
                file_warnings += 1

            record_digest = content_hash(record)
            if record_digest in seen:
                issues.append(
                    {
                        "file": path.as_posix(),
                        "line": lineno,
                        "level": "error",
                        "pointer": "/",
                        "message": f"与 {seen[record_digest]} 内容重复（content_hash={record_digest[:12]}）",
                    }
                )
                file_errors += 1
            else:
                seen[record_digest] = label

            record_reports.append(
                {
                    "file": path.as_posix(),
                    "line": lineno,
                    "client_ref": record.get("client_ref", ""),
                    "question_type": record.get("question_type", ""),
                    "content_hash": record_digest,
                }
            )
            batch_by_file.setdefault(path.as_posix(), []).append((lineno, record))

        file_reports.append(
            {
                "file": path.as_posix(),
                "records": len(records),
                "errors": file_errors,
                "warnings": file_warnings,
            }
        )

    reports_by_file = {item["file"]: item for item in file_reports}
    for file, rows in batch_by_file.items():
        for lineno, pointer, message, level in check_group_batch(rows):
            issues.append(
                {"file": file, "line": lineno, "level": level, "pointer": pointer, "message": message}
            )
            report = reports_by_file.get(file)
            if report is not None:
                if level == "error":
                    report["errors"] += 1
                else:
                    report["warnings"] += 1

    failed = any(issue["level"] == "error" for issue in issues) or (
        args.strict and any(issue["level"] == "warn" for issue in issues)
    )
    total_records = sum(item["records"] for item in file_reports)
    total_errors = sum(item["errors"] for item in file_reports)
    total_warnings = sum(item["warnings"] for item in file_reports)

    if args.json:
        payload = {
            "ok": not failed,
            "contract_version": CONTRACT_VERSION,
            "mode": args.mode,
            "schema": {"path": Path(args.schema).as_posix(), "sha256": digest},
            "knowledge_tree": (
                {
                    "path": knowledge_index["path"],
                    "nodes": len(knowledge_index["paths"]),
                    "leaves": len(knowledge_index["leaves"]),
                }
                if knowledge_index
                else None
            ),
            "summary": {
                "files": len(file_reports),
                "records": total_records,
                "errors": total_errors,
                "warnings": total_warnings,
                "strict": args.strict,
            },
            "files": file_reports,
            "issues": issues,
            "records": record_reports,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if failed else 0

    grouped: dict[tuple[str, int], list[dict]] = {}
    for issue in issues:
        grouped.setdefault((issue["file"], issue["line"]), []).append(issue)

    for report in file_reports:
        status = "OK  " if report["errors"] == 0 else "FAIL"
        if args.quiet and report["errors"] == 0:
            continue
        print(f"[{status}] {report['file']}  {report['records']} 条记录")
        for (file, line), items in grouped.items():
            if file != report["file"]:
                continue
            for item in items:
                mark = "error" if item["level"] == "error" else " warn"
                print(f"   {mark} 第 {line} 行 {item['pointer']}  {item['message']}")

    if args.show_hash:
        print("\ncontent_hash:")
        for item in record_reports:
            print(f"   {item['file']}:{item['line']}  {item['content_hash']}")

    verdict = "通过" if not failed else "失败"
    print(
        f"\n契约 {CONTRACT_VERSION} / 模式 {args.mode} / {verdict}："
        f"{len(file_reports)} 个文件，{total_records} 条记录，{total_errors} 个错误，{total_warnings} 个警告"
    )
    if total_warnings and not failed:
        print("（warning 不阻断导入；加 --strict 可让 warning 也判定失败）")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
