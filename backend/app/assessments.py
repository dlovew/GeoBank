"""班级学情：导入批阅结果、统计知识点掌握度、生成针对性练习。

设计前提（用户确认）：**不做在线答题**，输入是老师已经批阅完的结果文件。
一条记录 = 某个学生在某道题上对/错；题目来自一份已保存的练习（快照里有知识点与难度）。
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from collections import defaultdict
from datetime import datetime, timezone

from . import db, practice

WEAK_THRESHOLD = 0.6

STUDENT_ALIASES = {"学号", "学生", "姓名", "student", "student_id", "student_ref", "id"}
QUESTION_ALIASES = {"题号", "题目", "question", "question_no", "no", "序号"}
CORRECT_ALIASES = {"对错", "是否正确", "correct", "is_correct", "结果", "judge"}
SCORE_ALIASES = {"得分", "score", "分数", "points"}

TRUE_VALUES = {"1", "true", "yes", "y", "对", "正确", "√", "✓", "t", "是"}
FALSE_VALUES = {"0", "false", "no", "n", "错", "错误", "×", "x", "f", "否"}


class AssessmentError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_correct(value: str) -> bool | None:
    text = str(value or "").strip().lower()
    if text in TRUE_VALUES:
        return True
    if text in FALSE_VALUES:
        return False
    try:
        return float(text) > 0
    except ValueError:
        return None


def parse_rows(data: bytes, filename: str) -> list[dict]:
    """CSV / JSON → [{student_ref, question_no, correct, score}]。"""
    text = data.decode("utf-8-sig", errors="replace").strip()
    if not text:
        raise AssessmentError("文件为空")

    if filename.lower().endswith(".json") or text.startswith("["):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AssessmentError(f"JSON 解析失败：{exc.msg}")
        if isinstance(payload, dict) and isinstance(payload.get("items"), list):
            payload = payload["items"]
        if not isinstance(payload, list):
            raise AssessmentError("JSON 顶层必须是数组或 {items: [...]}")
        rows = []
        for index, item in enumerate(payload, start=1):
            if not isinstance(item, dict):
                raise AssessmentError(f"第 {index} 条不是对象")
            student = item.get("student") or item.get("student_ref") or item.get("学号") or item.get("姓名")
            number = item.get("question_no") or item.get("题号") or item.get("question")
            correct = item.get("correct")
            if correct is None and item.get("score") is not None:
                correct = float(item["score"]) > 0
            if student is None or number is None or correct is None:
                raise AssessmentError(f"第 {index} 条缺少学号/题号/对错")
            rows.append(
                {
                    "student_ref": str(student).strip(),
                    "question_no": int(number),
                    "correct": bool(correct) if isinstance(correct, bool) else _normalize_correct(correct),
                    "score": float(item["score"]) if item.get("score") is not None else None,
                }
            )
        return rows

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise AssessmentError("CSV 没有表头")
    mapping = {}
    for field in reader.fieldnames:
        key = (field or "").strip()
        lowered = key.lower()
        if lowered in STUDENT_ALIASES or key in STUDENT_ALIASES:
            mapping["student"] = field
        elif lowered in QUESTION_ALIASES or key in QUESTION_ALIASES:
            mapping["question"] = field
        elif lowered in CORRECT_ALIASES or key in CORRECT_ALIASES:
            mapping["correct"] = field
        elif lowered in SCORE_ALIASES or key in SCORE_ALIASES:
            mapping["score"] = field
    if "student" not in mapping or "question" not in mapping:
        raise AssessmentError("CSV 需要「学号」和「题号」两列（也接受 student / question 表头）")
    if "correct" not in mapping and "score" not in mapping:
        raise AssessmentError("CSV 需要「对错」或「得分」列")

    rows = []
    for line_no, row in enumerate(reader, start=2):
        student = str(row.get(mapping["student"]) or "").strip()
        number = str(row.get(mapping["question"]) or "").strip()
        if not student and not number:
            continue
        if not student or not number:
            raise AssessmentError(f"第 {line_no} 行缺少学号或题号")
        try:
            question_no = int(float(number))
        except ValueError:
            raise AssessmentError(f"第 {line_no} 行题号不是数字：{number}")
        score = None
        if "score" in mapping and str(row.get(mapping["score"]) or "").strip():
            try:
                score = float(row[mapping["score"]])
            except ValueError:
                raise AssessmentError(f"第 {line_no} 行得分不是数字")
        if "correct" in mapping and str(row.get(mapping["correct"]) or "").strip():
            correct = _normalize_correct(row[mapping["correct"]])
            if correct is None:
                raise AssessmentError(f"第 {line_no} 行对错无法识别：{row[mapping['correct']]}")
        elif score is not None:
            correct = score > 0
        else:
            raise AssessmentError(f"第 {line_no} 行没有对错或得分")
        rows.append(
            {"student_ref": student, "question_no": question_no, "correct": correct, "score": score}
        )
    return rows


def create(
    practice_id: str,
    rows: list[dict],
    title: str = "",
    class_name: str = "",
    source_filename: str = "",
) -> dict:
    record = practice.get(practice_id)
    if record is None:
        raise KeyError(f"练习不存在：{practice_id}")
    total_items = record["item_count"]
    if not rows:
        raise AssessmentError("没有解析到任何批阅记录")

    invalid = [row["question_no"] for row in rows if not 1 <= row["question_no"] <= total_items]
    if invalid:
        raise AssessmentError(
            f"题号超出范围：{sorted(set(invalid))[:5]}，该练习只有 {total_items} 题"
        )

    students = sorted({row["student_ref"] for row in rows})
    assessment_id = str(uuid.uuid4())
    with db.session() as connection:
        connection.execute(
            """
            INSERT INTO assessments (id, practice_id, title, class_name, source_filename,
                                     student_count, item_count, created_at)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                assessment_id,
                practice_id,
                (title or record["title"] or "学情分析").strip(),
                (class_name or "").strip() or None,
                source_filename or None,
                len(students),
                len(rows),
                _now(),
            ),
        )
        for row in rows:
            connection.execute(
                """
                INSERT OR REPLACE INTO assessment_items
                    (assessment_id, student_ref, question_no, correct, score)
                VALUES (?,?,?,?,?)
                """,
                (
                    assessment_id,
                    row["student_ref"],
                    row["question_no"],
                    1 if row["correct"] else 0,
                    row["score"],
                ),
            )
    return get(assessment_id) or {}


