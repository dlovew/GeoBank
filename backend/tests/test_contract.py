"""契约层测试：schema 校验、语义规则、content_hash 稳定性。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import validate

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "skill" / "examples" / "example-questions.jsonl"
INVALID = ROOT / "skill" / "examples" / "invalid-examples.jsonl"


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _validator():
    document = validate.load_schema(validate.DEFAULT_SCHEMA_PATH)[0]
    return validate.build_validator(document, "import")


def test_example_file_passes() -> None:
    validator = _validator()
    records = _records(EXAMPLES)
    assert len(records) == 3
    for record in records:
        assert list(validator.iter_errors(record)) == []


def test_invalid_file_is_rejected() -> None:
    validator = _validator()
    errors = []
    for record in _records(INVALID):
        errors.extend(validator.iter_errors(record))
    assert errors, "不合格样例应该被 schema 拦下"


def test_question_type_enum_has_only_two_values() -> None:
    validator = _validator()
    record = {
        "content": "测试题干内容足够长（  ）",
        "options": [{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}],
        "answer": "A",
        "difficulty": 2,
        "question_type": "读图题",
        "knowledge_points": [["自然地理", "地貌"]],
    }
    messages = [error.message for error in validator.iter_errors(record)]
    assert any("not one of" in msg for msg in messages), \
        f"已废弃的题型「读图题」应被 schema 拒绝，实际错误：{messages}"


def test_server_only_fields_rejected() -> None:
    validator = _validator()
    record = {
        "content": "测试题干内容足够长（  ）",
        "options": [{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}],
        "answer": "A",
        "difficulty": 2,
        "question_type": "单项选择",
        "knowledge_points": [["自然地理", "地貌"]],
        "status": "published",
    }
    messages = [error.message for error in validator.iter_errors(record)]
    assert any("status" in message for message in messages)


def test_content_hash_ignores_whitespace_and_option_order() -> None:
    base = _records(EXAMPLES)[1]
    reordered = dict(base)
    reordered["options"] = list(reversed(base["options"]))
    reordered["content"] = base["content"].replace("\n", "\r\n") + "   \n"
    assert validate.content_hash(base) == validate.content_hash(reordered)


def test_content_hash_changes_with_answer() -> None:
    base = _records(EXAMPLES)[1]
    changed = dict(base)
    changed["answer"] = "D"
    assert validate.content_hash(base) != validate.content_hash(changed)


def test_single_choice_answer_must_match_options() -> None:
    record = {
        "content": "测试题干内容足够长（  ）",
        "options": [{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}],
        "answer": "D",
        "difficulty": 2,
        "question_type": "单项选择",
        "knowledge_points": [["自然地理", "地貌"]],
    }
    errors, _warnings = validate.check_semantics(record, "import", None, False, None)
    assert errors
    assert "不在选项" in errors[0][1]


def test_single_choice_requires_exactly_one_letter() -> None:
    record = {
        "content": "测试题干内容足够长（  ）",
        "options": [
            {"label": "A", "content": "甲"},
            {"label": "B", "content": "乙"},
            {"label": "C", "content": "丙"},
        ],
        "answer": "AB",
        "difficulty": 2,
        "question_type": "单项选择",
        "knowledge_points": [["自然地理", "地貌"]],
    }
    errors, _warnings = validate.check_semantics(record, "import", None, False, None)
    assert errors and "单项选择" in errors[0][1]


def test_knowledge_warning_for_unknown_path(tmp_path) -> None:
    index = validate.load_knowledge_index(validate.DEFAULT_KNOWLEDGE_PATH)
    assert index is not None
    warnings = validate.check_knowledge([["自然地理", "大气", "气候类型"]], index)
    assert warnings and "不在词表" in warnings[0][1]
