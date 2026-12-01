"""试卷预览页的交互能力：题目元信息、点题看答案、单题换题。"""

from __future__ import annotations

from conftest import SECTION_HEATING


def _publish(make_question, index: int, **overrides) -> dict:
    payload = {
        "publish": True,
        "content": f"预览交互题 {index}（  ）",
        "difficulty": 2,
        "knowledge_points": [["自然地理", "地球上的大气", "大气的受热过程"]],
        "options": [
            {"label": "A", "content": "甲"},
            {"label": "B", "content": "乙"},
            {"label": "C", "content": "丙"},
        ],
        "answer": "B",
        "analysis": f"第 {index} 题的解析。",
        "source_ref": f"2025·测试卷·第{index}题",
    }
    payload.update(overrides)
    return make_question(**payload)


def _practice(client, count: int = 1) -> dict:
    response = client.post(
        "/api/practices", json={"section_code": SECTION_HEATING, "count": count, "seed": "preview"}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_meta_line_has_date_usage_and_source(client, make_question) -> None:
    _publish(make_question, 1)
    record = _practice(client)
    html = client.get(f"/api/practices/{record['id']}/print?version=student").text
    assert "被组卷 1 次" in html
    assert "2025·测试卷·第1题" in html
    assert 'class="q-date"' in html
    assert 'data-replace="1"' in html


def test_answer_endpoint_and_export_hides_answers(client, make_question) -> None:
    _publish(make_question, 1)
    record = _practice(client)
    answer = client.get(f"/api/practices/{record['id']}/items/1/answer").json()
    assert answer["answer"] == "B"
    assert "第 1 题的解析" in answer["analysis"]
    assert client.get(f"/api/practices/{record['id']}/items/99/answer").status_code == 404

    exported = client.get(f"/api/practices/{record['id']}/export?version=student").text
    assert "<script>" not in exported
    assert "换一题" not in exported
    assert "第 1 题的解析" not in exported


def test_replace_candidates_and_pick(client, make_question) -> None:
    _publish(make_question, 1)
    _publish(make_question, 2)
    record = _practice(client)
    before = record["items"][0]["snapshot"]["question_id"]

    candidates = client.get(f"/api/practices/{record['id']}/items/1/candidates?limit=5").json()["items"]
    assert candidates, "应至少有一道候选"
    assert all(item["question_id"] != before for item in candidates)
    assert candidates[0]["html"].startswith('<div class="gn-card">')

    chosen = candidates[0]["question_id"]
    response = client.post(f"/api/practices/{record['id']}/items/1/replace", json={"question_id": chosen})
    assert response.status_code == 200, response.text
    assert response.json()["snapshot"]["question_id"] == chosen

    fresh = client.get(f"/api/practices/{record['id']}").json()
    assert fresh["items"][0]["snapshot"]["question_id"] == chosen


def test_replace_rejects_question_outside_pool(client, make_question) -> None:
    _publish(make_question, 1)
    record = _practice(client)
    response = client.post(
        f"/api/practices/{record['id']}/items/1/replace", json={"question_id": "not-a-real-id"}
    )
    assert response.status_code == 409
    assert "不在可替换范围" in response.json()["detail"]


def test_candidates_empty_when_no_spare(client, make_question) -> None:
    _publish(make_question, 1)
    record = _practice(client)
    payload = client.get(f"/api/practices/{record['id']}/items/1/candidates").json()
    assert payload["items"] == []


def test_export_options_control_answers_and_source(client, make_question) -> None:
    _publish(make_question, 1)
    record = _practice(client)
    base = f"/api/practices/{record['id']}/print"

    after_each = client.get(f"{base}?version=student&answers=post&source=answer").text
    assert "答案：" in after_each
    assert "参考答案与解析" not in after_each
    assert '<span class="q-src">' not in after_each
    assert "来源：" in after_each

    hidden_source = client.get(f"{base}?version=teacher&source=none").text
    assert '<span class="q-src">' not in hidden_source

    a3 = client.get(f"{base}?version=student&paper=a3").text
    assert "size: A3" in a3

    no_analysis = client.get(f"{base}?version=teacher&analysis=0").text
    assert "第 1 题的解析" not in no_analysis

    blank = client.get(f"{base}?version=student&blank=1").text
    assert 'class="q-blank"' in blank
