"""材料组：一材多题的导入、抽题相邻、打印一次与组编辑。"""

from __future__ import annotations

import io
import json
import zipfile

from conftest import (
    KP_CONTOUR,
    KP_HEATING,
    PNG_BYTES,
    SECTION_CONTOUR,
    SECTION_HEATING,
    question_payload,
)


def _publish(client, payload: dict) -> dict:
    created = client.post("/api/questions", json=payload)
    assert created.status_code == 200, created.text
    question = created.json()
    client.post(f"/api/questions/{question['id']}/review", json={"action": "approve"})
    client.post(f"/api/questions/{question['id']}/review", json={"action": "publish"})
    return client.get(f"/api/questions/{question['id']}").json()


def _jsonl(records: list[dict]) -> str:
    return "\n".join(json.dumps(record, ensure_ascii=False) for record in records)


def _group(material: str = "阅读图文材料，回答下列问题。", with_image: bool = False) -> dict:
    group = {"ref": "g1", "material": material}
    if with_image:
        group["images"] = [
            {"file": "images/g1.png", "role": "地图", "caption": "图1 材料示意图", "order": 1}
        ]
    return group


def _record(content: str, answer: str = "A", **overrides) -> dict:
    record = {
        "content": content,
        "options": [{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}],
        "answer": answer,
        "difficulty": 2,
        "question_type": "单项选择",
        "knowledge_points": [["自然地理", "地球上的大气", "大气的受热过程"]],
        "source": "批量导入",
        "group": _group(),
    }
    record.update(overrides)
    return record


