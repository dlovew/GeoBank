"""题目仓储：写入、编辑、归档、查询、状态流转。所有写入都经过契约校验与内容去重。"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

from . import assets, contract, db
from .catalog import catalog
from .config import CONTRACT_VERSION


class DuplicateQuestion(Exception):
    def __init__(self, existing_id: str) -> None:
        super().__init__(f"内容重复，已存在题目 {existing_id}")
        self.existing_id = existing_id


class InvalidTransition(Exception):
    def __init__(self, current: str, target: str, allowed: set[str]) -> None:
        allowed_text = "、".join(sorted(allowed)) or "无"
        super().__init__(f"不能从 {current} 变为 {target}；当前允许：{allowed_text}")
        self.current = current
        self.target = target


# 审核状态机：draft → reviewed → published → archived；退回回到 draft，归档可恢复。
TRANSITIONS: dict[str, set[str]] = {
    "draft": {"reviewed", "archived"},
    "reviewed": {"published", "draft", "archived"},
    "published": {"archived", "draft"},
    "archived": {"draft"},
}

# 面向界面的动作 → 目标状态
ACTIONS = {
    "approve": "reviewed",
    "publish": "published",
    "reject": "draft",
    "archive": "archived",
    "restore": "draft",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# 材料组：一段材料 + 一组独立题目。材料与材料图只存一份，题目只记 group_id。
# --------------------------------------------------------------------------- #
def _group_payload(record: dict) -> dict | None:
    group = record.get("group")
    if not isinstance(group, dict):
        return None
    material = str(group.get("material") or "").strip()
    if not material:
        return None
    images = group.get("images") if isinstance(group.get("images"), list) else []
    return {"material": material, "images": images}


def _group_hash(payload: dict) -> str:
    module = contract.contract_module()
    images = []
    for image in payload.get("images") or []:
        if not isinstance(image, dict):
            continue
        images.append(
            {
                "role": image.get("role") or "",
                "asset_id": image.get("asset_id") or "",
                "file": image.get("file") or "",
                "caption": module.normalize_text(image.get("caption") or ""),
                "order": image.get("order") or 0,
                "spatial_meta": image.get("spatial_meta") or None,
            }
        )
    blob = json.dumps(
        {"material": module.normalize_text(payload["material"]), "images": images},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _insert_group_images(connection, group_id: str, images: list[dict]) -> None:
    for position, image in enumerate(images, start=1):
        if not isinstance(image, dict):
            continue
        asset_id = image.get("asset_id")
        if asset_id and not assets.exists(asset_id):
            raise ValueError([f"/group/images/{position - 1}/asset_id 引用了不存在的图像资产 {asset_id}"])
        connection.execute(
            """
            INSERT INTO question_group_images (group_id, position, role, file_path, asset_id,
                                               caption, spatial_meta_json)
            VALUES (?,?,?,?,?,?,?)
            """,
            (
                group_id,
                position,
                image.get("role") or "示意图",
                image.get("file"),
                asset_id,
                image.get("caption"),
                json.dumps(image["spatial_meta"], ensure_ascii=False)
                if image.get("spatial_meta")
                else None,
            ),
        )


def _ensure_group(connection, payload: dict) -> str:
    """同材料 + 同组图复用同一组；材料文本归一化后哈希。"""
    digest = _group_hash(payload)
    row = connection.execute(
        "SELECT id FROM question_groups WHERE material_hash=?", (digest,)
    ).fetchone()
    if row:
        return row["id"]
    group_id = str(uuid.uuid4())
    connection.execute(
        "INSERT INTO question_groups (id, material, material_hash, created_at) VALUES (?,?,?,?)",
        (group_id, payload["material"], digest, _now()),
    )
    _insert_group_images(connection, group_id, payload.get("images") or [])
    return group_id


def _update_group(connection, group_id: str, payload: dict) -> None:
    digest = _group_hash(payload)
    clash = connection.execute(
        "SELECT id FROM question_groups WHERE material_hash=? AND id != ?", (digest, group_id)
    ).fetchone()
    if clash:
        raise ValueError(["/group 修改后的材料与另一材料组重复，请分开编辑"])
    connection.execute(
        "UPDATE question_groups SET material=?, material_hash=? WHERE id=?",
        (payload["material"], digest, group_id),
    )
    connection.execute("DELETE FROM question_group_images WHERE group_id=?", (group_id,))
    _insert_group_images(connection, group_id, payload.get("images") or [])


def _cleanup_group(connection, group_id: str | None) -> None:
    if not group_id:
        return
    remaining = connection.execute(
        "SELECT COUNT(*) FROM questions WHERE group_id=?", (group_id,)
    ).fetchone()[0]
    if remaining == 0:
        connection.execute("DELETE FROM question_groups WHERE id=?", (group_id,))


def _next_group_order(connection, group_id: str | None) -> int | None:
    if not group_id:
        return None
    row = connection.execute(
        "SELECT MAX(group_order) FROM questions WHERE group_id=?", (group_id,)
    ).fetchone()
    return int(row[0] or 0) + 1


def _validate(record: dict) -> None:
    errors = contract.structural_errors(record, "import")
    semantic_errors, _warnings = contract.semantic_issues(record)
    errors.extend(semantic_errors)
    if errors:
        raise ValueError(errors)


def _insert_children(connection, question_id: str, record: dict) -> None:
    for position, option in enumerate(record.get("options") or [], start=1):
        connection.execute(
            "INSERT INTO question_options (question_id, label, content, position) VALUES (?,?,?,?)",
            (question_id, option["label"], option["content"], position),
        )
    for position, path in enumerate(record.get("knowledge_points") or [], start=1):
        connection.execute(
            "INSERT INTO question_knowledge_points (question_id, position, path_json, code) VALUES (?,?,?,?)",
            (question_id, position, json.dumps(path, ensure_ascii=False), catalog.code_for_path(path)),
        )
    for position, image in enumerate(record.get("images") or [], start=1):
        asset_id = image.get("asset_id")
        if asset_id and not assets.exists(asset_id):
            raise ValueError([f"/images/{position - 1}/asset_id 引用了不存在的图像资产 {asset_id}"])
        connection.execute(
            """
            INSERT INTO question_images (question_id, position, role, file_path, asset_id,
                                         caption, spatial_meta_json)
            VALUES (?,?,?,?,?,?,?)
            """,
            (
                question_id,
                position,
                image["role"],
                image.get("file"),
                asset_id,
                image.get("caption"),
                json.dumps(image["spatial_meta"], ensure_ascii=False)
                if image.get("spatial_meta")
                else None,
            ),
        )


def _replace_children(connection, question_id: str, record: dict) -> None:
    for table in ("question_options", "question_knowledge_points", "question_images"):
        connection.execute(f"DELETE FROM {table} WHERE question_id = ?", (question_id,))
    _insert_children(connection, question_id, record)


def create(record: dict, status: str = "draft") -> dict:
    """校验 → 去重 → 入库。校验失败抛 ValueError(消息列表)，重复抛 DuplicateQuestion。"""
    _validate(record)
    digest = contract.content_hash(record)
    group_payload = _group_payload(record)
    with db.session() as connection:
        row = connection.execute("SELECT id FROM questions WHERE content_hash = ?", (digest,)).fetchone()
        if row:
            raise DuplicateQuestion(row["id"])
        group_id = _ensure_group(connection, group_payload) if group_payload else None
        group_order = _next_group_order(connection, group_id)
        question_id = str(uuid.uuid4())
        now = _now()
        connection.execute(
            """
            INSERT INTO questions (id, schema_version, content, answer, analysis, difficulty,
                                   question_type, source, source_ref, status, content_hash,
                                   group_id, group_order, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                question_id,
                record.get("schema_version") or CONTRACT_VERSION,
                record["content"],
                record["answer"],
                record.get("analysis") or None,
                int(record["difficulty"]),
                record["question_type"],
                record.get("source") or "手动录入",
                record.get("source_ref") or None,
                status,
                digest,
                group_id,
                group_order,
                now,
                now,
            ),
        )
        _insert_children(connection, question_id, record)
        connection.execute(
            "INSERT INTO review_log (question_id, action, note, created_at) VALUES (?,?,?,?)",
            (question_id, "created", "创建题目", now),
        )
    return get(question_id) or {}


