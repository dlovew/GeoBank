"""同步练习生成：按教材某一节，或按勾选的知识点，从已发布题库中配额抽题。

确定性：同一 seed + 同一题库 → 同一份练习，便于复现与对比。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from datetime import datetime, timezone

from . import assets, db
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


def _practice_image(item) -> dict:
    spatial = json.loads(item["spatial_meta_json"]) if item["spatial_meta_json"] else None
    size = assets.display_size_mm(item["asset_id"], spatial)
    return {
        "role": item["role"],
        "asset_id": item["asset_id"],
        "url": f"/api/assets/{item['asset_id']}" if item["asset_id"] else None,
        "file": item["file_path"],
        "width_mm": round(size[0], 1) if size else None,
        "height_mm": round(size[1], 1) if size else None,
        "spatial_meta": spatial,
        "caption": item["caption"],
    }


def _load_published() -> list[dict]:
    with db.session() as connection:
        rows = connection.execute(
            """
            SELECT id, content, answer, analysis, difficulty, question_type, source,
                   source_ref, region, year, content_hash, group_id, group_order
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
            "SELECT question_id, role, asset_id, file_path, caption, spatial_meta_json "
            "FROM question_images ORDER BY question_id, position"
        ):
            images.setdefault(item["question_id"], []).append(_practice_image(item))
        groups: dict[str, dict] = {
            item["id"]: {"material": item["material"], "images": []}
            for item in connection.execute("SELECT id, material FROM question_groups")
        }
        for item in connection.execute(
            "SELECT group_id, role, asset_id, file_path, caption, spatial_meta_json "
            "FROM question_group_images ORDER BY group_id, position"
        ):
            if item["group_id"] in groups:
                groups[item["group_id"]]["images"].append(_practice_image(item))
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
            "region": row["region"] or "",
            "year": row["year"],
            "content_hash": row["content_hash"],
            "codes": codes.get(row["id"], []),
            "options": options.get(row["id"], []),
            "images": images.get(row["id"], []),
            "group_id": row["group_id"],
            "group_order": row["group_order"],
            "group": groups.get(row["group_id"]) if row["group_id"] else None,
        }
        for row in rows
    ]


def _rank_key(seed: str):
    def key(question: dict) -> tuple:
        salt = hashlib.sha256(f"{seed}:{question['id']}".encode()).hexdigest()
        return (-question["best_tier"], -question["score"], salt)

    return key


def _preference_bonus(question: dict, regions: list[str] | None, year_from: int | None) -> int:
    """地区/年份是"优先"而不是硬过滤：命中越多项，排序越靠前。"""
    bonus = 0
    if regions and question.get("region") in regions:
        bonus += 10
    if year_from and (question.get("year") or 0) >= year_from:
        bonus += 5
    return bonus


def _normalize_type_quota(quota: dict[str, int] | None, count: int) -> dict[str, int]:
    allowed = {"单项选择", "综合题"}
    result: dict[str, int] = {}
    for raw, value in (quota or {}).items():
        key = str(raw)
        if key not in allowed:
            raise ValueError(f"不支持的题型：{key}")
        number = int(value)
        if number < 0:
            raise ValueError("题型数量不能为负")
        if number:
            result[key] = result.get(key, 0) + number
    if sum(result.values()) > count:
        raise ValueError(f"题型数量合计不能超过 {count}")
    return result


def _order_by_group(selected: list[dict]) -> list[dict]:
    """同一材料组的题必须相邻，组内按原卷顺序；组外题保持原有相对顺序。"""
    if not any(item.get("group_id") for item in selected):
        return selected
    index = {item["id"]: position for position, item in enumerate(selected)}
    emitted: set[str] = set()
    ordered: list[dict] = []
    for item in selected:
        if item["id"] in emitted:
            continue
        group_id = item.get("group_id")
        if not group_id:
            ordered.append(item)
            emitted.add(item["id"])
            continue
        members = [candidate for candidate in selected if candidate.get("group_id") == group_id]
        members.sort(
            key=lambda candidate: (
                candidate.get("group_order")
                if candidate.get("group_order") is not None
                else 10**9,
                index[candidate["id"]],
            )
        )
        for member in members:
            if member["id"] not in emitted:
                ordered.append(member)
                emitted.add(member["id"])
    return ordered


