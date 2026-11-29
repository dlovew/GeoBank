"""同步练习生成：按教材某一节，或按勾选的知识点，从已发布题库中配额抽题。

确定性：同一 seed + 同一题库 → 同一份练习，便于复现与对比。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from datetime import datetime, timezone

from . import db
from .catalog import catalog

DEFAULT_RATIO = {1: 0.20, 2: 0.30, 3: 0.30, 4: 0.15, 5: 0.05}
MAX_COUNT = 50


def default_quota(count: int) -> dict[int, int]:
    quota = {level: int(count * ratio) for level, ratio in DEFAULT_RATIO.items()}
    remainder = count - sum(quota.values())
    leftovers = sorted(
        DEFAULT_RATIO, key=lambda level: (-(count * DEFAULT_RATIO[level] % 1), level)
    )
    for level in leftovers[:remainder]:
        quota[level] += 1
    return quota


def _load_published() -> list[dict]:
    with db.session() as connection:
        rows = connection.execute(
            """
            SELECT id, content, answer, analysis, difficulty, question_type, source,
                   source_ref, content_hash
            FROM questions WHERE status = 'published'
            """
        ).fetchall()
        if not rows:
            return []
        codes: dict[str, list[str]] = {row["id"]: [] for row in rows}
        for item in connection.execute(
            "SELECT question_id, code FROM question_knowledge_points WHERE code IS NOT NULL"
        ):
            codes.setdefault(item["question_id"], []).append(item["code"])
        options: dict[str, list[dict]] = {row["id"]: [] for row in rows}
        for item in connection.execute(
            "SELECT question_id, label, content FROM question_options ORDER BY question_id, position"
        ):
            options.setdefault(item["question_id"], []).append(
                {"label": item["label"], "content": item["content"]}
            )
        images: dict[str, list[dict]] = {row["id"]: [] for row in rows}
        for item in connection.execute(
            "SELECT question_id, role, asset_id, file_path, caption FROM question_images ORDER BY question_id, position"
        ):
            images.setdefault(item["question_id"], []).append(
                {
                    "role": item["role"],
                    "asset_id": item["asset_id"],
                    "url": f"/api/assets/{item['asset_id']}" if item["asset_id"] else None,
                    "file": item["file_path"],
                    "caption": item["caption"],
                }
            )
    return [
        {
            "id": row["id"],
            "content": row["content"],
            "answer": row["answer"],
            "analysis": row["analysis"] or "",
            "difficulty": row["difficulty"],
            "question_type": row["question_type"],
            "source": row["source"],
            "source_ref": row["source_ref"] or "",
            "content_hash": row["content_hash"],
            "codes": codes.get(row["id"], []),
            "options": options.get(row["id"], []),
            "images": images.get(row["id"], []),
        }
        for row in rows
    ]


def _rank_key(seed: str):
    def key(question: dict) -> tuple:
        salt = hashlib.sha256(f"{seed}:{question['id']}".encode()).hexdigest()
        return (-question["best_tier"], -question["score"], salt)

    return key


def availability(section_code: str | None, knowledge_codes: list[str]) -> dict:
    targets, details = catalog.target_codes(
        section_code=section_code, knowledge_codes=knowledge_codes
    )
    buckets = Counter()
    total = 0
    published = _load_published()
    for question in published:
        tiers = [catalog.tier(targets, code) for code in question["codes"]]
        if max(tiers, default=0) == 0:
            continue
        buckets[question["difficulty"]] += 1
        total += 1
    return {
        "target": details,
        "target_codes": sorted(targets),
        "published_total": len(published),
        "matched": total,
        "by_difficulty": {level: buckets.get(level, 0) for level in range(1, 6)},
    }


def generate(
    *,
    section_code: str | None = None,
    knowledge_codes: list[str] | None = None,
    count: int = 6,
    difficulty_quota: dict[int, int] | None = None,
    seed: str = "",
    max_per_code: int = 2,
    include_answers: bool = True,
    exclude_ids: list[str] | None = None,
) -> dict:
    if not 1 <= count <= MAX_COUNT:
        raise ValueError(f"题目数量必须在 1–{MAX_COUNT} 之间")
    targets, details = catalog.target_codes(
        section_code=section_code, knowledge_codes=knowledge_codes or []
    )

    excluded = set(exclude_ids or [])
    scored: list[dict] = []
    for question in _load_published():
        if question["id"] in excluded:
            continue
        tiers = [catalog.tier(targets, code) for code in question["codes"]]
        best = max(tiers, default=0)
        if best == 0:
            continue
        enriched = dict(question)
        enriched["best_tier"] = best
        enriched["score"] = sum(tiers)
        scored.append(enriched)

    quota = difficulty_quota or default_quota(count)
    quota = {int(level): int(value) for level, value in quota.items() if int(value) > 0}
    if sum(quota.values()) > MAX_COUNT:
        raise ValueError(f"配额总数不能超过 {MAX_COUNT}")

    rank = _rank_key(seed or "geobank")
    scored.sort(key=rank)
    selected: list[dict] = []
    used_codes: Counter = Counter()

    def pick(pool: list[dict], need: int, enforce_cap: bool) -> int:
        taken = 0
        for candidate in pool:
            if taken >= need:
                break
            if candidate["id"] in {item["id"] for item in selected}:
                continue
            if enforce_cap and candidate["codes"]:
                if any(used_codes[code] >= max_per_code for code in candidate["codes"]):
                    continue
            selected.append(candidate)
            for code in candidate["codes"]:
                used_codes[code] += 1
            taken += 1
        return taken

    filled: dict[int, int] = {}
    for level, need in sorted(quota.items()):
        pool = [item for item in scored if item["difficulty"] == level]
        taken = pick(pool, need, enforce_cap=True)
        if taken < need:
            taken += pick(pool, need - taken, enforce_cap=False)
        filled[level] = taken

    # 某档不够时，用最相关且难度最接近的题补齐，并在结果里如实报告
    shortfall = {
        level: need - filled.get(level, 0) for level, need in quota.items() if filled.get(level, 0) < need
    }
    filled_from_adjacent = 0
    if shortfall and sum(shortfall.values()) > 0:
        remaining = [item for item in scored if item["id"] not in {s["id"] for s in selected}]
        remaining.sort(
            key=lambda item: (
                min(abs(item["difficulty"] - level) for level in shortfall),
                -item["best_tier"],
                -item["score"],
            )
        )
        before = len(selected)
        pick(remaining, sum(shortfall.values()), enforce_cap=False)
        filled_from_adjacent = len(selected) - before

    by_difficulty = Counter(item["difficulty"] for item in selected)
    knowledge_used: dict[str, int] = {}
    for item in selected:
        for code in item["codes"]:
            if code in targets:
                knowledge_used[code] = knowledge_used.get(code, 0) + 1

    title = "同步练习"
    if details.get("section"):
        volume = catalog.volume(details["section"].get("volume_code") or "")
        section_name = details["section"]["name"]
        title = f"{volume.label} · {section_name}" if volume else section_name
    elif details.get("knowledge"):
        title = "知识点专项：" + "、".join(item["name"] for item in details["knowledge"])

    warnings: list[str] = []
    if not scored:
        warnings.append("题库中没有与该节/知识点匹配的已发布题目，先导入题目并发布后再生成")
    elif shortfall:
        detail = "、".join(f"难度{k}缺{v}" for k, v in shortfall.items())
        missing = sum(shortfall.values()) - filled_from_adjacent
        if missing > 0:
            warnings.append(
                f"部分难度题量不足（{detail}），题库可选题也不够，实际生成 "
                f"{len(selected)}/{sum(quota.values())} 题"
            )
        else:
            warnings.append(f"部分难度题量不足（{detail}），已用相邻难度补齐")

    questions = []
    for index, item in enumerate(selected, start=1):
        entry = {
            "number": index,
            "id": item["id"],
            "content": item["content"],
            "options": item["options"],
            "images": item["images"],
            "question_type": item["question_type"],
            "difficulty": item["difficulty"],
            "source_ref": item["source_ref"],
            "knowledge_codes": item["codes"],
        }
        if include_answers:
            entry["answer"] = item["answer"]
            entry["analysis"] = item["analysis"]
        questions.append(entry)

    return {
        "title": title,
        "target": details,
        "seed": seed,
        "quota": {str(level): value for level, value in quota.items()},
        "questions": questions,
        "stats": {
            "candidates": len(scored),
            "selected": len(selected),
            "by_difficulty": {str(level): by_difficulty.get(level, 0) for level in range(1, 6)},
            "knowledge_coverage": knowledge_used,
            "shortfall": {str(level): value for level, value in shortfall.items()},
        },
        "warnings": warnings,
    }


# --------------------------------------------------------------------------- #
# 练习持久化：保存的是"题目快照"，日后改题或删题都不影响历史练习
# --------------------------------------------------------------------------- #
def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _snapshot(entry: dict) -> dict:
    from . import questions  # 局部导入避免循环依赖

    record = questions.get(entry["id"])
    if record:
        return {
            "question_id": record["id"],
            "content": record["content"],
            "options": record["options"],
            "images": record["images"],
            "answer": record["answer"],
            "analysis": record.get("analysis") or "",
            "difficulty": record["difficulty"],
            "question_type": record["question_type"],
            "source_ref": record.get("source_ref") or "",
            "knowledge_points": record.get("knowledge_points") or [],
            "knowledge_codes": record.get("knowledge_codes") or [],
        }
    return {
        "question_id": entry.get("id"),
        "content": entry.get("content", ""),
        "options": entry.get("options") or [],
        "images": entry.get("images") or [],
        "answer": entry.get("answer", ""),
        "analysis": entry.get("analysis", ""),
        "difficulty": entry.get("difficulty", 3),
        "question_type": entry.get("question_type", ""),
        "source_ref": entry.get("source_ref", ""),
        "knowledge_points": [],
        "knowledge_codes": entry.get("knowledge_codes") or [],
    }


def save(result: dict, title: str | None = None) -> dict:
    """把一次生成结果落库，返回练习记录（含题目快照）。"""
    target = result.get("target") or {}
    section = target.get("section") or {}
    knowledge = target.get("knowledge") or []
    if section:
        unit_code = section.get("unit_code") or ""
        volume_code = section.get("volume_code") or ""
        volume = catalog.volume(volume_code)
        volume_label = volume.label if volume else ""
        target_kind = "section"
    else:
        unit_code = ""
        volume_code = ""
        volume_label = ""
        target_kind = "knowledge"

    practice_id = str(uuid.uuid4())
    created = _now()
    final_title = (title or result.get("title") or "同步练习").strip() or "同步练习"
    snapshots = [_snapshot(entry) for entry in result.get("questions", [])]

    with db.session() as connection:
        connection.execute(
            """
            INSERT INTO practices (id, title, target_kind, section_code, section_name,
                                   unit_code, volume_code, volume_label, knowledge_codes,
                                   seed, quota_json, item_count, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                practice_id,
                final_title,
                target_kind,
                section.get("code"),
                section.get("name"),
                unit_code,
                volume_code,
                volume_label,
                json.dumps([item["code"] for item in knowledge], ensure_ascii=False),
                result.get("seed") or "",
                json.dumps(result.get("quota") or {}, ensure_ascii=False),
                len(snapshots),
                created,
            ),
        )
        for position, snapshot in enumerate(snapshots, start=1):
            connection.execute(
                """INSERT INTO practice_items (practice_id, position, question_id, snapshot_json)
                   VALUES (?,?,?,?)""",
                (
                    practice_id,
                    position,
                    snapshot.get("question_id"),
                    json.dumps(snapshot, ensure_ascii=False),
                ),
            )
    return get(practice_id) or {}