def update(question_id: str, record: dict, note: str = "") -> dict | None:
    """整题覆盖式编辑：改完重算 content_hash，撞题抛 DuplicateQuestion。

    编辑不会重置状态；已发布题被改动后仍为 published，但会写一条 updated 日志，
    提醒需要重新审核（阶段 M2 会把"改动后自动回到 reviewed"接上）。
    """
    existing = get(question_id)
    if existing is None:
        return None
    _validate(record)
    digest = contract.content_hash(record)
    with db.session() as connection:
        clash = connection.execute(
            "SELECT id FROM questions WHERE content_hash = ? AND id != ?", (digest, question_id)
        ).fetchone()
        if clash:
            raise DuplicateQuestion(clash["id"])
        current = connection.execute(
            "SELECT group_id, group_order FROM questions WHERE id=?", (question_id,)
        ).fetchone()
        previous_group = current["group_id"] if current else None
        if "group" not in record:
            # 老客户端/局部更新不带 group 时保持原组，避免静默拆组。
            group_id, group_order = previous_group, current["group_order"]
        else:
            group_payload = _group_payload(record)
            if group_payload and previous_group:
                # 编辑材料：原地更新，组内其他题一并生效。
                _update_group(connection, previous_group, group_payload)
                group_id, group_order = previous_group, current["group_order"]
            elif group_payload:
                group_id = _ensure_group(connection, group_payload)
                group_order = _next_group_order(connection, group_id)
            else:
                group_id, group_order = None, None
        now = _now()
        connection.execute(
            """
            UPDATE questions
               SET content=?, answer=?, analysis=?, difficulty=?, question_type=?,
                   source=?, source_ref=?, schema_version=?, content_hash=?,
                   group_id=?, group_order=?, updated_at=?
             WHERE id=?
            """,
            (
                record["content"],
                record["answer"],
                record.get("analysis") or None,
                int(record["difficulty"]),
                record["question_type"],
                record.get("source") or existing["source"],
                record.get("source_ref") or None,
                record.get("schema_version") or existing["schema_version"],
                digest,
                group_id,
                group_order,
                now,
                question_id,
            ),
        )
        _replace_children(connection, question_id, record)
        if previous_group and previous_group != group_id:
            _cleanup_group(connection, previous_group)
        if existing["status"] == "published":
            # 已发布的题被改动后必须重新过一遍审核，避免"改完直接上课"漏审。
            connection.execute("UPDATE questions SET status='reviewed' WHERE id=?", (question_id,))
        connection.execute(
            "INSERT INTO review_log (question_id, action, note, created_at) VALUES (?,?,?,?)",
            (
                question_id,
                "updated",
                note or ("编辑后需重新审核" if existing["status"] == "published" else "编辑题目"),
                now,
            ),
        )
    return get(question_id)


