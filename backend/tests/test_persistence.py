"""练习持久化：快照不随改题/删题变化。"""

from __future__ import annotations

from conftest import SECTION_HEATING, question_payload


def _seed(client, make_question) -> None:
    for index in range(3):
        make_question(
            publish=True,
            content=f"持久化测试题 {index}（  ）",
            difficulty=2 + index % 2,
            knowledge_points=[["自然地理", "地球上的大气", "大气的受热过程"]],
            options=[{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}],
            answer="A",
        )


def test_save_and_reopen(client, make_question) -> None:
    _seed(client, make_question)
    response = client.post("/api/practices", json={"section_code": SECTION_HEATING, "count": 2, "seed": "save"})
    assert response.status_code == 200
    practice = response.json()
    assert practice["item_count"] == 2
    assert practice["items"][0]["snapshot"]["content"]

    listing = client.get("/api/practices").json()
    assert listing["total"] == 1
    reopened = client.get(f"/api/practices/{practice['id']}").json()
    assert reopened["title"] == practice["title"]


def test_snapshot_survives_question_edit(client, make_question) -> None:
    _seed(client, make_question)
    practice = client.post(
        "/api/practices", json={"section_code": SECTION_HEATING, "count": 1, "seed": "snap"}
    ).json()
    snapshot_content = practice["items"][0]["snapshot"]["content"]
    question_id = practice["items"][0]["snapshot"]["question_id"]

    record = client.get(f"/api/questions/{question_id}").json()
    payload = question_payload(**{k: record[k] for k in ("content", "answer", "difficulty", "question_type", "knowledge_points", "source")})
    payload["options"] = record["options"]
    payload["content"] = record["content"] + "（老师后来改了题）"
    assert client.put(f"/api/questions/{question_id}", json=payload).status_code == 200

    reopened = client.get(f"/api/practices/{practice['id']}").json()
    assert reopened["items"][0]["snapshot"]["content"] == snapshot_content


def test_delete_practice(client, make_question) -> None:
    _seed(client, make_question)
    practice = client.post("/api/practices", json={"section_code": SECTION_HEATING, "count": 1}).json()
    assert client.delete(f"/api/practices/{practice['id']}").status_code == 200
    assert client.get(f"/api/practices/{practice['id']}").status_code == 404


def test_save_without_candidates_fails(client) -> None:
    response = client.post("/api/practices", json={"section_code": SECTION_HEATING, "count": 2})
    assert response.status_code == 400
    assert "没有可保存的题目" in response.json()["detail"]


def test_region_and_year_survive_roundtrip(client, make_question) -> None:
    from app import db

    assert db.SCHEMA_VERSION == 9
    question = make_question(
        publish=True,
        content="地区年份测试题（  ）",
        region="江苏",
        year=2025,
        options=[{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}],
        answer="A",
    )
    assert question["region"] == "江苏"
    assert question["year"] == 2025
    with db.session() as connection:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(questions)")}
    assert {"region", "year"} <= columns
