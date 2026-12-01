"""文件资产：图片（题目配图）与文档（课件/导学案）。

文件不放进 SQLite：库里只存相对路径与元数据，备份时把 data/assets 一起打包即可。
图片按 sha256 去重；文档同样按 sha256 去重（同一份课件多处引用只占一份磁盘）。
"""

from __future__ import annotations

import hashlib
import io
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import db
from .config import settings

MAX_BYTES = 8 * 1024 * 1024
MAX_DOC_BYTES = 100 * 1024 * 1024
ALLOWED_MEDIA = {"image/png", "image/jpeg", "image/gif", "image/webp"}

# 题库配图多从 Word/PDF 按 200dpi 左右导出；无 DPI 元数据时按此估算原卷上的物理尺寸。
DEFAULT_IMAGE_DPI = 200.0
MAX_IMAGE_WIDTH_MM = 170.0   # A4 版心 210 - 左右页边距 18×2
MAX_IMAGE_HEIGHT_MM = 190.0  # 给题头与页眉留出余量


def _declared_size(spatial_meta: dict | None) -> tuple[float, float] | None:
    """拆题时从原文档记下的 x-display_mm: [宽mm, 高mm]。"""
    if not isinstance(spatial_meta, dict):
        return None
    value = spatial_meta.get("x-display_mm")
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        width_mm, height_mm = float(value[0]), float(value[1])
    except (TypeError, ValueError):
        return None
    return (width_mm, height_mm) if width_mm > 0 and height_mm > 0 else None


def display_size(data: bytes, spatial_meta: dict | None = None) -> tuple[float, float]:
    """还原图片在原卷上的显示尺寸，只在超出版心时等比缩小。

    优先使用拆题时写入 spatial_meta.x-display_mm 的原文档尺寸；
    没有时再按像素与 DPI 估算。不设最小宽度、不按固定高度压缩。
    """
    declared = _declared_size(spatial_meta)
    if declared:
        width_mm, height_mm = declared
    else:
        try:
            from PIL import Image

            with Image.open(io.BytesIO(data)) as image:
                width_px, height_px = image.size
                dpi = image.info.get("dpi") or (DEFAULT_IMAGE_DPI, DEFAULT_IMAGE_DPI)
                horizontal = float(dpi[0]) if dpi and dpi[0] else DEFAULT_IMAGE_DPI
                vertical = float(dpi[1]) if dpi and len(dpi) > 1 and dpi[1] else horizontal
        except Exception:  # noqa: BLE001 - 坏图用保守尺寸，不影响整份练习
            return MAX_IMAGE_WIDTH_MM, MAX_IMAGE_HEIGHT_MM / 2
        width_mm = width_px * 25.4 / horizontal
        height_mm = height_px * 25.4 / vertical

    scale = min(1.0, MAX_IMAGE_WIDTH_MM / width_mm, MAX_IMAGE_HEIGHT_MM / height_mm)
    return width_mm * scale, height_mm * scale


def display_size_mm(asset_id: str | None, spatial_meta: dict | None = None) -> tuple[float, float] | None:
    """资产缺失时返回 None，由调用方用自然尺寸兜底。"""
    if not asset_id:
        return None
    record = get(asset_id)
    if record is None:
        return None
    try:
        return display_size(path_of(record).read_bytes(), spatial_meta)
    except (OSError, ValueError):
        return None


DOC_MEDIA = {
    ".pdf": "application/pdf",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".ppt": "application/vnd.ms-powerpoint",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".zip": "application/zip",
    ".md": "text/markdown",
    ".txt": "text/plain",
}


def _detect_image(data: bytes) -> tuple[str, str] | None:
    """按魔数判断真实类型，不信任客户端给的 content-type。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", ".webp"
    return None


def _detect_document(data: bytes, filename: str) -> tuple[str, str] | None:
    if data.startswith(b"%PDF"):
        return "application/pdf", ".pdf"
    suffix = Path(filename or "").suffix.lower()
    if suffix in DOC_MEDIA:
        return DOC_MEDIA[suffix], suffix
    if data[:4] == b"PK\x03\x04":
        return "application/zip", ".zip"
    return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _store(
    data: bytes,
    original_name: str,
    media_type: str,
    suffix: str,
    subdir: str,
) -> dict:
    digest = hashlib.sha256(data).hexdigest()
    with db.session() as connection:
        existing = connection.execute(
            "SELECT * FROM assets WHERE sha256 = ?", (digest,)
        ).fetchone()
        if existing is not None:
            record = dict(existing)
            record["deduplicated"] = True
            # 同一份文件被不同用途引用时（课件/学案），显示名以本次上传为准
            if original_name:
                record["original_name"] = original_name
            return record

        asset_id = str(uuid.uuid4())
        relative = (
            Path(subdir) / datetime.now(timezone.utc).strftime("%Y%m") / f"{asset_id}{suffix}"
        )
        target = settings.asset_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        connection.execute(
            """
            INSERT INTO assets (id, stored_path, media_type, size_bytes, sha256,
                                original_name, created_at)
            VALUES (?,?,?,?,?,?,?)
            """,
            (asset_id, relative.as_posix(), media_type, len(data), digest, original_name or None, _now()),
        )
        record = {
            "id": asset_id,
            "stored_path": relative.as_posix(),
            "media_type": media_type,
            "size_bytes": len(data),
            "sha256": digest,
            "original_name": original_name or None,
            "created_at": _now(),
            "deduplicated": False,
        }
    return record


def save(data: bytes, original_name: str = "") -> dict:
    """保存题目配图。"""
    if not data:
        raise ValueError("上传内容为空")
    if len(data) > MAX_BYTES:
        raise ValueError(f"图片超过 {MAX_BYTES // 1024 // 1024} MB 限制")
    detected = _detect_image(data)
    if detected is None:
        raise ValueError("仅支持 PNG / JPEG / GIF / WEBP 图片")
    media_type, suffix = detected
    return _store(data, original_name, media_type, suffix, "questions")


def save_document(data: bytes, original_name: str = "") -> dict:
    """保存课件/导学案等文档（PDF、Office、压缩包、Markdown）。"""
    if not data:
        raise ValueError("上传内容为空")
    if len(data) > MAX_DOC_BYTES:
        raise ValueError(f"文件超过 {MAX_DOC_BYTES // 1024 // 1024} MB 限制")
    detected = _detect_document(data, original_name)
    if detected is None:
        raise ValueError("仅支持 PDF / Office 文档 / 压缩包 / Markdown / 文本")
    media_type, suffix = detected
    return _store(data, original_name, media_type, suffix, "courseware")


def get(asset_id: str) -> dict | None:
    with db.session() as connection:
        row = connection.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    return dict(row) if row else None


def path_of(record: dict) -> Path:
    """返回磁盘绝对路径，并确保没有逃出 asset_dir。"""
    base = settings.asset_dir.resolve()
    target = (base / record["stored_path"]).resolve()
    if base not in target.parents and target != base:
        raise ValueError("资产路径越界")
    return target


def exists(asset_id: str) -> bool:
    record = get(asset_id)
    if record is None:
        return False
    try:
        return path_of(record).is_file()
    except ValueError:
        return False


def public(record: dict) -> dict:
    return {
        "id": record["id"],
        "url": f"/api/assets/{record['id']}",
        "media_type": record["media_type"],
        "size_bytes": record["size_bytes"],
        "sha256": record["sha256"],
        "original_name": record.get("original_name"),
        "deduplicated": bool(record.get("deduplicated")),
    }
