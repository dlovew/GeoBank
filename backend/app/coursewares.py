"""课件 / 导学案仓储：按教材节挂载，文件走 assets 表。

一个课件条目可以带多个文件（课件 pptx + 导学案 docx + 学生版 pdf 等），
文件元数据存在 files_json 里，磁盘文件由 assets 统一管理。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from . import assets, db
from .catalog import catalog

KINDS = ("课件", "导学案", "教案", "素材")


class InvalidKind(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _section_context(section_code: str) -> dict:
    if not section_code:
        return {"section_name": None, "unit_code": None, "volume_code": None, "volume_label": None}
    section = catalog.section(section_code)
    if section is None:
        raise KeyError(f"未知的节 code：{section_code}")
    volume_code = catalog.volume_of_section(section_code)
    volume = catalog.volume(volume_code)
    return {
        "section_name": section.name,
        "unit_code": section.unit_code,
        "volume_code": volume_code,
        "volume_label": volume.label if volume else None,
    }


def create(title: str, kind: str, file_assets: list[dict], section_code: str = "",
           tags: str = "", note: str = "") -> dict:
    title = (title or "").strip()
    if not title:
        raise ValueError("标题不能为空")
    if kind not in KINDS:
        raise InvalidKind(f"类型只支持：{'、'.join(KINDS)}")
    if not file_assets:
        raise ValueError("至少要上传一个文件")

    context = _section_context(section_code)
    files = [
        {
            "asset_id": record["id"],
            "name": record.get("original_name") or record["id"],
            "media_type": record["media_type"],
            "size_bytes": record["size_bytes"],
        }
        for record in file_assets
    ]
    courseware_id = str(uuid.uuid4())
    now = _now()
    with db.session() as connection:
        connection.execute(
            """
            INSERT INTO coursewares (id, title, kind, section_code, section_name, unit_code,
                                     volume_code, volume_label, tags, note, files_json,
                                     status, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                courseware_id,
                title,
                kind,
                section_code or None,
                context["section_name"],
                context["unit_code"],
                context["volume_code"],
                context["volume_label"],
                (tags or "").strip(),
                (note or "").strip() or None,
                json.dumps(files, ensure_ascii=False),
                "active",
                now,
                now,
            ),
        )
    return get(courseware_id) or {}


def _row_to_record(row) -> dict:
    files = json.loads(row["files_json"] or "[]")
    return {
        "id": row["id"],
        "title": row["title"],
        "kind": row["kind"],
        "section_code": row["section_code"] or "",
        "section_name": row["section_name"] or "",
        "unit_code": row["unit_code"] or "",
        "volume_code": row["volume_code"] or "",
        "volume_label": row["volume_label"] or "",
        "tags": row["tags"] or "",
        "note": row["note"] or "",
        "status": row["status"],
        "files": files,
        "file_count": len(files),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get(courseware_id: str) -> dict | None:
    with db.session() as connection:
        row = connection.execute(
            "SELECT * FROM coursewares WHERE id = ?", (courseware_id,)
        ).fetchone()
    return _row_to_record(row) if row else None


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_coursewares(
    section_code: str | None = None,
    kind: str | None = None,
    q: str | None = None,
    status: str | None = "active",
    limit: int = 50,
    offset: int = 0,
) -> dict:
    where, params = [], []
    if section_code:
        where.append("section_code = ?")
        params.append(section_code)
    if kind:
        where.append("kind = ?")
        params.append(kind)
    if status:
        where.append("status = ?")
        params.append(status)
    if q and q.strip():
        pattern = _like(q.strip())
        where.append("(title LIKE ? ESCAPE '\\' OR IFNULL(tags,'') LIKE ? ESCAPE '\\' OR IFNULL(note,'') LIKE ? ESCAPE '\\')")
        params.extend([pattern] * 3)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    with db.session() as connection:
        total = connection.execute(
            f"SELECT COUNT(*) FROM coursewares {clause}", params
        ).fetchone()[0]
        rows = connection.execute(
            f"SELECT * FROM coursewares {clause} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    return {
        "total": total,
        "items": [_row_to_record(row) for row in rows],
        "limit": limit,
        "offset": offset,
    }


def update(courseware_id: str, payload: dict) -> dict | None:
    current = get(courseware_id)
    if current is None:
        return None
    title = (payload.get("title") or current["title"]).strip()
    kind = payload.get("kind") or current["kind"]
    if kind not in KINDS:
        raise InvalidKind(f"类型只支持：{'、'.join(KINDS)}")
    section_code = payload.get("section_code", current["section_code"])
    context = _section_context(section_code) if section_code else {
        "section_name": None, "unit_code": None, "volume_code": None, "volume_label": None
    }
    with db.session() as connection:
        connection.execute(
            """
            UPDATE coursewares
               SET title=?, kind=?, section_code=?, section_name=?, unit_code=?,
                   volume_code=?, volume_label=?, tags=?, note=?, updated_at=?
             WHERE id=?
            """,
            (
                title,
                kind,
                section_code or None,
                context["section_name"],
                context["unit_code"],
                context["volume_code"],
                context["volume_label"],
                (payload.get("tags") if payload.get("tags") is not None else current["tags"]) or "",
                (payload.get("note") if payload.get("note") is not None else current["note"]) or None,
                _now(),
                courseware_id,
            ),
        )
    return get(courseware_id)


def attach_files(courseware_id: str, records: list[dict]) -> dict | None:
    current = get(courseware_id)
    if current is None:
        return None
    files = current["files"]
    for record in records:
        files.append(
            {
                "asset_id": record["id"],
                "name": record.get("original_name") or record["id"],
                "media_type": record["media_type"],
                "size_bytes": record["size_bytes"],
            }
        )
    with db.session() as connection:
        connection.execute(
            "UPDATE coursewares SET files_json=?, updated_at=? WHERE id=?",
            (json.dumps(files, ensure_ascii=False), _now(), courseware_id),
        )
    return get(courseware_id)


def delete(courseware_id: str) -> bool:
    """删除条目（磁盘文件保留在 assets 中，避免影响其他条目对同一文件的引用）。"""
    with db.session() as connection:
        cursor = connection.execute("DELETE FROM coursewares WHERE id = ?", (courseware_id,))
        return cursor.rowcount > 0


def file_at(courseware: dict, index: int) -> dict:
    files = courseware.get("files") or []
    if index < 0 or index >= len(files):
        raise KeyError(f"文件序号越界：{index}")
    asset_id = files[index]["asset_id"]
    record = assets.get(asset_id)
    if record is None:
        raise FileNotFoundError("文件记录不存在")
    return {**files[index], "record": record}