def availability(
    section_code: str | None,
    knowledge_codes: list[str],
    section_codes: list[str] | None = None,
    regions: list[str] | None = None,
    year_from: int | None = None,
) -> dict:
    targets, details = catalog.target_codes(
        section_code=section_code, section_codes=section_codes, knowledge_codes=knowledge_codes
    )
    buckets = Counter()
    types = Counter()
    region_counts = Counter()
    preferred = 0
    total = 0
    published = _load_published()
    for question in published:
        tiers = [catalog.tier(targets, code) for code in question["codes"]]
        if max(tiers, default=0) == 0:
            continue
        buckets[question["difficulty"]] += 1
        types[question["question_type"]] += 1
        if question.get("region"):
            region_counts[question["region"]] += 1
        if _preference_bonus(question, regions, year_from):
            preferred += 1
        total += 1
    return {
        "target": details,
        "target_codes": sorted(targets),
        "published_total": len(published),
        "matched": total,
        "by_difficulty": {level: buckets.get(level, 0) for level in range(1, 6)},
        "by_type": {key: types.get(key, 0) for key in ("单项选择", "综合题")},
        "by_region": dict(region_counts.most_common()),
        "preferred": preferred,
    }


def generate(
    *,
    section_code: str | None = None,
    section_codes: list[str] | None = None,
    knowledge_codes: list[str] | None = None,
    count: int = 6,
    difficulty_quota: dict[int, int] | None = None,
    question_type_quota: dict[str, int] | None = None,
    regions: list[str] | None = None,
    year_from: int | None = None,
    seed: str = "",
    max_per_code: int = 2,
    include_answers: bool = True,
    exclude_ids: list[str] | None = None,
    whole_groups: bool = False,
) -> dict:
    if not 1 <= count <= MAX_COUNT:
        raise ValueError(f"题目数量必须在 1–{MAX_COUNT} 之间")
    targets, details = catalog.target_codes(
        section_code=section_code,
        section_codes=section_codes,
        knowledge_codes=knowledge_codes or [],
    )

    excluded = set(exclude_ids or [])
    published = _load_published()
    scored: list[dict] = []
    for question in published:
        if question["id"] in excluded:
            continue
        tiers = [catalog.tier(targets, code) for code in question["codes"]]
        best = max(tiers, default=0)
        if best == 0:
            continue
        enriched = dict(question)
        enriched["best_tier"] = best
        enriched["score"] = sum(tiers) + _preference_bonus(question, regions, year_from)
        scored.append(enriched)

    quota = difficulty_quota or default_quota(count)
    quota = {int(level): int(value) for level, value in quota.items() if int(value) > 0}
    if sum(quota.values()) > MAX_COUNT:
        raise ValueError(f"配额总数不能超过 {MAX_COUNT}")
    type_quota = _normalize_type_quota(question_type_quota, count)

    rank = _rank_key(seed or "geobank")
    scored.sort(key=rank)
    selected: list[dict] = []
    used_codes: Counter = Counter()
    used_types: Counter = Counter()

    def pick(pool: list[dict], need: int, enforce_cap: bool) -> int:
        taken = 0
        for candidate in pool:
            if taken >= need:
                break
            if candidate["id"] in {item["id"] for item in selected}:
                continue
            if type_quota and used_types[candidate["question_type"]] >= type_quota.get(
                candidate["question_type"], 0
            ):
                continue
            if enforce_cap and candidate["codes"]:
                if any(used_codes[code] >= max_per_code for code in candidate["codes"]):
                    continue
            selected.append(candidate)
            used_types[candidate["question_type"]] += 1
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

    # 难度配额与题型配额可能把某一档抽空；剩余名额按同一优先顺序补足。
    if type_quota and len(selected) < count:
        remaining = [item for item in scored if item["id"] not in {s["id"] for s in selected}]
        pick(remaining, count - len(selected), enforce_cap=False)

    group_added = 0
    if whole_groups:
        by_group: dict[str, list[dict]] = {}
        for item in published:
            if item["id"] in excluded or not item.get("group_id"):
                continue
            by_group.setdefault(item["group_id"], []).append(item)
        selected_ids = {item["id"] for item in selected}
        for item in list(selected):
            group_id = item.get("group_id")
            if not group_id:
                continue
            for sibling in by_group.get(group_id, []):
                if sibling["id"] in selected_ids:
                    continue
                selected.append(sibling)
                selected_ids.add(sibling["id"])
                group_added += 1

    by_difficulty = Counter(item["difficulty"] for item in selected)
    selected = _order_by_group(selected)
    knowledge_used: dict[str, int] = {}
    for item in selected:
        for code in item["codes"]:
            if code in targets:
                knowledge_used[code] = knowledge_used.get(code, 0) + 1

    title = "AI 组卷"
    sections = details.get("sections") or []
    if len(sections) == 1:
        volume = catalog.volume(sections[0].get("volume_code") or "")
        section_name = sections[0]["name"]
        title = f"{volume.label} · {section_name}" if volume else section_name
    elif len(sections) > 1:
        volume_codes = {section.get("volume_code") for section in sections}
        if len(volume_codes) == 1:
            volume = catalog.volume(next(iter(volume_codes)) or "")
            names = "、".join(section["name"] for section in sections[:3])
            if len(sections) > 3:
                names += f" 等 {len(sections)} 节"
            title = f"{volume.label} · {names}" if volume else names
        else:
            title = f"多节组卷（{len(sections)} 节）"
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
    if type_quota:
        missing_types = {
            key: need - used_types.get(key, 0)
            for key, need in type_quota.items()
            if used_types.get(key, 0) < need
        }
        if missing_types:
            detail = "、".join(f"{key}缺{value}" for key, value in missing_types.items())
            warnings.append(f"题型配额不足（{detail}），题库中该类已发布题不够")
    if group_added:
        warnings.append(
            f"整组抽取：补入同组题目 {group_added} 道，实际生成 {len(selected)} 题"
        )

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
            "group_id": item.get("group_id"),
            "group": item.get("group"),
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
        "filters": {"regions": regions or [], "year_from": year_from, "type_quota": type_quota},
        "questions": questions,
        "stats": {
            "candidates": len(scored),
            "selected": len(selected),
            "by_difficulty": {str(level): by_difficulty.get(level, 0) for level in range(1, 6)},
            "by_type": {key: used_types.get(key, 0) for key in ("单项选择", "综合题")},
            "knowledge_coverage": knowledge_used,
            "shortfall": {str(level): value for level, value in shortfall.items()},
            "group_added": group_added,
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
            "created_at": (record.get("created_at") or "")[:10],
            "knowledge_points": record.get("knowledge_points") or [],
            "knowledge_codes": record.get("knowledge_codes") or [],
            "group_id": entry.get("group_id"),
            "group": record.get("group"),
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
        "created_at": (entry.get("created_at") or "")[:10],
        "knowledge_points": [],
        "knowledge_codes": entry.get("knowledge_codes") or [],
        "group_id": entry.get("group_id"),
        "group": entry.get("group"),
    }


