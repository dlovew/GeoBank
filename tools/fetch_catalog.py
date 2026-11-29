#!/usr/bin/env python3
"""从国家中小学智慧教育平台抓取教材清单与目录页图片。

用途：为 GeoBank 的教材目录数据（data/curriculum/*.json）提供权威来源。
本工具只抓「版本/册次清单」与「目录页图片」，不下载整本教材 PDF；
章节标题由人（或 AI 视觉）按目录页转录后写入 JSON，并在数据里记录来源与校验状态。

用法：
    python tools/fetch_catalog.py list --subject 地理 --phase 高中
    python tools/fetch_catalog.py list --subject 地理 --json > all.json
    python tools/fetch_catalog.py toc --book-id 8fdae729-505e-47b2-b351-fc9bb3bd02a4 --pages 2
    python tools/fetch_catalog.py toc --book-id <id> --out .cache/toc            # 输出目录
    python tools/fetch_catalog.py toc --book-id <id> --refresh                   # 忽略缓存重下

输出目录默认为 `data/.cache/toc/<book_id>/`，已在 .gitignore 中，不要提交教材图片。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DATA_VERSION_URL = (
    "https://s-file-1.ykt.cbern.com.cn/zxx/ndrs/resources/tch_material/version/data_version.json"
)
DETAIL_URL = (
    "https://s-file-1.ykt.cbern.com.cn/zxx/ndrv2/resources/tch_material/details/{book_id}.json"
)
CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / ".cache"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def fetch_bytes(url: str, *, timeout: int = 60) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def public_url(url: str) -> str:
    """ti_storages 给出的是 -private 内网域名，直接访问会 401；去掉 -private 即为公开 CDN。"""
    return url.replace("-ndr-private.ykt.cbern.com.cn", "-ndr.ykt.cbern.com.cn")


def candidate_urls(item: dict) -> list[str]:
    urls: list[str] = []
    for storage in item.get("ti_storages") or []:
        url = public_url(storage)
        if url not in urls:
            urls.append(url)
    return urls


def fetch_json(url: str, *, timeout: int = 60):
    return json.loads(fetch_bytes(url, timeout=timeout).decode("utf-8"))


def textbook_index(refresh: bool = False) -> list[dict]:
    """拉取全量教材元数据（按平台 module_version 缓存分片，避免每次下载 30MB）。"""
    manifest = fetch_json(DATA_VERSION_URL)
    module_version = str(manifest.get("module_version", "0"))
    urls = [item for item in str(manifest.get("urls", "")).split(",") if item.strip()]
    if not urls:
        raise RuntimeError("data_version.json 中没有分片地址，接口结构可能已变更")

    cache = CACHE_DIR / "tch_material" / module_version
    items: list[dict] = []
    for url in urls:
        part = cache / url.rsplit("/", 1)[-1]
        if refresh or not part.is_file():
            cache.mkdir(parents=True, exist_ok=True)
            part.write_bytes(fetch_bytes(url, timeout=120))
        items.extend(json.loads(part.read_text(encoding="utf-8")))
    return items


def tags_of(item: dict) -> dict[str, str]:
    return {tag["tag_dimension_id"]: tag["tag_name"] for tag in item.get("tag_list") or []}


def book_record(item: dict) -> dict:
    tags = tags_of(item)
    return {
        "id": item["id"],
        "title": item["global_title"].get("zh-CN", ""),
        "phase": tags.get("zxxxd", ""),
        "grade": tags.get("zxxnj", ""),
        "version": tags.get("zxxbb", ""),
        "volume": tags.get("zxxcc", ""),
        "subject": tags.get("zxxxk", ""),
    }


def cmd_list(args) -> int:
    books = [book_record(item) for item in textbook_index(refresh=args.refresh)]
    rows = [
        book
        for book in books
        if (not args.subject or book["subject"] == args.subject)
        and (not args.phase or book["phase"] == args.phase)
        and (not args.version or book["version"] == args.version)
    ]
    rows.sort(key=lambda b: (b["phase"], b["version"], b["volume"], b["title"]))

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    print(f"共 {len(rows)} 册")
    for book in rows:
        print(
            f"{book['phase']:<8} {book['version']:<12} {book['volume']:<24} "
            f"{book['title']:<36} {book['id']}"
        )
    return 0


def ebook_mapping_url(detail: dict) -> tuple[str, int]:
    for item in detail.get("ti_items") or []:
        if item.get("ti_file_flag") == "ebook_mapping":
            urls = candidate_urls(item)
            if urls:
                return urls[0], int(item.get("ti_size") or 0)
    raise RuntimeError("detail 中没有 ebook_mapping，无法定位目录页码")


def image_base_urls(detail: dict) -> list[str]:
    for item in detail.get("ti_items") or []:
        if item.get("ti_file_flag") == "image" and item.get("ti_format") == "folder":
            urls = [url.rstrip("/") for url in candidate_urls(item)]
            if urls:
                return urls
    raise RuntimeError("detail 中没有 image 转码目录，无法取页面图片")


def cmd_toc(args) -> int:
    book_id = args.book_id
    detail = fetch_json(DETAIL_URL.format(book_id=book_id))
    mapping_url, mapping_size = ebook_mapping_url(detail)
    mapping = json.loads(fetch_bytes(mapping_url).decode("utf-8"))

    nodes = mapping.get("mappings") or []
    front_page = int(mapping.get("front_page") or 0)
    bases = image_base_urls(detail)

    out_dir = Path(args.out) if args.out else CACHE_DIR / "toc" / book_id
    out_dir.mkdir(parents=True, exist_ok=True)

    # 目录页通常在正文首页之前；默认往前取 pages 页（含封面/扉页，多余的可丢弃）
    first = max(1, front_page - args.pages)
    saved: list[str] = []
    for page in range(first, front_page):
        target = out_dir / f"p{page:03d}.jpg"
        if target.is_file() and not args.refresh and target.stat().st_size > 10_000:
            saved.append(str(target))
            continue
        payload = b""
        last_error = "未知错误"
        for base in bases:
            try:
                payload = fetch_bytes(f"{base}/{page}.jpg")
                break
            except urllib.error.HTTPError as exc:
                last_error = f"HTTP {exc.code}"
                continue
            except urllib.error.URLError as exc:
                last_error = str(exc.reason)
                continue
        if not payload:
            print(f"[warn] 第 {page} 页不可用：{last_error}", file=sys.stderr)
            continue
        if len(payload) < 5_000:
            print(f"[warn] 第 {page} 页内容过小，跳过", file=sys.stderr)
            continue
        target.write_bytes(payload)
        saved.append(str(target))
        time.sleep(0.2)

    info = {
        "book_id": book_id,
        "title": detail.get("global_title", {}).get("zh-CN", ""),
        "front_page": front_page,
        "node_count": len(nodes),
        "mapping_size": mapping_size,
        "pages": saved,
        "detail_file": str(_dump_detail(detail, out_dir)),
    }
    print(json.dumps(info, ensure_ascii=False, indent=2))
    print(
        f"\n下一步：用视觉工具逐页读 {out_dir} 下的图片，把单元/节标题转录为 "
        f"data/curriculum/<版本>/<册次>.json（node_count={len(nodes)} 应与数据条目数一致）",
        file=sys.stderr,
    )
    return 0


def _dump_detail(detail: dict, out_dir: Path) -> Path:
    target = out_dir / "detail.json"
    target.write_text(json.dumps(detail, ensure_ascii=False, indent=1), encoding="utf-8")
    return target


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="抓取国家中小学智慧教育平台教材清单/目录页")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="列出教材册次")
    p_list.add_argument("--subject", default="地理")
    p_list.add_argument("--phase", default="", help="小学/初中/高中；留空表示全部")
    p_list.add_argument("--version", default="", help="教材版本，如 鲁教版")
    p_list.add_argument("--json", action="store_true")
    p_list.add_argument("--refresh", action="store_true", help="忽略缓存重新下载元数据")
    p_list.set_defaults(func=cmd_list)

    p_toc = sub.add_parser("toc", help="下载某册的目录页图片")
    p_toc.add_argument("--book-id", required=True)
    p_toc.add_argument("--pages", type=int, default=2, help="从正文首页往前取几页，默认 2")
    p_toc.add_argument("--out", default="", help="输出目录")
    p_toc.add_argument("--refresh", action="store_true")
    p_toc.set_defaults(func=cmd_toc)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (urllib.error.URLError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"[fatal] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
