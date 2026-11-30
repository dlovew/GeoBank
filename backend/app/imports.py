"""导入批次记录与 zip 打包导入（JSONL + images/ 一起上传）。"""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import PurePosixPath

from . import assets, db, questions

MAX_ZIP_BYTES = 200 * 1024 * 1024
MAX_MEMBERS = 2000


class ZipImportError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record_batch(
    kind: str,
    filename: str,
    provider: str,
    media_type: str,
    asset_id: str | None,
    counts: dict,
    note: str = "",
) -> dict:
    batch_id = str(uuid.uuid4())
    with db.session() as connection:
        connection.execute(
            """
            INSERT INTO import_batches (id, kind, filename, asset_id, provider, media_type,
                                        status, counts_json, note, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                batch_id,
                kind,
                filename or None,
                asset_id,
                provider or None,
                media_type or None,
                "done",
                json.dumps(counts, ensure_ascii=False),
                note or None,
                _now(),
            ),
        )
    return get_batch(batch_id) or {}


def _row_to_batch(row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "filename": row["filename"] or "",
        "asset_id": row["asset_id"] or "",
        "provider": row["provider"] or "",
        "media_type": row["media_type"] or "",
        "status": row["status"],
        "counts": json.loads(row["counts_json"] or "{}"),
        "note": row["note"] or "",
        "created_at": row["created_at"],
    }


def get_batch(batch_id: str) -> dict | None:
    with db.session() as connection:
        row = connection.execute("SELECT * FROM import_batches WHERE id=?", (batch_id,)).fetchone()
    return _row_to_batch(row) if row else None


def list_batches(limit: int = 30, offset: int = 0) -> dict:
    with db.session() as connection:
        total = connection.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0]
        rows = connection.execute(
            "SELECT * FROM import_batches ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
    return {"total": total, "items": [_row_to_batch(row) for row in rows], "limit": limit, "offset": offset}


# --------------------------------------------------------------------------- #
# zip 导入
# --------------------------------------------------------------------------- #
def _safe_member(name: str) -> str:
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or any(part == ".." for part in path.parts):
        raise ZipImportError(f"压缩包内含非法路径：{name}")
    return str(path)


def _read_records(payload: bytes, name: str) -> list[dict]:
    text = payload.decode("utf-8-sig", errors="replace").strip()
    if not text:
        return []
    if text.startswith("[") or (text.startswith("{") and name.endswith(".json")):
        data = json.loads(text)
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(data, dict) and isinstance(data.get("records"), list):
            return [item for item in data["records"] if isinstance(item, dict)]
        raise ZipImportError(f"{name} 顶层必须是数组或包含 records 的对象")
    records = []
    for index, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ZipImportError(f"{name} 第 {index} 行不是合法 JSON：{exc.msg}")
        if not isinstance(item, dict):
            raise ZipImportError(f"{name} 第 {index} 行不是对象")
        records.append(item)
    return records


def import_zip(data: bytes) -> dict:
    if len(data) > MAX_ZIP_BYTES:
        raise ZipImportError(f"压缩包超过 {MAX_ZIP_BYTES // 1024 // 1024} MB")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ZipImportError("不是合法的 zip 文件")

    members: dict[str, zipfile.ZipInfo] = {}
    total_size = 0
    for info in archive.infolist():
        if info.is_dir():
            continue
        name = _safe_member(info.filename)
        if info.file_size > 60 * 1024 * 1024:
            raise ZipImportError(f"{name} 单文件超过 60 MB")
        total_size += info.file_size
        if total_size > MAX_ZIP_BYTES:
            raise ZipImportError("解压后总大小超过限制")
        members[name] = info
    if len(members) > MAX_MEMBERS:
        raise ZipImportError(f"文件数量超过 {MAX_MEMBERS} 个")

    jsonl_names = sorted(
        (name for name in members if name.lower().endswith((".jsonl", ".json"))),
        key=lambda item: (item.count("/"), item),
    )
    if not jsonl_names:
        raise ZipImportError("压缩包内没有 .jsonl / .json 题目文件")
    manifest = jsonl_names[0]
    manifest_dir = str(PurePosixPath(manifest).parent)

    records = _read_records(archive.read(members[manifest]), manifest)
    if not records:
        raise ZipImportError(f"{manifest} 中没有题目记录")

    image_saved: list[str] = []
    missing_images: list[str] = []
    prepared: list[dict] = []
    saved_by_member: dict[str, dict] = {}

    def resolve_images(raw_images, prefix: str = "") -> list[dict]:
        resolved: list[dict] = []
        for image in raw_images or []:
            relative = image.get("file") if isinstance(image, dict) else None
            if relative:
                candidates = [relative, str(PurePosixPath(manifest_dir) / relative)]
                name = next((candidate for candidate in candidates if candidate in members), None)
                if name is None:
                    missing_images.append(f"{prefix}{relative}")
                    continue
                if name not in saved_by_member:
                    try:
                        saved_by_member[name] = assets.save(
                            archive.read(members[name]), PurePosixPath(name).name
                        )
                    except ValueError as exc:
                        missing_images.append(f"{prefix}{relative}（{exc}）")
                        continue
                    image_saved.append(relative)
                image = {**image, "asset_id": saved_by_member[name]["id"]}
                image.pop("file", None)
            resolved.append(image)
        return resolved

    for record in records:
        if not record.get("source"):
            record = {**record, "source": "批量导入"}
        images = resolve_images(record.get("images"))
        prepared_record = {**record, "images": images} if images else record
        group = record.get("group")
        if isinstance(group, dict):
            group_images = resolve_images(group.get("images"), "材料图：")
            new_group = {**group, "images": group_images}
            if not group_images:
                new_group.pop("images", None)
            prepared_record = {**prepared_record, "group": new_group}
        prepared.append(prepared_record)

    result = questions.import_records(prepared)
    counts = {
        "total": len(prepared),
        "imported": len(result["imported"]),
        "duplicates": len(result["duplicates"]),
        "invalid": len(result["invalid"]),
        "images_saved": len(image_saved),
    }
    batch = record_batch(
        kind="zip",
        filename=PurePosixPath(manifest).name,
        provider="jsonl",
        media_type="application/zip",
        asset_id=None,
        counts=counts,
        note="；".join(missing_images[:3]),
    )
    return {
        "batch": batch,
        "manifest": manifest,
        "counts": counts,
        "imported": result["imported"],
        "duplicates": result["duplicates"],
        "invalid": result["invalid"],
        "missing_images": missing_images[:20],
    }
