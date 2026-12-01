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


def test_print_uses_natural_image_size() -> None:
    from app import print_view

    assert "max-height: 92mm" not in print_view.CSS
    assert "max-height: 200mm" in print_view.CSS


def test_print_image_style_uses_physical_width() -> None:
    from app import assets, print_view
    from conftest import PNG_BYTES

    record = assets.save(PNG_BYTES, "q1.png")
    style = print_view._image_style({"asset_id": record["id"]})
    assert style.startswith(' style="width:')
    assert "mm" in style


def test_display_size_prefers_declared_size() -> None:
    from app import assets
    from conftest import PNG_BYTES

    assert assets.display_size(PNG_BYTES, {"x-display_mm": [55.5, 33.3]}) == (55.5, 33.3)
    width, height = assets.display_size(PNG_BYTES, {"x-display_mm": [300, 200]})
    assert width <= assets.MAX_IMAGE_WIDTH_MM
    assert height <= assets.MAX_IMAGE_HEIGHT_MM
    assert abs(width / height - 300 / 200) < 0.01


def test_declared_display_size_survives_to_print(client, make_question) -> None:
    from app import assets
    from conftest import PNG_BYTES, SECTION_HEATING

    asset = assets.save(PNG_BYTES, "q.png")
    question = make_question(
        publish=True,
        content="原卷尺寸题（  ）",
        images=[
            {
                "role": "示意图",
                "asset_id": asset["id"],
                "spatial_meta": {"x-display_mm": [55.5, 33.3]},
            }
        ],
    )
    assert question["images"][0]["width_mm"] == 55.5
    assert question["images"][0]["height_mm"] == 33.3

    practice = client.post(
        "/api/practices",
        json={"section_code": SECTION_HEATING, "count": 1, "seed": "declared"},
    ).json()
    assert practice["item_count"] == 1
    html = client.get(f"/api/practices/{practice['id']}/print").text
    assert "width:55.5mm;height:33.3mm" in html


def test_pdf_display_size_keeps_ratio_and_dpi() -> None:
    import io

    from PIL import Image

    from app import assets, pdf

    def buffer_of(size: tuple[int, int], dpi: tuple[int, int] | None = None) -> io.BytesIO:
        buffer = io.BytesIO()
        Image.new("RGB", size, "white").save(buffer, format="PNG", dpi=dpi)
        buffer.seek(0)
        return buffer

    width, height = pdf._display_size(buffer_of((400, 300)))
    assert abs(width - 400 * 25.4 / assets.DEFAULT_IMAGE_DPI) < 0.5
    assert abs(height - 300 * 25.4 / assets.DEFAULT_IMAGE_DPI) < 0.5

    width, height = pdf._display_size(buffer_of((400, 300), dpi=(96, 96)))
    assert abs(width - 400 * 25.4 / 96) < 0.5

    width, height = pdf._display_size(buffer_of((4000, 3000)))
    assert width <= pdf.MAX_IMAGE_WIDTH_MM + 0.01
    assert height <= pdf.MAX_IMAGE_HEIGHT_MM + 0.01
    assert abs(width / height - 4 / 3) < 0.01


def test_docx_export(client, practice) -> None:
    response = client.get(f"/api/practices/{practice['id']}/docx?version=teacher&answers=post&source=answer")
    assert response.status_code == 200
    assert response.content[:2] == b"PK"
    assert "wordprocessingml" in response.headers["content-type"]
    assert "attachment" in response.headers["content-disposition"]

    import io
    import zipfile

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        document = archive.read("word/document.xml").decode("utf-8")
    assert "一、单选题" in document
    assert "答案：" in document
    assert "这是解析文本" in document


def test_docx_export_options_apply(client, practice) -> None:
    import io
    import zipfile

    response = client.get(
        f"/api/practices/{practice['id']}/docx?version=teacher&answers=none&source=none&paper=a3"
    )
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        document = archive.read("word/document.xml").decode("utf-8")
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "参考答案与解析" not in xml
    assert "这是解析文本" not in xml
    assert "A3" not in xml  # 纸张尺寸写在 sectPr，不应出现文字标签
    assert "<w:pgSz" in document


def test_docx_export_unknown_practice(client) -> None:
    assert client.get("/api/practices/nope/docx").status_code == 404


def test_docx_embeds_images() -> None:
    import io
    import zipfile

    from PIL import Image

    from app import assets, docx_export

    buffer = io.BytesIO()
    Image.new("RGB", (400, 300), "white").save(buffer, format="PNG", dpi=(96, 96))

    asset = assets.save(buffer.getvalue(), "q1.png")
    practice = {
        "title": "含图试卷",
        "created_at": "2026-01-01T00:00:00+00:00",
        "items": [
            {
                "position": 1,
                "snapshot": {
                    "question_id": "q1",
                    "content": "含图题（  ）",
                    "options": [
                        {"label": "A", "content": "甲"},
                        {"label": "B", "content": "乙"},
                    ],
                    "images": [{"asset_id": asset["id"], "caption": "示意图"}],
                    "answer": "A",
                    "analysis": "解析文本。",
                    "difficulty": 2,
                    "question_type": "单选",
                    "source_ref": "测试来源",
                    "group_id": None,
                },
            }
        ],
    }
    payload = docx_export.build(practice, "student", {"answers": "none"})
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert any(name.startswith("word/media") for name in archive.namelist())
        document = archive.read("word/document.xml").decode("utf-8")
    assert "示意图" in document
    assert "<w:drawing>" in document


def test_print_unknown_practice(client) -> None:
    assert client.get("/api/practices/nope/print").status_code == 404