def delete(question_id: str, hard: bool | None = None) -> dict | None:
    """draft 默认物理删除；其余状态默认归档（保留历史，不再进练习）。"""
    existing = get(question_id)
    if existing is None:
        return None
    if hard is None:
        hard = existing["status"] == "draft"
    with db.session() as connection:
        row = connection.execute(
            "SELECT group_id FROM questions WHERE id=?", (question_id,)
        ).fetchone()
        group_id = row["group_id"] if row else None
        now = _now()
        if hard:
            # 物理删除会级联清掉 review_log，不能再为该题写日志（外键会失败）；
            # 需要留痕时用 soft 删除（归档）。
            connection.execute("DELETE FROM questions WHERE id = ?", (question_id,))
            _cleanup_group(connection, group_id)
            return {"deleted": True, "mode": "hard", "id": question_id}
        connection.execute(
            "UPDATE questions SET status='archived', updated_at=? WHERE id=?", (now, question_id)
        )
        connection.execute(
            "INSERT INTO review_log (question_id, action, note, created_at) VALUES (?,?,?,?)",
            (question_id, "archived", "删除转为归档", now),
        )
    return {"deleted": False, "mode": "archived", "question": get(question_id)}


def import_records(records: list[dict]) -> dict:
    imported: list[dict] = []
    duplicates: list[dict] = []
    invalid: list[dict] = []
    for index, record in enumerate(records, start=1):
        try:
            created = create(record)
            imported.append({"index": index, "id": created["id"], "content": created["content"][:40]})
        except DuplicateQuestion as exc:
            duplicates.append({"index": index, "existing_id": exc.existing_id})
        except ValueError as exc:
            invalid.append({"index": index, "errors": list(exc.args[0]) if exc.args else []})
    return {
        "received": len(records),
        "imported": imported,
        "duplicates": duplicates,
        "invalid": invalid,
        "status_written": "draft",
    }


