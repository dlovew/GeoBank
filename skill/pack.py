#!/usr/bin/env python3
"""把 questions.jsonl 与 images/ 打成 GeoBank 可直接导入的 zip。

用法：
    python pack.py questions.jsonl
    python pack.py questions.jsonl -o geobank-高三周测-20261201.zip
    python pack.py questions.jsonl --allow-missing-images

打包前复用 validate.py 做结构 + 语义 + 知识点 + 批内去重校验：

- 有 error 时不生成 zip（退出码 1），并逐条打印位置与原因。
- 默认缺图也算 error；`--allow-missing-images` 会移除缺失的图片引用后继续。
- zip 内布局为 `questions.jsonl` + `images/...`，GeoBank 按 `images[].file`
  相对路径匹配并落盘，因此不要改记录里的路径。

退出码：0 成功，1 校验失败，2 参数或环境错误。
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path, PurePosixPath

# 有些内置/便携 Python 以隔离模式运行，脚本目录不会自动进 sys.path。
SKILL_DIR = Path(__file__).resolve().parent
if str(SKILL_DIR) not in sys.path:
    sys.path.insert(0, str(SKILL_DIR))

import validate as contract  # noqa: E402


class PackError(Exception):
    pass


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="pack.py",
        description="校验 questions.jsonl 并把题目与图片打包成 GeoBank 导入 zip",
    )
    parser.add_argument("jsonl", help="题目文件（.jsonl 或 .json）")
    parser.add_argument("-o", "--output", default="", help="输出 zip 路径，默认与输入同名同目录")
    parser.add_argument(
        "--base-dir",
        default="",
        help="图片相对路径的根目录，默认输入文件所在目录",
    )
    parser.add_argument(
        "--allow-missing-images",
        action="store_true",
        help="图片文件不存在时移除该引用并继续，而不是直接失败",
    )
    parser.add_argument("--knowledge-tree", default="", help="知识点词表路径，默认技能包内 knowledge.json")
    parser.add_argument("--no-knowledge", action="store_true", help="跳过知识点词表校验")
    parser.add_argument("--strict", action="store_true", help="把 warning 也视为失败")
    return parser.parse_args(argv)


def _pointer(error) -> str:
    parts = [str(item) for item in error.absolute_path]
    return "/" + "/".join(parts) if parts else "/"


def _relative(name: str) -> str:
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        raise PackError(f"图片路径必须是包内相对路径：{name}")
    return str(path)


def _iter_images(record: dict):
    images = record.get("images")
    return images if isinstance(images, list) else []


def collect_issues(records, validator, knowledge, base_dir: Path, allow_missing: bool):
    """返回 (records, issues, warnings, image_paths)。issues 非空则不打包。"""
    issues: list[str] = []
    warnings: list[str] = []
    seen: dict[str, int] = {}
    image_paths: list[str] = []
    prepared: list[dict] = []

    for lineno, record in records:
        label = f"第 {lineno} 行"
        ref = record.get("client_ref")
        if ref:
            label += f"（{ref}）"

        for error in sorted(validator.iter_errors(record), key=lambda item: list(item.absolute_path)):
            issues.append(f"{label} {_pointer(error)} {error.message}")

        semantic_errors, semantic_warnings = contract.check_semantics(
            record, "import", base_dir, False, knowledge
        )
        issues.extend(f"{label} {pointer} {message}" for pointer, message in semantic_errors)
        warnings.extend(f"{label} {pointer} {message}" for pointer, message in semantic_warnings)

        digest = contract.content_hash(record)
        if digest in seen:
            issues.append(f"{label} / 与第 {seen[digest]} 行内容重复")
        else:
            seen[digest] = lineno

        def check_images(raw_images, pointer_base: str) -> list[dict]:
            kept = []
            for index, image in enumerate(raw_images or []):
                if not isinstance(image, dict):
                    continue
                relative = image.get("file")
                if not isinstance(relative, str) or not relative.strip():
                    kept.append(image)
                    continue
                try:
                    relative = _relative(relative)
                except PackError as exc:
                    issues.append(f"{label} {pointer_base}/{index}/file {exc}")
                    continue
                target = (base_dir / relative).resolve()
                if not target.is_file():
                    message = f"{label} {pointer_base}/{index}/file 找不到图片文件：{relative}"
                    if allow_missing:
                        warnings.append(message + "（已移除该引用）")
                        continue
                    issues.append(message)
                    continue
                try:
                    target.relative_to(base_dir.resolve())
                except ValueError:
                    issues.append(f"{label} {pointer_base}/{index}/file 图片越出基目录：{relative}")
                    continue
                kept.append(image)
                if relative not in image_paths:
                    image_paths.append(relative)
            return kept

        images = check_images(_iter_images(record), "/images")
        cleaned = {**record}
        if images:
            cleaned["images"] = images
        else:
            cleaned.pop("images", None)

        group = record.get("group")
        if isinstance(group, dict):
            group_images = check_images(group.get("images"), "/group/images")
            new_group = {**group}
            if group_images:
                new_group["images"] = group_images
            else:
                new_group.pop("images", None)
            cleaned["group"] = new_group
        prepared.append(cleaned)

    for lineno, pointer, message, level in contract.check_group_batch(records):
        text = f"第 {lineno} 行 {pointer} {message}"
        if level == "error":
            issues.append(text)
        else:
            warnings.append(text)

    return prepared, issues, warnings, image_paths


def build_zip(output: Path, records: list[dict], image_paths: list[str], base_dir: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(output.suffix + ".tmp")
    with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
        body = "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n"
        archive.writestr("questions.jsonl", body.encode("utf-8"))
        for relative in image_paths:
            archive.write(base_dir / relative, relative)
    temp.replace(output)


def main(argv) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    args = parse_args(argv)
    source = Path(args.jsonl)
    if not source.is_file():
        print(f"[fatal] 找不到题目文件：{source}", file=sys.stderr)
        return 2

    base_dir = Path(args.base_dir).resolve() if args.base_dir else source.resolve().parent
    output = Path(args.output) if args.output else source.with_suffix(".zip")
    if output.suffix.lower() != ".zip":
        output = output.with_suffix(".zip")

    try:
        document, _ = contract.load_schema(Path(contract.DEFAULT_SCHEMA_PATH))
        validator = contract.build_validator(document, "import")
        if args.no_knowledge:
            knowledge = None
        elif args.knowledge_tree:
            knowledge = contract.load_knowledge_index(Path(args.knowledge_tree))
            if knowledge is None:
                raise PackError(f"找不到知识点词表：{args.knowledge_tree}")
        else:
            knowledge = contract.load_knowledge_index(contract.DEFAULT_KNOWLEDGE_PATH)
        records = contract.read_records(source)
    except contract.ContractError as exc:
        print(f"[fatal] {exc}", file=sys.stderr)
        return 2
    except ImportError:
        print('[fatal] 缺少依赖 jsonschema，请先安装：pip install "jsonschema>=4.18"', file=sys.stderr)
        return 2
    except PackError as exc:
        print(f"[fatal] {exc}", file=sys.stderr)
        return 2

    if not records:
        print(f"[fatal] {source} 中没有题目记录", file=sys.stderr)
        return 2

    prepared, issues, warnings, image_paths = collect_issues(
        records, validator, knowledge, base_dir, args.allow_missing_images
    )
    for warning in warnings:
        print(f"   warn {warning}")
    for issue in issues:
        print(f"  error {issue}")

    if issues or (args.strict and warnings):
        print(
            f"\n未生成 zip：{len(records)} 条记录，{len(issues)} 个错误，{len(warnings)} 个警告",
            file=sys.stderr,
        )
        return 1

    try:
        build_zip(output, prepared, image_paths, base_dir)
    except OSError as exc:
        print(f"[fatal] 写入 zip 失败：{exc}", file=sys.stderr)
        return 2

    print(
        f"\n已生成：{output}\n"
        f"题目 {len(prepared)} 道，图片 {len(image_paths)} 张，警告 {len(warnings)} 个\n"
        "下一步：GeoBank「试卷导入」→ 导入 zip。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