def _row_to_assessment(row) -> dict:
    return {
        "id": row["id"],
        "practice_id": row["practice_id"] or "",
        "title": row["title"],
        "class_name": row["class_name"] or "",
        "source_filename": row["source_filename"] or "",
        "student_count": row["student_count"],
        "item_count": row["item_count"],
        "created_at": row["created_at"],
    }


def get(assessment_id: str) -> dict | None:
    with db.session() as connection:
        row = connection.execute(
            "SELECT * FROM assessments WHERE id=?", (assessment_id,)
        ).fetchone()
    return _row_to_assessment(row) if row else None


def list_assessments(limit: int = 30, offset: int = 0) -> dict:
    with db.session() as connection:
        total = connection.execute("SELECT COUNT(*) FROM assessments").fetchone()[0]
        rows = connection.execute(
            "SELECT * FROM assessments ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
    return {
        "total": total,
        "items": [_row_to_assessment(row) for row in rows],
        "limit": limit,
        "offset": offset,
    }


def delete(assessment_id: str) -> bool:
    with db.session() as connection:
        cursor = connection.execute("DELETE FROM assessments WHERE id=?", (assessment_id,))
        return cursor.rowcount > 0


def analysis(assessment_id: str) -> dict:
    assessment = get(assessment_id)
    if assessment is None:
        raise KeyError("学情记录不存在")
    saved_practice = practice.get(assessment["practice_id"]) or {}
    snapshots = {index: item["snapshot"] for index, item in enumerate(saved_practice.get("items", []), start=1)}

    with db.session() as connection:
        rows = connection.execute(
            "SELECT student_ref, question_no, correct, score FROM assessment_items WHERE assessment_id=?",
            (assessment_id,),
        ).fetchall()

    per_question: dict[int, dict] = defaultdict(lambda: {"attempts": 0, "correct": 0})
    per_student: dict[str, dict] = defaultdict(lambda: {"attempts": 0, "correct": 0})
    per_code: dict[str, dict] = defaultdict(lambda: {"attempts": 0, "correct": 0})
    per_difficulty: dict[int, dict] = defaultdict(lambda: {"attempts": 0, "correct": 0})

    for row in rows:
        number = row["question_no"]
        correct = bool(row["correct"])
        snapshot = snapshots.get(number, {})
        per_question[number]["attempts"] += 1
        per_question[number]["correct"] += int(correct)
        per_student[row["student_ref"]]["attempts"] += 1
        per_student[row["student_ref"]]["correct"] += int(correct)
        for code in snapshot.get("knowledge_codes") or []:
            per_code[code]["attempts"] += 1
            per_code[code]["correct"] += int(correct)
        difficulty = snapshot.get("difficulty")
        if isinstance(difficulty, int):
            per_difficulty[difficulty]["attempts"] += 1
            per_difficulty[difficulty]["correct"] += int(correct)

    from .catalog import catalog

    questions = []
    for number in sorted(per_question):
        stats = per_question[number]
        snapshot = snapshots.get(number, {})
        rate = stats["correct"] / stats["attempts"] if stats["attempts"] else 0
        questions.append(
            {
                "question_no": number,
                "content": (snapshot.get("content") or "")[:60],
                "question_type": snapshot.get("question_type") or "",
                "difficulty": snapshot.get("difficulty"),
                "knowledge_codes": snapshot.get("knowledge_codes") or [],
                "attempts": stats["attempts"],
                "correct": stats["correct"],
                "correct_rate": round(rate, 3),
            }
        )

    knowledge = []
    for code, stats in per_code.items():
        node = catalog.nodes.get(code)
        rate = stats["correct"] / stats["attempts"] if stats["attempts"] else 0
        knowledge.append(
            {
                "code": code,
                "name": node.name if node else code,
                "path": node.path_text if node else code,
                "attempts": stats["attempts"],
                "correct": stats["correct"],
                "correct_rate": round(rate, 3),
                "weak": rate < WEAK_THRESHOLD,
            }
        )
    knowledge.sort(key=lambda item: (item["correct_rate"], -item["attempts"]))

    difficulty = [
        {
            "level": level,
            "attempts": per_difficulty[level]["attempts"],
            "correct_rate": round(
                per_difficulty[level]["correct"] / per_difficulty[level]["attempts"], 3
            ),
        }
        for level in sorted(per_difficulty)
    ]

    students = [
        {
            "student_ref": ref,
            "attempts": stats["attempts"],
            "correct": stats["correct"],
            "correct_rate": round(stats["correct"] / stats["attempts"], 3)
            if stats["attempts"]
            else 0,
        }
        for ref, stats in sorted(per_student.items())
    ]

    total_attempts = sum(item["attempts"] for item in per_question.values())
    total_correct = sum(item["correct"] for item in per_question.values())

    return {
        "assessment": assessment,
        "practice": {
            "id": saved_practice.get("id"),
            "title": saved_practice.get("title"),
            "section_code": saved_practice.get("section_code"),
            "section_name": saved_practice.get("section_name"),
        },
        "summary": {
            "students": len(students),
            "records": total_attempts,
            "overall_rate": round(total_correct / total_attempts, 3) if total_attempts else 0,
            "weak_threshold": WEAK_THRESHOLD,
        },
        "questions": questions,
        "knowledge": knowledge,
        "difficulty": difficulty,
        "students": students,
        "weak_codes": [item["code"] for item in knowledge if item["weak"]],
    }


def mastered_question_ids(assessment_id: str) -> list[str]:
    """已掌握（正确率 ≥ 阈值）的题目，用于"错题重做"时排除。"""
    assessment = get(assessment_id)
    if assessment is None:
        raise KeyError("学情记录不存在")
    saved_practice = practice.get(assessment["practice_id"]) or {}
    snapshots = {index: item["snapshot"] for index, item in enumerate(saved_practice.get("items", []), start=1)}
    with db.session() as connection:
        rows = connection.execute(
            "SELECT question_no, AVG(correct) AS rate FROM assessment_items WHERE assessment_id=? GROUP BY question_no",
            (assessment_id,),
        ).fetchall()
    ids = []
    for row in rows:
        if (row["rate"] or 0) >= WEAK_THRESHOLD:
            snapshot = snapshots.get(row["question_no"])
            if snapshot and snapshot.get("question_id"):
                ids.append(snapshot["question_id"])
    return ids


def weak_question_ids(assessment_id: str) -> list[str]:
    """做得不好的题（用于"错题重做"）：按题号取练习快照里的 question_id。"""
    assessment = get(assessment_id)
    if assessment is None:
        raise KeyError("学情记录不存在")
    saved_practice = practice.get(assessment["practice_id"]) or {}
    snapshots = {index: item["snapshot"] for index, item in enumerate(saved_practice.get("items", []), start=1)}
    with db.session() as connection:
        rows = connection.execute(
            "SELECT question_no, AVG(correct) AS rate FROM assessment_items WHERE assessment_id=? GROUP BY question_no",
            (assessment_id,),
        ).fetchall()
    ids = []
    for row in rows:
        if (row["rate"] or 0) < WEAK_THRESHOLD:
            snapshot = snapshots.get(row["question_no"])
            if snapshot and snapshot.get("question_id"):
                ids.append(snapshot["question_id"])
    return ids
