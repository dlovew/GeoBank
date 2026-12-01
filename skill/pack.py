#!/usr/bin/env python3
"""把 questions.jsonl 与 images/ 打成 GeoBank 可直接导入的 zip。

用法：
    python pack.py questions.jsonl
    python pack.py questions.jsonl -o geobank-高三周测-20261201.zip
    python pack.py questions.jsonl --allow-missing-images

打包前复用 validate.py 做结构 + 语义 + 知识点 + 批内去重校验，并做图片底色归一：

- 有 error 时不生成 zip（退出码 1），并逐条打印位置与原因。
- 默认缺图也算 error；`--allow-missing-images` 会移除缺失的图片引用后继续。
- 默认把与图像边缘连通的近白背景转成透明、裁掉透明留白，不缩放内容；
  `--keep-white-background` 可关闭。此步需要 Pillow，缺失时跳过并给出警告。
- zip 内布局为 `questions.jsonl` + `images/...`，GeoBank 按 `images[].file`
  相对路径匹配并落盘；透明化后的图片改写为 .png 并同步更新记录里的路径。

退出码：0 成功，1 校验失败，2 参数或环境错误。
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import zipfile
from collections import deque
from pathlib import Path, PurePosixPath

# 有些内置/便携 Python 以隔离模式运行，脚本目录不会自动进 sys.path。
SKILL_DIR = Path(__file__).resolve().parent
if str(SKILL_DIR) not in sys.path:
    sys.path.insert(0, str(SKILL_DIR))

import validate as contract  # noqa: E402


class PackError(Exception):
    pass


WHITE_THRESHOLD = 245
TRANSPARENT_MARGIN = 2


def make_background_transparent(data: bytes) -> tuple[bytes, bool, tuple[float, float] | None]:
    """把与边缘连通的近白背景转透明，并裁掉透明留白。

    只处理"从图像边界能走到"的白色，图内被线条围住的白色区域保持不透明；
    不缩放像素，避免改变原卷里图形的相对大小。
    返回 (数据, 是否改动, 裁剪比例)；比例用于同步修正 x-display_mm。
    """
    try:
        from PIL import Image
    except ImportError:
        return data, False, None
    try:
        with Image.open(io.BytesIO(data)) as opened:
            image = opened.convert("RGBA")
    except Exception:  # noqa: BLE001 - 坏图交给后端校验，这里不阻断打包
        return data, False, None

    width, height = image.size
    if width < 2 or height < 2:
        return data, False, None
    pixels = image.load()
    visited = bytearray(width * height)
    queue: deque[int] = deque()

    def is_white(x: int, y: int) -> bool:
        red, green, blue, alpha = pixels[x, y]
        return alpha > 0 and min(red, green, blue) >= WHITE_THRESHOLD

    def seed(x: int, y: int) -> None:
        index = y * width + x
        if not visited[index] and is_white(x, y):
            visited[index] = 1
            queue.append(index)

    for x in range(width):
        seed(x, 0)
        seed(x, height - 1)
    for y in range(height):
        seed(0, y)
        seed(width - 1, y)
    if not queue:
        return data, False, None

    while queue:
        index = queue.popleft()
        x, y = index % width, index // width
        red, green, blue, _ = pixels[x, y]
        pixels[x, y] = (red, green, blue, 0)
        if x > 0:
            seed(x - 1, y)
        if x + 1 < width:
            seed(x + 1, y)
        if y > 0:
            seed(x, y - 1)
        if y + 1 < height:
            seed(x, y + 1)

    ratio: tuple[float, float] | None = None
    bounds = image.getchannel("A").getbbox()
    if bounds:
        left, top, right, bottom = bounds
        cropped = (
            max(0, left - TRANSPARENT_MARGIN),
            max(0, top - TRANSPARENT_MARGIN),
            min(width, right + TRANSPARENT_MARGIN),
            min(height, bottom + TRANSPARENT_MARGIN),
        )
        if cropped != (0, 0, width, height):
            ratio = ((cropped[2] - cropped[0]) / width, (cropped[3] - cropped[1]) / height)
            image = image.crop(cropped)

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue(), True, ratio


def scale_display_size(spatial_meta, ratio: tuple[float, float] | None):
    """裁掉白边后，按裁剪比例同步缩小原文档显示的宽高。"""
    if not ratio or not isinstance(spatial_meta, dict):
        return spatial_meta
    value = spatial_meta.get("x-display_mm")
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return spatial_meta
    try:
        width_mm, height_mm = float(value[0]), float(value[1])
    except (TypeError, ValueError):
        return spatial_meta
    return {
        **spatial_meta,
        "x-display_mm": [round(width_mm * ratio[0], 1), round(height_mm * ratio[1], 1)],
    }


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
    parser.add_argument(
        "--keep-white-background",
        action="store_true",
        help="保留原图白底，不做透明化（默认会把边缘连通的白底转透明）",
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


def collect_issues(
    records,
    validator,
    knowledge,
    base_dir: Path,
    allow_missing: bool,
    normalize: bool = True,
    image_overrides: dict[str, bytes] | None = None,
):
    """返回 (records, issues, warnings, image_paths)。issues 非空则不打包。

    normalize=True 时把边缘白底转透明，结果按 zip 内路径写入 image_overrides。
    """
    issues: list[str] = []
    warnings: list[str] = []
    seen: dict[str, int] = {}
    image_paths: list[str] = []
    prepared: list[dict] = []
    overrides = image_overrides if image_overrides is not None else {}
    normalize_cache: dict[str, tuple[str, bytes | None, tuple[float, float] | None]] = {}

    if normalize:
        try:
            import PIL  # noqa: F401
        except ImportError:
            warnings.append("缺少 Pillow，跳过白底透明化；安装：pip install Pillow")
            normalize = False

    original_paths: set[str] = set()
    for _, record in records:
        owners = [record]
        if isinstance(record.get("group"), dict):
            owners.append(record["group"])
        for owner in owners:
            for image in _iter_images(owner):
                relative = image.get("file") if isinstance(image, dict) else None
                if isinstance(relative, str) and relative.strip():
                    try:
                        original_paths.add(_relative(relative))
                    except PackError:
                        pass

    def png_path(relative: str) -> str:
        candidate = str(PurePosixPath(relative).with_suffix(".png"))
        if candidate not in original_paths and candidate not in overrides:
            return candidate
        directory = PurePosixPath(relative).parent
        stem = PurePosixPath(relative).stem
        index = 2
        while True:
            name = f"{stem}-transparent{index}.png"
            candidate = str(directory / name) if str(directory) != "." else name
            if candidate not in original_paths and candidate not in overrides:
                return candidate
            index += 1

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
                if normalize:
                    if relative not in normalize_cache:
                        try:
                            normalized, changed, ratio = make_background_transparent(target.read_bytes())
                        except OSError as exc:
                            warnings.append(f"{label} {pointer_base}/{index}/file 读取失败（{exc}）")
                            normalized, changed, ratio = b"", False, None
                        stored = png_path(relative) if changed else relative
                        normalize_cache[relative] = (stored, normalized if changed else None, ratio)
                    stored, transformed, ratio = normalize_cache[relative]
                    if transformed is not None:
                        image["file"] = stored
                        overrides[stored] = transformed
                        adjusted = scale_display_size(image.get("spatial_meta"), ratio)
                        if adjusted is not None:
                            image["spatial_meta"] = adjusted
                    relative = stored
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


def build_zip(
    output: Path,
    records: list[dict],
    image_paths: list[str],
    base_dir: Path,
    image_overrides: dict[str, bytes] | None = None,
) -> None:
    overrides = image_overrides or {}
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(output.suffix + ".tmp")
    with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
        body = "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n"
        archive.writestr("questions.jsonl", body.encode("utf-8"))
        for relative in image_paths:
            transformed = overrides.get(relative)
            if transformed is None:
                archive.write(base_dir / relative, relative)
            else:
                archive.writestr(relative, transformed)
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

    image_overrides: dict[str, bytes] = {}
    prepared, issues, warnings, image_paths = collect_issues(
        records,
        validator,
        knowledge,
        base_dir,
        args.allow_missing_images,
        normalize=not args.keep_white_background,
        image_overrides=image_overrides,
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
        build_zip(output, prepared, image_paths, base_dir, image_overrides)
    except OSError as exc:
        print(f"[fatal] 写入 zip 失败：{exc}", file=sys.stderr)
        return 2

    print(
        f"\n已生成：{output}\n"
        f"题目 {len(prepared)} 道，图片 {len(image_paths)} 张"
        f"（白底转透明 {len(image_overrides)} 张），警告 {len(warnings)} 个\n"
        "下一步：GeoBank「试卷导入」→ 导入 zip。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