def get(practice_id: str) -> dict | None:
    with db.session() as connection:
        row = connection.execute("SELECT * FROM practices WHERE id=?", (practice_id,)).fetchone()
        if row is None:
            return None
        items = [
            {"position": item["position"], "snapshot": json.loads(item["snapshot_json"])}
            for item in connection.execute(
                "SELECT position, snapshot_json FROM practice_items WHERE practice_id=? ORDER BY position",
                (practice_id,),
            )
        ]
    return {
        "id": row["id"],
        "title": row["title"],
        "target_kind": row["target_kind"],
        "section_code": row["section_code"],
        "section_name": row["section_name"],
        "unit_code": row["unit_code"],
        "volume_code": row["volume_code"],
        "volume_label": row["volume_label"],
        "knowledge_codes": json.loads(row["knowledge_codes"] or "[]"),
        "seed": row["seed"],
        "quota": json.loads(row["quota_json"] or "{}"),
        "item_count": row["item_count"],
        "created_at": row["created_at"],
        "items": items,
    }


def list_practices(limit: int = 50, offset: int = 0) -> dict:
    with db.session() as connection:
        total = connection.execute("SELECT COUNT(*) FROM practices").fetchone()[0]
        rows = connection.execute(
            """SELECT id, title, target_kind, section_name, volume_label, item_count, created_at
                 FROM practices ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?""",
            (limit, offset),
        ).fetchall()
    return {
        "total": total,
        "items": [dict(row) for row in rows],
        "limit": limit,
        "offset": offset,
    }


def delete(practice_id: str) -> bool:
    with db.session() as connection:
        cursor = connection.execute("DELETE FROM practices WHERE id=?", (practice_id,))
        return cursor.rowcount > 0
