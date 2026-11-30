#!/usr/bin/env python3
"""备份 GeoBank 数据目录：SQLite（一致性快照）+ assets 文件 → 一个 zip。

只依赖标准库，宿主机或容器里都能跑：

    python tools/backup.py
    python tools/backup.py --data-dir /data --out /data/backups/manual.zip
    docker compose exec geobank python tools/backup.py

退出码：0 成功，1 前置条件不满足，2 环境/参数错误。
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

APP_VERSION_FALLBACK = "unknown"


def db_counts(db_path: Path) -> dict:
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        counts = {}
        for table in (
            "questions", "question_options", "question_knowledge_points", "question_images",
            "question_groups", "question_group_images",
            "review_log", "assets", "practices", "practice_items", "assessments",
            "assessment_items", "import_batches", "coursewares",
        ):
            if table in tables:
                counts[table] = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
    finally:
        connection.close()
    return {"counts": counts, "schema_version": schema_version}


def snapshot_database(source: Path, target: Path) -> None:
    """用 sqlite3 的 backup API 生成一致性快照，服务运行中也能备份。"""
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="备份 GeoBank 数据目录")
    parser.add_argument("--data-dir", default=os.environ.get("GEOBANK_DATA_DIR", "data"))
    parser.add_argument("--out", default="", help="输出 zip 路径，默认 <data-dir>/backups/geobank-<时间>.zip")
    parser.add_argument("--no-assets", action="store_true", help="只备份数据库，不含图片/课件文件")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir).expanduser().resolve()
    db_path = data_dir / "geobank.db"
    if not db_path.is_file():
        print(f"[error] 没有找到数据库：{db_path}", file=sys.stderr)
        return 1

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = Path(args.out).expanduser() if args.out else data_dir / "backups" / f"geobank-{stamp}.zip"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    info = db_counts(db_path)
    assets_dir = data_dir / "assets"
    files = []
    total_bytes = 0
    if not args.no_assets and assets_dir.is_dir():
        for root, _dirs, names in os.walk(assets_dir):
            for name in names:
                path = Path(root) / name
                if path.is_symlink() or not path.is_file():
                    continue
                files.append(path)
                total_bytes += path.stat().st_size

    with tempfile.TemporaryDirectory() as temp:
        db_copy = Path(temp) / "geobank.db"
        snapshot_database(db_path, db_copy)
        manifest = {
            "app": "geobank",
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "schema_version": info["schema_version"],
            "counts": info["counts"],
            "assets": {"files": len(files), "bytes": total_bytes, "included": not args.no_assets},
            "db_bytes": db_copy.stat().st_size,
        }
        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            archive.write(db_copy, "geobank.db")
            for path in files:
                archive.write(path, str(Path("assets") / path.relative_to(assets_dir)))

    size = out_path.stat().st_size
    print(f"已备份 → {out_path}")
    print(f"  数据库 {info['counts']}（schema v{info['schema_version']}）")
    print(f"  文件 {len(files)} 个 / {total_bytes / 1024 / 1024:.1f} MB，压缩包 {size / 1024 / 1024:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
