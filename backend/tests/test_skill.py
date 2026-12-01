"""技能包（含 pack.py）与试卷 zip 导入测试。"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

from conftest import PNG_BYTES, ROOT

PACK_SCRIPT = ROOT / "skill" / "pack.py"


def _jsonl(records: list[dict]) -> str:
    return "\n".join(json.dumps(record, ensure_ascii=False) for record in records)


def _record(content: str, **overrides) -> dict:
    record = {
        "schema_version": "1.0.0",
        "content": content,
        "options": [{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}],
        "answer": "A",
        "difficulty": 2,
        "question_type": "单项选择",
        "knowledge_points": [["自然地理", "地球上的大气", "大气的受热过程"]],
        "source": "skill导入",
    }
    record.update(overrides)
    return record


def _run_pack(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(PACK_SCRIPT), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def test_skill_info_serves_prompt_and_manifest(client) -> None:
    response = client.get("/api/skill")
    assert response.status_code == 200
    data = response.json()
    assert data["contract_version"] == "1.1.0"
    assert data["knowledge_points"] > 0
    assert "GeoBank" in data["prompt"]
    assert "本机知识点词表" in data["prompt"]
    assert "自然地理/地球上的大气/大气的受热过程" in data["prompt"]
    names = [item["name"] for item in data["files"]]
    assert "geobank-geo-import/SKILL.md" in names
    assert "geobank-geo-import/pack.py" in names
    assert "geobank-geo-import/knowledge.json" in names


def test_skill_download_is_portable_zip(client) -> None:
    response = client.get("/api/skill/download")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert "geobank-geo-import" in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = set(archive.namelist())
        for required in (
            "geobank-geo-import/SKILL.md",
            "geobank-geo-import/schema.json",
            "geobank-geo-import/knowledge.json",
            "geobank-geo-import/validate.py",
            "geobank-geo-import/pack.py",
            "geobank-geo-import/examples/example-questions.jsonl",
            "geobank-geo-import/README.txt",
        ):
            assert required in names, f"技能包缺少 {required}"
        schema = json.loads(archive.read("geobank-geo-import/schema.json"))
        assert "QuestionInput" in schema["$defs"]
        knowledge = json.loads(archive.read("geobank-geo-import/knowledge.json"))
        assert knowledge["nodes"]


def test_pack_builds_importable_zip(tmp_path, client) -> None:
    record = _record(
        "pack 打包读图题（  ）",
        question_type="综合题",
        knowledge_points=[["地理工具与地理实践", "地图", "等高线地形图"]],
        images=[{"file": "images/q1.png", "role": "地图", "caption": "图1 等高线"}],
    )
    (tmp_path / "questions.jsonl").write_text(_jsonl([record]), encoding="utf-8")
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "q1.png").write_bytes(PNG_BYTES)

    result = _run_pack(tmp_path, "questions.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    archive_path = tmp_path / "questions.zip"
    assert archive_path.is_file()
    with zipfile.ZipFile(archive_path) as archive:
        assert set(archive.namelist()) == {"questions.jsonl", "images/q1.png"}

    response = client.post(
        "/api/import/zip",
        files={"file": ("questions.zip", archive_path.read_bytes(), "application/zip")},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["counts"]["imported"] == 1
    assert data["counts"]["images_saved"] == 1


def test_pack_makes_edge_white_transparent(tmp_path, client) -> None:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (60, 60), "white")
    ImageDraw.Draw(image).rectangle((15, 15, 44, 44), outline="black", width=3)
    (tmp_path / "images").mkdir()
    image.save(tmp_path / "images" / "q1.jpg", format="JPEG")
    record = _record(
        "pack 白底透明题（  ）",
        question_type="综合题",
        images=[
            {
                "file": "images/q1.jpg",
                "role": "示意图",
                "caption": "图1",
                "spatial_meta": {"x-display_mm": [100, 80]},
            }
        ],
    )
    (tmp_path / "questions.jsonl").write_text(_jsonl([record]), encoding="utf-8")

    result = _run_pack(tmp_path, "questions.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    with zipfile.ZipFile(tmp_path / "questions.zip") as archive:
        body = json.loads(archive.read("questions.jsonl").decode("utf-8").strip())
        assert body["images"][0]["file"] == "images/q1.png"
        stored = archive.read("images/q1.png")
    converted = Image.open(io.BytesIO(stored)).convert("RGBA")
    assert converted.getpixel((0, 0))[3] == 0        # 边缘白底透明
    assert converted.getpixel((30, 30))[3] == 255    # 图内白块保留
    assert body["images"][0]["spatial_meta"]["x-display_mm"] == [
        round(100 * converted.width / 60, 1),
        round(80 * converted.height / 60, 1),
    ]
    imported = client.post(
        "/api/import/zip",
        files={"file": ("questions.zip", (tmp_path / "questions.zip").read_bytes(), "application/zip")},
    )
    assert imported.status_code == 200, imported.text
    question_id = imported.json()["imported"][0]["id"]
    stored_meta = client.get(f"/api/questions/{question_id}").json()["images"][0]["spatial_meta"]
    assert stored_meta["x-display_mm"] == body["images"][0]["spatial_meta"]["x-display_mm"]

    kept = _run_pack(tmp_path, "questions.jsonl", "--keep-white-background")
    assert kept.returncode == 0, kept.stdout + kept.stderr
    with zipfile.ZipFile(tmp_path / "questions.zip") as archive:
        assert "images/q1.jpg" in archive.namelist()


def test_pack_rejects_missing_image_then_allows_drop(tmp_path, client) -> None:
    record = _record(
        "pack 缺图题（  ）",
        images=[{"file": "images/missing.png", "role": "示意图", "caption": "图1"}],
    )
    (tmp_path / "questions.jsonl").write_text(_jsonl([record]), encoding="utf-8")

    failed = _run_pack(tmp_path, "questions.jsonl")
    assert failed.returncode == 1
    assert "找不到图片文件" in failed.stdout + failed.stderr
    assert not (tmp_path / "questions.zip").exists()

    allowed = _run_pack(tmp_path, "questions.jsonl", "--allow-missing-images")
    assert allowed.returncode == 0, allowed.stdout + allowed.stderr
    with zipfile.ZipFile(tmp_path / "questions.zip") as archive:
        body = json.loads(archive.read("questions.jsonl").decode("utf-8").strip())
    assert "images" not in body


def test_pack_group_image_and_import(tmp_path, client) -> None:
    group = {
        "ref": "g1",
        "material": "共享材料正文。",
        "images": [{"file": "images/g1.png", "role": "地图", "caption": "图1", "order": 1}],
    }
    records = [
        _record("pack 组题一（  ）", group=group),
        _record("pack 组题二（  ）", answer="B", group=group),
    ]
    (tmp_path / "questions.jsonl").write_text(_jsonl(records), encoding="utf-8")
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "g1.png").write_bytes(PNG_BYTES)

    result = _run_pack(tmp_path, "questions.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    with zipfile.ZipFile(tmp_path / "questions.zip") as archive:
        assert set(archive.namelist()) == {"questions.jsonl", "images/g1.png"}

    response = client.post(
        "/api/import/zip",
        files={"file": ("questions.zip", (tmp_path / "questions.zip").read_bytes(), "application/zip")},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["counts"]["imported"] == 2
    assert data["counts"]["images_saved"] == 1
    first = client.get(f"/api/questions/{data['imported'][0]['id']}").json()
    assert first["group"]["material"] == "共享材料正文。"
    assert first["group"]["images"][0]["asset_id"]


def test_pack_rejects_non_contiguous_group(tmp_path) -> None:
    group_a = {"ref": "g1", "material": "材料 A。"}
    group_b = {"ref": "g2", "material": "材料 B。"}
    records = [
        _record("组题一（  ）", group=group_a),
        _record("组题二（  ）", group=group_b),
        _record("组题三（  ）", group=group_a),
    ]
    (tmp_path / "questions.jsonl").write_text(_jsonl(records), encoding="utf-8")
    result = _run_pack(tmp_path, "questions.jsonl")
    assert result.returncode == 1
    assert "不连续" in result.stdout + result.stderr


def test_import_records_skill_batch(client) -> None:
    response = client.post("/api/import", content=_jsonl([_record("技能批次记录题（  ）")]))
    assert response.status_code == 200
    data = response.json()
    assert data["batch"]["kind"] == "skill"
    assert data["batch"]["counts"]["imported"] == 1
    assert client.get("/api/imports").json()["items"][0]["kind"] == "skill"


def test_import_defaults_source_to_skill(client) -> None:
    record = _record("缺省来源的题目（  ）")
    record.pop("source")
    data = client.post("/api/import", content=_jsonl([record])).json()
    question = client.get(f"/api/questions/{data['imported'][0]['id']}").json()
    assert question["source"] == "skill导入"
