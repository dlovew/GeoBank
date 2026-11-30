#!/usr/bin/env python3
"""从备份 zip 恢复 GeoBank 数据目录。

    python tools/restore.py --archive data/backups/geobank-20261129-1530.zip
    python tools/restore.py --archive /data/backups/x.zip --data-dir /data --force

恢复前请先停止服务（docker compose down 或 Ctrl+C），否则运行中的进程可能写回旧数据。
默认不覆盖已有数据库，必须显式 --force；覆盖时旧库会改名为 geobank.db.bak-<时间>。

退出码：0 成功，1 前置条件不满足，2 参数/压缩包错误。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath


def safe_members(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    members = []
    for info in archive.infolist():
        path = PurePosixPath(info.filename.replace("\\", "/"))
        if path.is_absolute() or any(part == ".." for part in path.parts):
            raise ValueError(f"压缩包内含非法路径：{info.filename}")
        members.append(info)
    return members


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="恢复 GeoBank 备份")
    parser.add_argument("--archive", required=True)
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--force", action="store_true", help="覆盖已有数据库（旧库自动改名备份）")
    args = parser.parse_args(argv)

    archive_path = Path(args.archive).expanduser().resolve()
    data_dir = Path(args.data_dir).expanduser().resolve()
    if not archive_path.is_file():
        print(f"[error] 找不到备份文件：{archive_path}", file=sys.stderr)
        return 2

    try:
        archive = zipfile.ZipFile(archive_path)
        members = safe_members(archive)
    except (zipfile.BadZipFile, ValueError) as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2

    names = {info.filename for info in members}
    if "manifest.json" not in names or "geobank.db" not in names:
        print("[error] 备份不完整：缺少 manifest.json 或 geobank.db", file=sys.stderr)
        return 2
    manifest = json.loads(archive.read("manifest.json").decode("utf-8"))

    db_path = data_dir / "geobank.db"
    if db_path.exists() and not args.force:
        print(
            f"[error] {db_path} 已存在。请先停止服务并加 --force 覆盖（旧库会被改名保留）。",
            file=sys.stderr,
        )
        return 1

    data_dir.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        backup_name = db_path.with_suffix(f".db.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
        shutil.move(db_path, backup_name)
        print(f"旧库已保留为 {backup_name.name}")

    # 清理 WAL/SHM，避免旧日志覆盖新库
    for suffix in ("-wal", "-shm"):
        stale = Path(str(db_path) + suffix)
        if stale.exists():
            stale.unlink()

    assets_root = data_dir / "assets"
    restored_files = 0
    for info in members:
        name = info.filename
        if name in {"manifest.json", "geobank.db"} or info.is_dir():
            continue
        if not name.startswith("assets/"):
            continue
        target = data_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info) as source, open(target, "wb") as destination:
            shutil.copyfileobj(source, destination)
        restored_files += 1

    with archive.open("geobank.db") as source, open(db_path, "wb") as destination:
        shutil.copyfileobj(source, destination)

    connection = sqlite3.connect(str(db_path))
    try:
        schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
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
    finally:
        connection.close()

    expected = manifest.get("counts", {})
    print(f"已恢复到 {data_dir}")
    print(f"  备份时间 {manifest.get('created_at')}（schema v{manifest.get('schema_version')}）")
    print(f"  文件 {restored_files} 个")
    for table, expected_count in expected.items():
        actual = counts.get(table)
        flag = "ok" if actual == expected_count else "不一致"
        print(f"  {table}: 备份 {expected_count} / 恢复后 {actual}  [{flag}]")

    if schema_version != manifest.get("schema_version"):
        print(
            f"[warn] schema 版本不一致：备份 v{manifest.get('schema_version')}，恢复后 v{schema_version}",
            file=sys.stderr,
        )
    mismatched = [table for table, value in expected.items() if counts.get(table) != value]
    if mismatched:
        print(f"[warn] 以下表行数与备份不一致，请人工核对：{', '.join(mismatched)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
