"""pytest 公共装置：独立数据目录、TestClient、每测试清理业务表。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"

# 必须在导入 app 之前设定，config.settings 在模块导入时即固化
_TMP = Path(tempfile.mkdtemp(prefix="geobank-test-"))
os.environ["GEOBANK_DATA_DIR"] = str(_TMP / "data")
os.environ["GEOBANK_LOG_LEVEL"] = "ERROR"
for key in ("GEOBANK_AI_BASE_URL", "GEOBANK_AI_API_KEY", "GEOBANK_AI_MODEL", "GEOBANK_AI_TIMEOUT"):
    os.environ.pop(key, None)

sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(ROOT / "skill"))
sys.path.insert(0, str(ROOT / "tools"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000008000000080806000000c40fbe8b0000001449444154285363646060f8cf4004601c55485f850012400ef796907ea80000000049454e44ae426082"
)

# 演示用的知识点（都在词表里）
KP_HEATING = ["自然地理", "地球上的大气", "大气的受热过程"]
KP_CIRCULATION = ["自然地理", "地球上的大气", "大气运动"]
KP_CLIMATE = ["自然地理", "地球上的大气", "气候类型与气候变化"]
KP_CONTOUR = ["地理工具与地理实践", "地图", "等高线地形图"]

SECTION_HEATING = "renjiao-gz-bx1-u2s2"  # 第二节 大气受热过程和大气运动（heating + circulation）
SECTION_CONTOUR = "renjiao-gz-bx1-u4s2"  # 第二节 地貌的观察（tools.map.contour）


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def _clean_tables(client):
    yield
    from app import db
    from app.config import settings

    with db.session() as connection:
        for table in (
            "practice_items",
            "practices",
            "question_images",
            "question_options",
            "question_knowledge_points",
            "review_log",
            "questions",
            "question_group_images",
            "question_groups",
            "coursewares",
            "import_batches",
            "assets",
            "assessment_items",
            "assessments",
        ):
            connection.execute(f"DELETE FROM {table}")
    shutil.rmtree(settings.asset_dir, ignore_errors=True)


def question_payload(**overrides) -> dict:
    payload = {
        "schema_version": "1.0.0",
        "content": "近地面大气的主要直接热源是（  ）",
        "options": [
            {"label": "A", "content": "太阳短波辐射"},
            {"label": "B", "content": "地面长波辐射"},
            {"label": "C", "content": "大气逆辐射"},
        ],
        "answer": "B",
        "difficulty": 2,
        "question_type": "单项选择",
        "knowledge_points": [KP_HEATING],
        "source": "手动录入",
    }
    payload.update(overrides)
    return payload


@pytest.fixture()
def make_question(client):
    counter = {"n": 0}

    def _make(publish: bool = False, **overrides) -> dict:
        counter["n"] += 1
        payload = question_payload(**overrides)
        payload.setdefault("source_ref", f"测试题 {counter['n']}")
        response = client.post("/api/questions", json=payload)
        assert response.status_code == 200, response.text
        record = response.json()
        if publish:
            client.post(f"/api/questions/{record['id']}/review", json={"action": "approve"})
            client.post(f"/api/questions/{record['id']}/review", json={"action": "publish"})
            record = client.get(f"/api/questions/{record['id']}").json()
        return record

    return _make


@pytest.fixture()
def tmp_upload_dir(tmp_path):
    return tmp_path
