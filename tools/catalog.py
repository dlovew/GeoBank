#!/usr/bin/env python3
"""校验与查询 GeoBank 的教材目录（data/curriculum）与知识点词表（data/knowledge）。

    python tools/catalog.py validate
    python tools/catalog.py tree --volume lujiao-gz-bx1 --with-knowledge
    python tools/catalog.py resolve lujiao-gz-bx1-u1s1
    python tools/catalog.py list

校验项：
    1. 结构：分别用 schemas/curriculum.schema.json、schemas/knowledge.schema.json 校验；
    2. code：全局唯一、层级前缀与父节点一致、level 与深度一致；
    3. 目录：单元/节顺序不重复、code 以册次 code 为前缀、
       units+sections 数量与 source.platform_node_count 一致（防止转录漏项）；
    4. 词表：节点的 knowledge_codes 必须存在；节必须指向叶子节点（单元可指向任意层级）。

退出码：0 通过，1 有错误，2 环境问题（schema 缺失等）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ROOT / "schemas"
CURRICULUM_DIR = ROOT / "data" / "curriculum"
KNOWLEDGE_DIR = ROOT / "data" / "knowledge"


class CatalogError(Exception):
    pass


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CatalogError(f"找不到文件：{path}")
    except json.JSONDecodeError as exc:
        raise CatalogError(f"{path} 不是合法 JSON：{exc.msg}（行 {exc.lineno}）")


def validator_for(schema_name: str):
    from jsonschema import Draft202012Validator

    schema = load_json(SCHEMA_DIR / schema_name)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def flatten_knowledge(tree: dict):
    """返回 [(code, name, path_text, level, is_leaf, aliases)]。"""
    rows = []

    def walk(nodes, trail):
        for node in nodes or []:
            path = [*trail, node["name"]]
            children = node.get("children") or []
            rows.append(
                (
                    node["code"],
                    node["name"],
                    "/".join(path),
                    int(node.get("level", len(path))),
                    not children,
                    node.get("aliases") or [],
                )
            )
            walk(children, path)

    walk(tree.get("nodes"), [])
    return rows


def iter_curriculum_files():
    if not CURRICULUM_DIR.is_dir():
        return []
    return sorted(CURRICULUM_DIR.glob("*/*.json"))


def validate() -> int:
    errors: list[str] = []
    warnings: list[str] = []

    curriculum_validator = validator_for("curriculum.schema.json")
    knowledge_validator = validator_for("knowledge.schema.json")

    # ---- 知识点词表 ----
    knowledge_files = sorted(KNOWLEDGE_DIR.glob("*.json")) if KNOWLEDGE_DIR.is_dir() else []
    if not knowledge_files:
        errors.append(f"{KNOWLEDGE_DIR} 下没有词表文件")

    code_by_code: dict[str, dict] = {}
    leaf_paths: dict[str, str] = {}
    for path in knowledge_files:
        tree = load_json(path)
        for error in knowledge_validator.iter_errors(tree):
            where = "/".join(str(p) for p in error.absolute_path) or "/"
            errors.append(f"{path.name} {where}: {error.message}")
        for code, name, path_text, level, is_leaf, _aliases in flatten_knowledge(tree):
            if code in code_by_code:
                errors.append(f"知识点 code 重复：{code}（{name}）")
            code_by_code[code] = {"name": name, "path": path_text, "file": path.name, "leaf": is_leaf}
            if is_leaf:
                leaf_paths[path_text] = code
        errors.extend(_check_tree_shape(tree, path.name))

    # ---- 教材目录 ----
    files = iter_curriculum_files()
    if not files:
        errors.append(f"{CURRICULUM_DIR} 下没有目录文件")

    volume_codes: dict[str, str] = {}
    section_total = 0
    for path in files:
        doc = load_json(path)
        for error in curriculum_validator.iter_errors(doc):
            where = "/".join(str(p) for p in error.absolute_path) or "/"
            errors.append(f"{path.name} {where}: {error.message}")

        volume = doc.get("volume", {})
        volume_code = volume.get("code", "")
        if volume_code in volume_codes:
            errors.append(f"册次 code 重复：{volume_code}（{volume_codes[volume_code]} 与 {path.name}）")
        volume_codes[volume_code] = path.name

        unit_orders: set[int] = set()
        node_count = 0
        for unit in doc.get("units", []):
            node_count += 1
            unit_code = unit.get("code", "")
            if not unit_code.startswith(f"{volume_code}-"):
                errors.append(f"{path.name} 单元 code {unit_code} 未以册次 {volume_code}- 开头")
            if unit.get("order") in unit_orders:
                errors.append(f"{path.name} 单元顺序重复：{unit.get('order')}")
            unit_orders.add(unit.get("order"))

            for code in unit.get("knowledge_codes") or []:
                if code not in code_by_code:
                    errors.append(f"{path.name} 单元 {unit_code} 引用了不存在的知识点 {code}")

            section_orders: set[int] = set()
            for section in unit.get("sections", []):
                node_count += 1
                section_total += 1
                section_code = section.get("code", "")
                if re.fullmatch(rf"{re.escape(unit_code)}[sap]\d+", section_code) is None:
                    errors.append(f"{path.name} 节 code {section_code} 与单元 {unit_code} 不匹配")
                if section.get("order") in section_orders:
                    errors.append(f"{path.name} 节顺序重复：{section_code}")
                section_orders.add(section.get("order"))

                codes = section.get("knowledge_codes") or []
                if not codes:
                    warnings.append(f"{path.name} 节 {section_code} 未挂知识点")
                for code in codes:
                    info = code_by_code.get(code)
                    if info is None:
                        errors.append(f"{path.name} 节 {section_code} 引用了不存在的知识点 {code}")
                    elif not info["leaf"]:
                        errors.append(
                            f"{path.name} 节 {section_code} 的知识点 {code} 不是叶子节点"
                            f"（节应标到最细一级）"
                        )

        expected = doc.get("source", {}).get("platform_node_count")
        if expected is not None and expected != node_count:
            errors.append(
                f"{path.name} 节点数 {node_count} 与平台记录 {expected} 不一致（单元+节总数）"
            )
        if not doc.get("source", {}).get("verified", False):
            warnings.append(f"{path.name} 目录尚未人工复核（source.verified=false）")

    print(f"知识点：{len(knowledge_files)} 个词表，{len(code_by_code)} 个节点（叶子 {len(leaf_paths)}）")
    print(f"教材目录：{len(files)} 册，{len(volume_codes)} 个册次，{section_total} 个节/活动节点")
    for message in warnings:
        print(f" warn  {message}")
    for message in errors:
        print(f" error {message}")
    if errors:
        print(f"\n失败：{len(errors)} 个错误，{len(warnings)} 个警告")
        return 1
    print(f"\n通过：0 个错误，{len(warnings)} 个警告")
    return 0


def _check_tree_shape(tree: dict, filename: str) -> list[str]:
    """code 必须能由父 code + '.' + 末段推出，level 等于深度。"""
    problems: list[str] = []

    def walk(nodes, parent_code, depth):
        for node in nodes or []:
            code = node.get("code", "")
            name = node.get("name", "")
            if parent_code:
                if not code.startswith(f"{parent_code}."):
                    problems.append(f"{filename} 节点 {code}（{name}）不是父节点 {parent_code} 的子节点")
            elif "." in code:
                problems.append(f"{filename} 一级节点 {code} 不应含点号")
            if int(node.get("level", 0)) != depth:
                problems.append(f"{filename} 节点 {code} 的 level={node.get('level')}，实际深度为 {depth}")
            walk(node.get("children"), code, depth + 1)

    walk(tree.get("nodes"), "", 1)
    return problems


def cmd_validate(args) -> int:
    return validate()


def cmd_list(args) -> int:
    for path in iter_curriculum_files():
        doc = load_json(path)
        units = doc.get("units", [])
        sections = sum(
            1
            for unit in units
            for section in unit.get("sections", [])
            if section.get("kind") == "section"
        )
        activities = sum(
            1
            for unit in units
            for section in unit.get("sections", [])
            if section.get("kind") != "section"
        )
        source = doc.get("source", {})
        print(
            f"{doc['version']['name']:<6} {doc['volume']['name']:<22} "
            f"单元 {len(units):>2}  节 {sections:>2}  活动 {activities:>2}  "
            f"verified={str(source.get('verified', False)).lower():<5} {path.name}"
        )
    return 0


def find_curriculum(volume_code: str) -> dict:
    for path in iter_curriculum_files():
        doc = load_json(path)
        if doc.get("volume", {}).get("code") == volume_code:
            return doc
    raise CatalogError(f"找不到册次 code：{volume_code}（用 list 查看已有册次）")


def cmd_tree(args) -> int:
    doc = find_curriculum(args.volume)
    knowledge = {}
    if args.with_knowledge:
        for path in sorted(KNOWLEDGE_DIR.glob("*.json")):
            for code, name, path_text, _level, _leaf, _aliases in flatten_knowledge(load_json(path)):
                knowledge[code] = path_text
    print(f"{doc['version']['name']} · {doc['volume']['name']}（{doc['volume']['code']}）")
    for unit in doc["units"]:
        print(f"  {unit['name']}  [{unit['code']}]")
        for section in unit["sections"]:
            marker = "活动" if section["kind"] == "activity" else "节"
            page = f" p.{section['page']}" if section.get("page") else ""
            print(f"    {marker} {section['name']}{page}  [{section['code']}]")
            if args.with_knowledge:
                for code in section.get("knowledge_codes") or []:
                    print(f"        └ {knowledge.get(code, code)}  ({code})")
    return 0


def cmd_resolve(args) -> int:
    code = args.code
    for path in iter_curriculum_files():
        doc = load_json(path)
        for unit in doc["units"]:
            if unit["code"] == code:
                print(json.dumps({"kind": "unit", "volume": doc["volume"], **unit}, ensure_ascii=False, indent=2))
                return 0
            for section in unit["sections"]:
                if section["code"] == code:
                    print(
                        json.dumps(
                            {"kind": "section", "volume": doc["volume"], "unit": unit["name"], **section},
                            ensure_ascii=False,
                            indent=2,
                        )
                    )
                    return 0
    for path in sorted(KNOWLEDGE_DIR.glob("*.json")):
        for node_code, name, path_text, level, is_leaf, aliases in flatten_knowledge(load_json(path)):
            if node_code == code:
                print(
                    json.dumps(
                        {
                            "kind": "knowledge",
                            "code": node_code,
                            "name": name,
                            "path": path_text,
                            "level": level,
                            "leaf": is_leaf,
                            "aliases": aliases,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 0
    print(f"未找到 code：{code}", file=sys.stderr)
    return 1


def main(argv) -> int:
    parser = argparse.ArgumentParser(description="GeoBank 教材目录 / 知识点词表工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p_validate = sub.add_parser("validate", help="校验全部目录与词表")
    p_validate.set_defaults(func=cmd_validate)

    p_list = sub.add_parser("list", help="列出已有册次")
    p_list.set_defaults(func=cmd_list)

    p_tree = sub.add_parser("tree", help="打印某册目录树")
    p_tree.add_argument("--volume", required=True, help="册次 code，如 lujiao-gz-bx1")
    p_tree.add_argument("--with-knowledge", action="store_true", help="同时显示知识点路径")
    p_tree.set_defaults(func=cmd_tree)

    p_resolve = sub.add_parser("resolve", help="查询某个 code 的含义")
    p_resolve.add_argument("code")
    p_resolve.set_defaults(func=cmd_resolve)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except CatalogError as exc:
        print(f"[fatal] {exc}", file=sys.stderr)
        return 2
    except ImportError:
        print('[fatal] 缺少依赖 jsonschema，请先安装：pip install "jsonschema>=4.18"', file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
