"""打印页与导出：学生/教师版、HTML 导出、PDF。"""

from __future__ import annotations

import pytest

from conftest import SECTION_HEATING


@pytest.fixture()
def practice(client, make_question):
    for index in range(2):
        make_question(
            publish=True,
            content=f"导出测试题 {index}（  ）",
            difficulty=2,
            knowledge_points=[["自然地理", "地球上的大气", "大气的受热过程"]],
            options=[{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}],
            answer="A",
            analysis="这是解析文本。",
        )
    return client.post(
        "/api/practices", json={"section_code": SECTION_HEATING, "count": 2, "seed": "export"}
    ).json()


def test_print_versions(client, practice) -> None:
    student = client.get(f"/api/practices/{practice['id']}/print?version=student")
    assert student.status_code == 200
    assert "参考答案与解析" not in student.text
    assert "这是解析文本" not in student.text

    teacher = client.get(f"/api/practices/{practice['id']}/print?version=teacher")
    assert "参考答案与解析" in teacher.text
    assert "这是解析文本" in teacher.text

    assert client.get(f"/api/practices/{practice['id']}/print?version=nope").status_code == 400


def test_export_html_is_self_contained(client, practice) -> None:
    response = client.get(f"/api/practices/{practice['id']}/export?version=teacher")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert "<html" in response.text


def test_pdf_export(client, practice) -> None:
    from app import pdf

    response = client.get(f"/api/practices/{practice['id']}/pdf?version=teacher")
    if pdf.find_font() is None:
        assert response.status_code == 409
        assert "字体" in response.json()["detail"]
        pytest.skip("当前环境没有中文字体，跳过 PDF 内容校验")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert len(response.content) > 2000


def test_print_unknown_practice(client) -> None:
    assert client.get("/api/practices/nope/print").status_code == 404
