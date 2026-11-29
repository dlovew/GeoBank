"""学情分析：批阅结果导入、统计、针对性出题。"""

from __future__ import annotations

import io

import pytest

from conftest import KP_CIRCULATION, KP_HEATING, SECTION_HEATING

CSV_TEXT = """学号,题号,对错
S1,1,对
S1,2,错
S1,3,对
S2,1,对
S2,2,错
S2,3,错
S3,1,错
S3,2,错
S3,3,对
"""


@pytest.fixture()
def saved_practice(client, make_question):
    specs = [
        ("第 1 题：近地面大气直接热源（  ）", 2, KP_HEATING),
        ("第 2 题：大气逆辐射的强弱（  ）", 3, KP_HEATING),
        ("第 3 题：海陆风的风向（  ）", 2, KP_CIRCULATION),
    ]
    for content, difficulty, knowledge in specs:
        make_question(
            publish=True,
            content=content,
            difficulty=difficulty,
            knowledge_points=[knowledge],
            options=[{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}],
            answer="A",
        )
    return client.post(
        "/api/practices",
        json={"section_code": SECTION_HEATING, "count": 3, "difficulty_quota": {"2": 2, "3": 1}, "seed": "assess"},
    ).json()


def _upload(client, practice_id: str, text: str = CSV_TEXT, name: str = "批阅结果.csv"):
    return client.post(
        "/api/assessments",
        data={"practice_id": practice_id, "title": "第一次周测", "class_name": "高一(3)班"},
        files={"file": (name, text.encode("utf-8"), "text/csv")},
    )


def _csv_for(practice: dict, wrong_codes: set[str]) -> str:
    """按练习实际题序生成批阅结果：命中 wrong_codes 的题全部判错，其余判对。"""
    lines = ["学号,题号,对错"]
    for index, item in enumerate(practice["items"], start=1):
        codes = set(item["snapshot"].get("knowledge_codes") or [])
        wrong = bool(codes & wrong_codes)
        for student in ("S1", "S2", "S3"):
            lines.append(f"{student},{index},{'错' if wrong else '对'}")
    return "\n".join(lines)


def test_import_and_analysis(client, saved_practice) -> None:
    text = _csv_for(saved_practice, {"nature.atmos.heating"})
    response = _upload(client, saved_practice["id"], text)
    assert response.status_code == 200, response.text
    record = response.json()
    assert record["student_count"] == 3
    assert record["item_count"] == 9

    data = client.get(f"/api/assessments/{record['id']}/analysis").json()
    assert data["summary"]["students"] == 3
    assert data["summary"]["records"] == 9

    knowledge = {item["code"]: item for item in data["knowledge"]}
    assert knowledge["nature.atmos.heating"]["correct_rate"] == 0.0
    assert knowledge["nature.atmos.heating"]["weak"] is True
    assert knowledge["nature.atmos.circulation"]["correct_rate"] == 1.0
    assert knowledge["nature.atmos.circulation"]["weak"] is False
    assert data["weak_codes"] == ["nature.atmos.heating"]

    # 每题要么全对要么全错（同一题三名学生判分一致）
    for question in data["questions"]:
        assert question["correct_rate"] in (0.0, 1.0)
        assert question["attempts"] == 3

    # 难度分层：2 级题（受热 + 环流各一）与 3 级题（受热）分别统计
    levels = {item["level"]: item for item in data["difficulty"]}
    heating_flags = [
        question["difficulty"]
        for question in data["questions"]
        if "nature.atmos.heating" in question["knowledge_codes"]
    ]
    assert set(heating_flags) <= set(levels)


def test_json_payload_accepted(client, saved_practice) -> None:
    payload = '[{"student":"T1","question_no":1,"correct":true},{"student":"T1","question_no":2,"score":0}]'
    response = _upload(client, saved_practice["id"], payload, "result.json")
    assert response.status_code == 200
    assert response.json()["item_count"] == 2


def test_rejects_unknown_question_no(client, saved_practice) -> None:
    bad_no = len(saved_practice["items"]) + 3
    response = _upload(client, saved_practice["id"], f"学号,题号,对错\nS1,{bad_no},对\n")
    assert response.status_code == 400
    assert "题号超出范围" in response.json()["detail"]


def test_rejects_bad_header(client, saved_practice) -> None:
    response = _upload(client, saved_practice["id"], "a,b\n1,2\n")
    assert response.status_code == 400


def test_unknown_practice_returns_404(client) -> None:
    response = _upload(client, "nope")
    assert response.status_code == 404


def test_ai_text_mentions_weak_point(client, saved_practice, monkeypatch) -> None:
    from app import multimodal

    monkeypatch.setenv("GEOBANK_AI_BASE_URL", "https://example.test/v1")
    monkeypatch.setenv("GEOBANK_AI_API_KEY", "test-key")
    monkeypatch.setenv("GEOBANK_AI_MODEL", "test-vl")
    monkeypatch.setattr(multimodal, "chat", lambda messages: "本班薄弱点是大气受热过程，建议补讲。")
    assessment = _upload(client, saved_practice["id"], _csv_for(saved_practice, {"nature.atmos.heating"})).json()
    text = client.post(f"/api/assessments/{assessment['id']}/analysis/ai").json()["text"]
    assert "大气受热过程" in text


def test_weakness_practice_generation(client, saved_practice) -> None:
    assessment = _upload(client, saved_practice["id"], _csv_for(saved_practice, {"nature.atmos.heating"})).json()
    response = client.post(
        f"/api/assessments/{assessment['id']}/practice",
        json={"count": 2, "only_weak": True, "exclude_mastered": True, "seed": "fix"},
    )
    assert response.status_code == 200, response.text
    record = response.json()
    assert record["generation"]["knowledge_codes"] == ["nature.atmos.heating"]
    assert record["item_count"] >= 1
    assert record["title"].endswith("薄弱点强化")
    assert record["generation"]["excluded_question_ids"], "已掌握的第 3 题应被排除"


def test_ai_analysis_with_configured_api(client, saved_practice, monkeypatch) -> None:
    from app import multimodal

    monkeypatch.setenv("GEOBANK_AI_BASE_URL", "https://example.test/v1")
    monkeypatch.setenv("GEOBANK_AI_API_KEY", "test-key")
    monkeypatch.setenv("GEOBANK_AI_MODEL", "test-vl")
    monkeypatch.setattr(multimodal, "chat", lambda messages: "薄弱点：大气受热过程。")
    assessment = _upload(client, saved_practice["id"], _csv_for(saved_practice, {"nature.atmos.heating"})).json()
    response = client.post(f"/api/assessments/{assessment['id']}/analysis/ai")
    assert response.status_code == 200
    data = response.json()
    assert data["provider"] == "multimodal"
    assert "大气受热过程" in data["text"]


def test_ai_analysis_without_provider_returns_409(client, saved_practice) -> None:
    assessment = _upload(client, saved_practice["id"], _csv_for(saved_practice, {"nature.atmos.heating"})).json()
    assert client.post(f"/api/assessments/{assessment['id']}/analysis/ai").status_code == 409


def test_delete_assessment(client, saved_practice) -> None:
    assessment = _upload(client, saved_practice["id"], _csv_for(saved_practice, {"nature.atmos.heating"})).json()
    assert client.delete(f"/api/assessments/{assessment['id']}").status_code == 200
    assert client.get(f"/api/assessments/{assessment['id']}").status_code == 404