def _zip(records: list[dict], images: dict[str, bytes] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("questions.jsonl", _jsonl(records))
        for name, data in (images or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _import_group(client, publish: bool = False) -> list[dict]:
    records = [
        _record("材料组第一题（  ）", group=_group(with_image=True)),
        _record("材料组第二题（  ）", answer="B", group=_group(with_image=True)),
    ]
    response = client.post(
        "/api/import/zip",
        files={"file": ("group.zip", _zip(records, {"images/g1.png": PNG_BYTES}), "application/zip")},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["counts"]["imported"] == 2
    assert data["counts"]["images_saved"] == 1, "同一张材料图只应落盘一次"
    questions = [client.get(f"/api/questions/{item['id']}").json() for item in data["imported"]]
    if publish:
        for question in questions:
            client.post(f"/api/questions/{question['id']}/review", json={"action": "approve"})
            client.post(f"/api/questions/{question['id']}/review", json={"action": "publish"})
        questions = [client.get(f"/api/questions/{question['id']}").json() for question in questions]
    return questions


def test_group_material_is_stored_once_and_shared(client) -> None:
    records = [
        _record("共享材料第一题（  ）", group=_group(with_image=True)),
        _record("共享材料第二题（  ）", answer="B", group=_group(with_image=True)),
    ]
    response = client.post(
        "/api/import/zip",
        files={"file": ("group.zip", _zip(records, {"images/g1.png": PNG_BYTES}), "application/zip")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["counts"]["imported"] == 2
    assert data["counts"]["images_saved"] == 1

    first, second = (
        client.get(f"/api/questions/{item['id']}").json() for item in data["imported"]
    )
    assert first["group"]["material"] == second["group"]["material"] == records[0]["group"]["material"]
    assert first["group"]["images"][0]["asset_id"] == second["group"]["images"][0]["asset_id"]
    assert first["content"] == "共享材料第一题（  ）", "题干不应混入材料正文"

    from app import db

    with db.session() as connection:
        rows = connection.execute(
            "SELECT group_id FROM questions WHERE id IN (?,?)", (first["id"], second["id"])
        ).fetchall()
        assert rows[0]["group_id"] == rows[1]["group_id"]
        assert connection.execute("SELECT COUNT(*) FROM question_groups").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM question_group_images").fetchone()[0] == 1


def test_group_questions_are_adjacent_in_practice(client, make_question) -> None:
    _import_group(client, publish=True)
    make_question(content="组外独立题（  ）", difficulty=2, publish=True)

    response = client.post(
        "/api/practice/generate",
        json={
            "section_code": SECTION_HEATING,
            "count": 3,
            "difficulty_quota": {"2": 3},
            "seed": "group-order",
        },
    )
    assert response.status_code == 200, response.text
    practice = response.json()
    assert len(practice["questions"]) == 3

    positions = [i for i, item in enumerate(practice["questions"]) if item.get("group")]
    assert len(positions) == 2, "两道组内题都应被抽到"
    assert positions[1] - positions[0] == 1, "同组题必须相邻"
    for item in practice["questions"]:
        if item.get("group"):
            assert item["group"]["material"].startswith("阅读图文材料")


def test_print_renders_group_material_once(client, make_question) -> None:
    _import_group(client, publish=True)
    practice = client.post(
        "/api/practices",
        json={
            "section_code": SECTION_HEATING,
            "count": 2,
            "difficulty_quota": {"2": 2},
            "seed": "group-print",
        },
    ).json()
    assert len(practice["items"]) == 2

    html = client.get(f"/api/practices/{practice['id']}/print?version=student").text
    assert html.count("阅读图文材料，回答下列问题。") == 1
    assert html.count('class="q-material"') == 1
    assert html.count('class="q-item"') == 2


def _group_input(record: dict) -> dict:
    """模拟前端：只保留契约字段，去掉服务端回填的 url/media_type/file。"""
    images = []
    for image in record["group"]["images"]:
        item = {"role": image["role"]}
        if image.get("asset_id"):
            item["asset_id"] = image["asset_id"]
        if image.get("caption"):
            item["caption"] = image["caption"]
        images.append(item)
    group = {"material": "修改后的材料正文。"}
    if images:
        group["images"] = images
    return group


def test_edit_group_material_applies_to_all_members(client) -> None:
    first, second = _import_group(client)

    payload = {
        "content": first["content"],
        "options": first["options"],
        "answer": first["answer"],
        "difficulty": first["difficulty"],
        "question_type": first["question_type"],
        "knowledge_points": first["knowledge_points"],
        "source": first["source"],
        "group": _group_input(first),
    }
    edited = client.put(f"/api/questions/{first['id']}", json=payload)
    assert edited.status_code == 200, edited.text

    refreshed = client.get(f"/api/questions/{second['id']}").json()
    assert refreshed["group"]["material"] == "修改后的材料正文。"
    assert refreshed["group"]["images"][0]["asset_id"] == first["group"]["images"][0]["asset_id"]

    without_group = {key: value for key, value in payload.items() if key != "group"}
    assert client.put(f"/api/questions/{first['id']}", json=without_group).status_code == 200
    kept = client.get(f"/api/questions/{first['id']}").json()
    assert kept["group"]["material"] == "修改后的材料正文。", "不带 group 的编辑不应拆组"


def test_delete_last_group_question_removes_group(client) -> None:
    first, second = _import_group(client)
    assert client.delete(f"/api/questions/{first['id']}").status_code == 200
    assert client.delete(f"/api/questions/{second['id']}").status_code == 200

    from app import db

    with db.session() as connection:
        assert connection.execute("SELECT COUNT(*) FROM question_groups").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM question_group_images").fetchone()[0] == 0


def test_group_requires_material_in_schema(client) -> None:
    record = _record("缺少材料正文的题（  ）")
    record["group"] = {"ref": "g1"}
    response = client.post("/api/questions", json=record)
    assert response.status_code == 422
    assert any("material" in error for error in response.json()["detail"])


def test_whole_group_extraction_adds_siblings(client) -> None:
    group = _group(material="整组抽取测试材料。")
    _publish(client, question_payload(content="整组题甲（  ）", difficulty=5, group=group))
    _publish(client, question_payload(content="整组题乙（  ）", difficulty=1, group=group))

    single = client.post(
        "/api/practice/generate",
        json={
            "knowledge_codes": ["nature.atmos"],
            "count": 1,
            "difficulty_quota": {"5": 1},
            "seed": "whole-group",
        },
    ).json()
    assert len(single["questions"]) == 1, "关闭整组抽取时只按配额抽 1 题"

    expanded = client.post(
        "/api/practice/generate",
        json={
            "knowledge_codes": ["nature.atmos"],
            "count": 1,
            "difficulty_quota": {"5": 1},
            "seed": "whole-group",
            "whole_groups": True,
        },
    ).json()
    assert len(expanded["questions"]) == 2
    assert expanded["stats"]["group_added"] == 1
    assert expanded["questions"][0]["group_id"] == expanded["questions"][1]["group_id"]
    assert any("整组抽取" in warning for warning in expanded["warnings"])


def test_multi_section_generate_and_save(client) -> None:
    _publish(client, question_payload(content="多节组卷·大气题（  ）", knowledge_points=[KP_HEATING]))
    _publish(client, question_payload(content="多节组卷·等高线题（  ）", knowledge_points=[KP_CONTOUR]))

    payload = {
        "section_codes": [SECTION_HEATING, SECTION_CONTOUR],
        "count": 2,
        "difficulty_quota": {"2": 2},
        "seed": "multi-section",
    }
    generated = client.post("/api/practice/generate", json=payload)
    assert generated.status_code == 200, generated.text
    practice = generated.json()
    assert len(practice["questions"]) == 2
    assert {section["code"] for section in practice["target"]["sections"]} == {
        SECTION_HEATING,
        SECTION_CONTOUR,
    }

    saved = client.post("/api/practices", json=payload).json()
    assert set(saved["section_codes"]) == {SECTION_HEATING, SECTION_CONTOUR}
    assert saved["section_code"] == SECTION_HEATING


def test_parent_knowledge_code_matches_children(client) -> None:
    _publish(client, question_payload(content="知识点层级测试题（  ）", knowledge_points=[KP_HEATING]))
    response = client.post(
        "/api/practice/generate",
        json={"knowledge_codes": ["nature.atmos"], "count": 1, "difficulty_quota": {"2": 1}},
    )
    assert response.status_code == 200, response.text
    practice = response.json()
    assert len(practice["questions"]) == 1, "选中二级知识点应覆盖其下所有叶子"


def test_question_sections_endpoint_derives_from_knowledge(client) -> None:
    created = _publish(
        client, question_payload(content="关联教材节测试题（  ）", knowledge_points=[KP_HEATING])
    )
    data = client.get(f"/api/questions/{created['id']}/sections").json()
    assert data["total"] >= 1
    match = next((item for item in data["items"] if item["code"] == SECTION_HEATING), None)
    assert match is not None, "题目应能推导出所属教材节"
    assert match["tier"] == 3
    assert match["volume_label"] and match["unit_name"]
    assert not data["truncated"]