def _row_to_record(connection, row) -> dict:
    question_id = row["id"]
    options = [
        {"label": item["label"], "content": item["content"]}
        for item in connection.execute(
            "SELECT label, content FROM question_options WHERE question_id=? ORDER BY position",
            (question_id,),
        )
    ]
    point_rows = connection.execute(
        "SELECT path_json, code FROM question_knowledge_points WHERE question_id=? ORDER BY position",
        (question_id,),
    ).fetchall()
    image_rows = connection.execute(
        """
        SELECT i.role, i.file_path, i.asset_id, i.caption, i.spatial_meta_json, a.media_type
          FROM question_images i
          LEFT JOIN assets a ON a.id = i.asset_id
         WHERE i.question_id=? ORDER BY i.position
        """,
        (question_id,),
    ).fetchall()
    record = {
        "id": question_id,
        "schema_version": row["schema_version"],
        "content": row["content"],
        "options": options,
        "answer": row["answer"],
        "analysis": row["analysis"] or "",
        "difficulty": row["difficulty"],
        "question_type": row["question_type"],
        "knowledge_points": [json.loads(item["path_json"]) for item in point_rows],
        "knowledge_codes": [item["code"] for item in point_rows if item["code"]],
        "images": [
            {
                "role": item["role"],
                "file": item["file_path"],
                "asset_id": item["asset_id"],
                "url": f"/api/assets/{item['asset_id']}" if item["asset_id"] else None,
                "media_type": item["media_type"],
                "caption": item["caption"],
                "spatial_meta": json.loads(item["spatial_meta_json"]) if item["spatial_meta_json"] else None,
            }
            for item in image_rows
        ],
        "source": row["source"],
        "source_ref": row["source_ref"] or "",
        "status": row["status"],
        "content_hash": row["content_hash"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    group_id = row["group_id"]
    if group_id:
        group_row = connection.execute(
            "SELECT material FROM question_groups WHERE id=?", (group_id,)
        ).fetchone()
        if group_row:
            group_images = connection.execute(
                """
                SELECT i.role, i.file_path, i.asset_id, i.caption, i.spatial_meta_json, a.media_type
                  FROM question_group_images i
                  LEFT JOIN assets a ON a.id = i.asset_id
                 WHERE i.group_id=? ORDER BY i.position
                """,
                (group_id,),
            ).fetchall()
            record["group"] = {
                "material": group_row["material"],
                "images": [
                    {
                        "role": item["role"],
                        "file": item["file_path"],
                        "asset_id": item["asset_id"],
                        "url": f"/api/assets/{item['asset_id']}" if item["asset_id"] else None,
                        "media_type": item["media_type"],
                        "caption": item["caption"],
                        "spatial_meta": json.loads(item["spatial_meta_json"])
                        if item["spatial_meta_json"]
                        else None,
                    }
                    for item in group_images
                ],
            }
    return record


def get(question_id: str) -> dict | None:
    with db.session() as connection:
        row = connection.execute("SELECT * FROM questions WHERE id=?", (question_id,)).fetchone()
        if row is None:
            return None
        return _row_to_record(connection, row)


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_questions(
    status: str | None = None,
    knowledge_code: str | None = None,
    knowledge_codes: list[str] | None = None,
    knowledge_mode: str = "any",
    q: str | None = None,
    difficulty_min: int | None = None,
    difficulty_max: int | None = None,
    question_type: str | None = None,
    source: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """组合检索。知识点匹配包含子节点（code = X 或 X.%），多个知识点可按 any/all。"""
    codes = [code for code in (knowledge_codes or []) if code]
    if knowledge_code:
        codes.append(knowledge_code)

    where, params = [], []
    if status:
        where.append("q.status = ?")
        params.append(status)
    if question_type:
        where.append("q.question_type = ?")
        params.append(question_type)
    if source:
        where.append("q.source = ?")
        params.append(source)
    if difficulty_min is not None:
        where.append("q.difficulty >= ?")
        params.append(int(difficulty_min))
    if difficulty_max is not None:
        where.append("q.difficulty <= ?")
        params.append(int(difficulty_max))
    if q and q.strip():
        pattern = _like(q.strip())
        where.append(
            "(q.content LIKE ? ESCAPE '\\' OR IFNULL(q.analysis,'') LIKE ? ESCAPE '\\' "
            " OR IFNULL(q.source_ref,'') LIKE ? ESCAPE '\\' OR q.source LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern] * 4)
    if codes:
        clauses = []
        for code in codes:
            clauses.append(
                "EXISTS (SELECT 1 FROM question_knowledge_points k WHERE k.question_id=q.id "
                "AND (k.code = ? OR k.code LIKE ?))"
            )
            params.extend([code, f"{code}.%"])
        joiner = " AND " if knowledge_mode == "all" else " OR "
        where.append("(" + joiner.join(clauses) + ")")

    clause = f"WHERE {' AND '.join(where)}" if where else ""
    with db.session() as connection:
        total = connection.execute(f"SELECT COUNT(*) FROM questions q {clause}", params).fetchone()[0]
        rows = connection.execute(
            f"SELECT * FROM questions q {clause} ORDER BY q.created_at DESC, q.id DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        items = [_row_to_record(connection, row) for row in rows]
        status_counts = {
            item["status"]: item["n"]
            for item in connection.execute(
                "SELECT status, COUNT(*) AS n FROM questions GROUP BY status"
            )
        }
    return {
        "total": total,
        "items": items,
        "limit": limit,
        "offset": offset,
        "status_counts": status_counts,
        "filters": {
            "status": status,
            "q": q or "",
            "knowledge_codes": codes,
            "knowledge_mode": knowledge_mode,
            "difficulty_min": difficulty_min,
            "difficulty_max": difficulty_max,
            "question_type": question_type,
            "source": source,
        },
    }


def set_status(question_id: str, status: str, note: str = "") -> dict | None:
    """状态流转，非法跳转抛 InvalidTransition（上层转 409）。"""
    if status not in TRANSITIONS:
        raise ValueError(f"非法状态：{status}")
    with db.session() as connection:
        row = connection.execute("SELECT status FROM questions WHERE id=?", (question_id,)).fetchone()
        if row is None:
            return None
        current = row["status"]
        if status != current and status not in TRANSITIONS[current]:
            raise InvalidTransition(current, status, TRANSITIONS[current])
        now = _now()
        connection.execute(
            "UPDATE questions SET status=?, updated_at=? WHERE id=?",
            (status, now, question_id),
        )
        connection.execute(
            "INSERT INTO review_log (question_id, action, note, created_at) VALUES (?,?,?,?)",
            (question_id, status, note or "", now),
        )
    return get(question_id)


def review(question_id: str, action: str, note: str = "") -> dict | None:
    """按语义动作流转：approve / publish / reject / archive / restore。"""
    if action not in ACTIONS:
        raise ValueError(f"未知的审核动作：{action}")
    if action == "reject" and not note.strip():
        raise ValueError("退回必须写明原因")
    return set_status(question_id, ACTIONS[action], note)


def review_log(question_id: str) -> list[dict]:
    with db.session() as connection:
        rows = connection.execute(
            "SELECT action, note, created_at FROM review_log WHERE question_id=? ORDER BY id",
            (question_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def bulk_transition(from_status: str, to_status: str, note: str) -> dict:
    with db.session() as connection:
        rows = connection.execute(
            "SELECT id FROM questions WHERE status=?", (from_status,)
        ).fetchall()
    ids = [row["id"] for row in rows]
    done, skipped = [], []
    for question_id in ids:
        try:
            set_status(question_id, to_status, note)
            done.append(question_id)
        except InvalidTransition:
            skipped.append(question_id)
    return {"from": from_status, "to": to_status, "changed": len(done), "skipped": len(skipped)}


def bulk_publish(question_ids: list[str] | None = None) -> dict:
    """批量发布：draft 先转 reviewed 再转 published，两步都落日志。"""
    with db.session() as connection:
        if question_ids:
            rows = connection.execute(
                f"SELECT id FROM questions WHERE id IN ({','.join('?' * len(question_ids))})",
                question_ids,
            ).fetchall()
        else:
            rows = connection.execute("SELECT id FROM questions WHERE status='draft'").fetchall()
        ids = [row["id"] for row in rows]
    published: list[str] = []
    failed: list[dict] = []
    for question_id in ids:
        try:
            record = get(question_id)
            if record and record["status"] == "draft":
                set_status(question_id, "reviewed", "批量发布：审核通过")
            set_status(question_id, "published", "批量发布")
            published.append(question_id)
        except (InvalidTransition, ValueError) as exc:
            failed.append({"id": question_id, "error": str(exc)})
    return {"published": len(published), "ids": published, "failed": failed}
