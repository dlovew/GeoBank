"""题库接口测试：入库去重、编辑、状态机、检索。"""

from __future__ import annotations

from conftest import KP_CLIMATE, KP_HEATING, SECTION_HEATING, question_payload


def test_create_and_resolve_knowledge_code(client, make_question) -> None:
    record = make_question()
    assert record["status"] == "draft"
    assert record["knowledge_codes"] == ["nature.atmos.heating"]
    assert record["content_hash"]


def test_duplicate_content_rejected(client, make_question) -> None:
    first = make_question()
    response = client.post("/api/questions", json=question_payload())
    assert response.status_code == 409
    assert response.json()["detail"]["existing_id"] == first["id"]


def test_edit_recomputes_hash_only_when_content_changes(client, make_question) -> None:
    record = make_question()
    payload = question_payload(difficulty=4)
    updated = client.put(f"/api/questions/{record['id']}", json=payload).json()
    assert updated["difficulty"] == 4
    assert updated["content_hash"] == record["content_hash"]

    payload = question_payload(content=question_payload()["content"] + "（修改）")
    changed = client.put(f"/api/questions/{record['id']}", json=payload).json()
    assert changed["content_hash"] != record["content_hash"]


def test_edit_cannot_collide_with_another_question(client, make_question) -> None:
    first = make_question()
    second = make_question(content="另一道题：下列属于天体的是（  ）")
    payload = question_payload()
    response = client.put(f"/api/questions/{second['id']}", json=payload)
    assert response.status_code == 409
    assert response.json()["detail"]["existing_id"] == first["id"]


def test_state_machine(client, make_question) -> None:
    record = make_question()
    qid = record["id"]

    assert client.post(f"/api/questions/{qid}/review", json={"action": "publish"}).status_code == 409
    approved = client.post(f"/api/questions/{qid}/review", json={"action": "approve"})
    assert approved.status_code == 200 and approved.json()["status"] == "reviewed"
    published = client.post(f"/api/questions/{qid}/review", json={"action": "publish"})
    assert published.json()["status"] == "published"

    assert client.post(f"/api/questions/{qid}/review", json={"action": "reject"}).status_code == 400
    rejected = client.post(f"/api/questions/{qid}/review", json={"action": "reject", "note": "选项 B 数值抄错"})
    assert rejected.json()["status"] == "draft"

    log = client.get(f"/api/questions/{qid}/review-log").json()["items"]
    assert [item["action"] for item in log][-3:] == ["reviewed", "published", "draft"]
    assert log[-1]["note"] == "选项 B 数值抄错"


def test_edit_published_returns_to_reviewed(client, make_question) -> None:
    record = make_question(publish=True)
    assert record["status"] == "published"
    payload = question_payload(content=question_payload()["content"] + "（修订）")
    updated = client.put(f"/api/questions/{record['id']}", json=payload).json()
    assert updated["status"] == "reviewed"
    log = client.get(f"/api/questions/{record['id']}/review-log").json()["items"]
    assert log[-1]["action"] == "updated"


def test_delete_draft_is_hard_and_published_is_archived(client, make_question) -> None:
    draft = make_question()
    result = client.delete(f"/api/questions/{draft['id']}").json()
    assert result["deleted"] is True and result["mode"] == "hard"
    assert client.get(f"/api/questions/{draft['id']}").status_code == 404

    published = make_question(publish=True)
    result = client.delete(f"/api/questions/{published['id']}").json()
    assert result["deleted"] is False and result["mode"] == "archived"
    assert result["question"]["status"] == "archived"


def test_practice_availability_excludes_archived(client, make_question) -> None:
    published = make_question(publish=True)
    before = client.get(f"/api/practice/availability?section_code={SECTION_HEATING}").json()
    assert before["matched"] >= 1
    client.delete(f"/api/questions/{published['id']}")
    after = client.get(f"/api/practice/availability?section_code={SECTION_HEATING}").json()
    assert after["matched"] == before["matched"] - 1


def test_search_filters(client, make_question) -> None:
    make_question(publish=True)
    make_question(
        publish=True,
        content="地中海气候的成因是（  ）",
        answer="B",
        options=[
            {"label": "A", "content": "受西风带控制"},
            {"label": "B", "content": "受副热带高气压带与西风带交替控制"},
        ],
        difficulty=4,
        knowledge_points=[KP_CLIMATE],
    )
    make_question(content="草稿题：热力环流的根本原因是（  ）", difficulty=1)

    assert client.get("/api/questions?q=地中海").json()["total"] == 1
    assert client.get("/api/questions?difficulty_min=4").json()["total"] == 1
    assert client.get("/api/questions?status=published").json()["total"] == 2
    assert client.get("/api/questions?question_type=单项选择").json()["total"] >= 2

    parent = client.get("/api/questions?knowledge_codes=nature.atmos").json()
    assert parent["total"] == 3, "父级知识点应命中所有子节点题目"

    leaf = client.get("/api/questions?knowledge_codes=nature.atmos.climate").json()
    assert leaf["total"] == 1

    both = client.get(
        "/api/questions?knowledge_codes=nature.atmos.climate&knowledge_codes=nature.atmos.heating&knowledge_mode=all"
    ).json()
    assert both["total"] == 0
    either = client.get(
        "/api/questions?knowledge_codes=nature.atmos.climate&knowledge_codes=nature.atmos.heating&knowledge_mode=any"
    ).json()
    assert either["total"] == 3


def test_pagination(client, make_question) -> None:
    for index in range(3):
        make_question(content=f"分页测试题 {index}：下列说法正确的是（  ）")
    page1 = client.get("/api/questions?limit=2&offset=0").json()
    page2 = client.get("/api/questions?limit=2&offset=2").json()
    assert page1["total"] == 3 and len(page1["items"]) == 2
    assert {item["id"] for item in page1["items"]} & {item["id"] for item in page2["items"]} == set()


def test_unknown_knowledge_code_in_filter_is_ignored(client, make_question) -> None:
    make_question(publish=True)
    data = client.get("/api/questions?knowledge_codes=not.a.real.code").json()
    assert data["total"] == 0