def save(result: dict, title: str | None = None) -> dict:
    """把一次生成结果落库，返回练习记录（含题目快照）。"""
    target = result.get("target") or {}
    sections = target.get("sections") or ([target["section"]] if target.get("section") else [])
    knowledge = target.get("knowledge") or []
    if sections:
        section = sections[0]
        section_codes = [item["code"] for item in sections]
        section_names = [item["name"] for item in sections]
        same_volume = len({item.get("volume_code") for item in sections}) == 1
        unit_code = section.get("unit_code") or "" if len(sections) == 1 else ""
        volume_code = (section.get("volume_code") or "") if same_volume else ""
        volume = catalog.volume(volume_code)
        volume_label = volume.label if volume else ""
        section_name = (
            "、".join(section_names[:3]) + f" 等 {len(section_names)} 节"
            if len(section_names) > 3
            else "、".join(section_names)
        )
        target_kind = "section"
    else:
        section = {}
        section_codes = []
        section_name = None
        unit_code = ""
        volume_code = ""
        volume_label = ""
        target_kind = "knowledge"

    practice_id = str(uuid.uuid4())
    created = _now()
    final_title = (title or result.get("title") or "AI 组卷").strip() or "AI 组卷"
    snapshots = [_snapshot(entry) for entry in result.get("questions", [])]

    with db.session() as connection:
        connection.execute(
            """
            INSERT INTO practices (id, title, target_kind, section_code, section_name,
                                   section_codes_json, unit_code, volume_code, volume_label,
                                   knowledge_codes, seed, quota_json, item_count, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                practice_id,
                final_title,
                target_kind,
                section.get("code"),
                section_name,
                json.dumps(section_codes, ensure_ascii=False),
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
    section_codes = json.loads(row["section_codes_json"] or "[]")
    if not section_codes and row["section_code"]:
        section_codes = [row["section_code"]]
    return {
        "id": row["id"],
        "title": row["title"],
        "target_kind": row["target_kind"],
        "section_code": row["section_code"],
        "section_name": row["section_name"],
        "section_codes": section_codes,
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


def usage_counts(question_ids: list[str]) -> dict[str, int]:
    """每道题被组进多少套练习，用于卷面「被组卷 N 次」。"""
    ids = [qid for qid in question_ids if qid]
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    with db.session() as connection:
        rows = connection.execute(
            f"SELECT question_id, COUNT(DISTINCT practice_id) AS used FROM practice_items "
            f"WHERE question_id IN ({marks}) GROUP BY question_id",
            ids,
        ).fetchall()
    return {row["question_id"]: row["used"] for row in rows}


def question_dates(question_ids: list[str]) -> dict[str, str]:
    """题库里每道题的入库日期，用于补齐旧快照缺失的卷面日期。"""
    ids = [qid for qid in question_ids if qid]
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    with db.session() as connection:
        rows = connection.execute(
            f"SELECT id, created_at FROM questions WHERE id IN ({marks})", ids
        ).fetchall()
    return {row["id"]: (row["created_at"] or "")[:10] for row in rows}


def with_usage(record: dict) -> dict:
    """给快照补上 used_in 与 created_at，渲染层只读快照就能显示组卷次数与日期。"""
    items = record.get("items") or []
    ids = [item["snapshot"].get("question_id") for item in items]
    usage = usage_counts(ids)
    dates = question_dates(ids)
    for item in items:
        snapshot = item["snapshot"]
        question_id = snapshot.get("question_id") or ""
        snapshot["used_in"] = usage.get(question_id, 0)
        if not snapshot.get("created_at"):
            snapshot["created_at"] = dates.get(question_id, "")
    return record


def _replacement_pool(record: dict, snapshot: dict) -> list[dict]:
    """换题候选池：同题型、难度相近、命中同一教材/知识点范围，排除本卷已用与材料题组。"""
    used = {item["snapshot"].get("question_id") for item in record.get("items") or []}
    targets, _ = catalog.target_codes(
        section_code=record.get("section_code"),
        section_codes=record.get("section_codes") or None,
        knowledge_codes=record.get("knowledge_codes") or [],
    )
    want_type = snapshot.get("question_type") or ""
    want_level = snapshot.get("difficulty") or 3

    ranked: list[tuple[int, int, dict]] = []
    for question in _load_published():
        if question["id"] in used or question.get("group_id"):
            continue
        if (question.get("question_type") or "") != want_type:
            continue
        gap = abs((question.get("difficulty") or 3) - want_level)
        if gap > 1:
            continue
        best = max((catalog.tier(targets, code) for code in question["codes"]), default=0)
        if best == 0:
            continue
        ranked.append((gap, -best, question))

    ranked.sort(key=lambda row: (row[0], row[1], row[2]["id"]))
    return [row[2] for row in ranked]


def _item_at(record: dict, position: int) -> dict:
    item = next((entry for entry in record.get("items") or [] if entry["position"] == position), None)
    if item is None:
        raise LookupError("题目不存在")
    return item


def candidates(practice_id: str, position: int, limit: int = 5) -> list[dict]:
    """换题候选：只读，供弹窗里由老师手动挑选。"""
    record = get(practice_id)
    if record is None:
        raise LookupError("练习不存在")
    item = _item_at(record, position)
    if item["snapshot"].get("group_id"):
        raise ValueError("材料题组暂不支持单题替换")
    pool = _replacement_pool(record, item["snapshot"])
    return [_snapshot({"id": question["id"], "group_id": None}) for question in pool[:limit]]


def replace_item(practice_id: str, position: int, question_id: str) -> dict:
    """按用户选中的题目替换；只接受候选池里的题，避免越权换题。"""
    record = get(practice_id)
    if record is None:
        raise LookupError("练习不存在")
    item = _item_at(record, position)
    if item["snapshot"].get("group_id"):
        raise ValueError("材料题组暂不支持单题替换")

    pool = {question["id"] for question in _replacement_pool(record, item["snapshot"])}
    if question_id not in pool:
        raise ValueError("这道题不在可替换范围内，请重新选择")

    replacement = _snapshot({"id": question_id, "group_id": None})
    with db.session() as connection:
        connection.execute(
            "UPDATE practice_items SET question_id=?, snapshot_json=? "
            "WHERE practice_id=? AND position=?",
            (
                replacement.get("question_id"),
                json.dumps(replacement, ensure_ascii=False),
                practice_id,
                position,
            ),
        )
    return {"position": position, "snapshot": replacement}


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
