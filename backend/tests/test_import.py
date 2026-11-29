"""导入通道测试：JSONL、zip 打包、多模态 AI 拆题。"""

from __future__ import annotations

import io
import json
import zipfile

from conftest import PNG_BYTES


def _jsonl(records: list[dict]) -> str:
    return "\n".join(json.dumps(record, ensure_ascii=False) for record in records)


def _zip(records: list[dict], images: dict[str, bytes] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("questions.jsonl", _jsonl(records))
        for name, data in (images or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _record(content: str, **overrides) -> dict:
    record = {
        "content": content,
        "options": [{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}],
        "answer": "A",
        "difficulty": 2,
        "question_type": "单项选择",
        "knowledge_points": [["自然地理", "地球上的大气", "大气的受热过程"]],
        "source": "批量导入",
    }
    record.update(overrides)
    return record


def test_jsonl_import_then_dedupe(client) -> None:
    body = _jsonl([_record("导入测试题一（  ）"), _record("导入测试题二（  ）")])
    first = client.post("/api/import", content=body).json()
    assert len(first["imported"]) == 2 and first["invalid"] == []

    second = client.post("/api/import", content=body).json()
    assert len(second["imported"]) == 0 and len(second["duplicates"]) == 2


def test_jsonl_invalid_record_reported(client) -> None:
    bad = _record("太短")
    good = _record("正常题目（  ）")
    data = client.post("/api/import", content=_jsonl([bad, good])).json()
    assert len(data["imported"]) == 1 and len(data["invalid"]) == 1
    assert any("too short" in error for error in data["invalid"][0]["errors"])


def test_zip_import_with_image(client) -> None:
    record = _record(
        "zip 读图题：判断甲地地形（  ）",
        question_type="综合题",
        knowledge_points=[["地理工具与地理实践", "地图", "等高线地形图"]],
        images=[{"file": "images/q1.png", "role": "地图", "caption": "图1 等高线"}],
    )
    response = client.post(
        "/api/import/zip",
        files={"file": ("pkg.zip", _zip([record], {"images/q1.png": PNG_BYTES}), "application/zip")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["counts"]["imported"] == 1
    assert data["counts"]["images_saved"] == 1
    question = client.get(f"/api/questions/{data['imported'][0]['id']}").json()
    image = question["images"][0]
    assert image["asset_id"] and image["file"] is None
    assert client.get(image["url"]).status_code == 200


def test_zip_path_traversal_rejected(client) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("../evil.jsonl", _jsonl([_record("越界题目（  ）")]))
    response = client.post(
        "/api/import/zip",
        files={"file": ("evil.zip", buffer.getvalue(), "application/zip")},
    )
    assert response.status_code == 400
    assert "非法路径" in response.json()["detail"]


def test_zip_without_manifest_rejected(client) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("readme.txt", "nothing")
    response = client.post(
        "/api/import/zip",
        files={"file": ("empty.zip", buffer.getvalue(), "application/zip")},
    )
    assert response.status_code == 400


def _configure_ai(monkeypatch) -> None:
    monkeypatch.setenv("GEOBANK_AI_BASE_URL", "https://example.test/v1")
    monkeypatch.setenv("GEOBANK_AI_API_KEY", "test-key")
    monkeypatch.setenv("GEOBANK_AI_MODEL", "test-vl")


def test_multimodal_import_pipeline(client, monkeypatch) -> None:
    from app import multimodal
    from conftest import question_payload

    _configure_ai(monkeypatch)
    monkeypatch.setattr(
        multimodal, "chat",
        lambda messages: json.dumps([question_payload()], ensure_ascii=False),
    )
    response = client.post(
        "/api/multimodal/extract",
        files={"file": ("题目截图.png", PNG_BYTES, "image/png")},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["provider"] == "multimodal"
    assert data["counts"]["extracted"] == 1
    assert data["counts"]["imported"] == 1
    batch = client.get("/api/imports").json()["items"][0]
    assert batch["kind"] == "multimodal" and batch["filename"] == "题目截图.png"
    assert batch["asset_id"], "原始材料应存为 asset 便于回溯"


def test_multimodal_missing_config_returns_409(client) -> None:
    response = client.post(
        "/api/multimodal/extract",
        files={"file": ("题目.png", PNG_BYTES, "image/png")},
    )
    assert response.status_code == 409
    assert "GEOBANK_AI" in response.json()["detail"]


def test_multimodal_unsupported_file_returns_400(client, monkeypatch) -> None:
    _configure_ai(monkeypatch)
    response = client.post(
        "/api/multimodal/extract",
        files={"file": ("virus.exe", b"MZ\x90\x00", "application/octet-stream")},
    )
    assert response.status_code == 400


def test_import_endpoint_rejects_broken_json(client) -> None:
    response = client.post("/api/import", content='{"content": "x",\n')
    assert response.status_code == 400
