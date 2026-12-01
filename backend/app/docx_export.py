"""服务端 DOCX 导出（python-docx）：与打印页、PDF 共用同一套版式规则。

分节标题、每题元信息行、选项分列、材料块、答案位置都由 options 控制；
图片按原卷物理尺寸插入，与 PDF 走同一套 display_size 换算。
"""

from __future__ import annotations

import io

from . import assets

PAGE_MM = {"a4": (210, 297), "a3": (297, 420)}
MARGIN_MM = {"a4": (18, 16, 18, 16), "a3": (20, 18, 20, 18)}  # 上 右 下 左


def _image_stream(image: dict) -> io.BytesIO | None:
    asset_id = image.get("asset_id")
    if not asset_id:
        return None
    record = assets.get(asset_id)
    if record is None:
        return None
    try:
        data = assets.path_of(record).read_bytes()
    except (OSError, ValueError):
        return None
    if record["media_type"] in {"image/png", "image/jpeg"}:
        return io.BytesIO(data)
    try:  # GIF / WEBP 交给 Pillow 转 PNG
        from PIL import Image

        with Image.open(io.BytesIO(data)) as source:
            buffer = io.BytesIO()
            source.convert("RGB").save(buffer, format="PNG")
        buffer.seek(0)
        return buffer
    except Exception:  # noqa: BLE001 - 单张图失败不该让整份文档崩掉
        return None


def _size_mm(image: dict) -> tuple[float, float] | None:
    buffer = _image_stream(image)
    if buffer is None:
        return None
    try:
        return assets.display_size(buffer.getvalue(), image.get("spatial_meta"))
    except (OSError, ValueError):
        return None


def _set_run(run, size: float | None = None, bold: bool = False, color: str = "") -> None:
    from docx.shared import Pt, RGBColor

    if size:
        run.font.size = Pt(size)
    run.bold = bold
    if color:
        run.font.color.rgb = RGBColor.from_string(color)


def build(practice: dict, version: str = "student", options: dict | None = None) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt

    from .print_view import (
        arrange,
        difficulty_label,
        option_columns,
        resolve_options,
        section_numeral,
        subtitle,
        type_label,
    )

    opts = resolve_options(version, options)
    teacher = version == "teacher"
    items = practice.get("items") or []

    doc = Document()
    section = doc.sections[0]
    width_mm, height_mm = PAGE_MM.get(opts["paper"], PAGE_MM["a4"])
    top, right, bottom, left = MARGIN_MM.get(opts["paper"], MARGIN_MM["a4"])
    section.page_width = Mm(width_mm)
    section.page_height = Mm(height_mm)
    section.top_margin = Mm(top)
    section.bottom_margin = Mm(bottom)
    section.left_margin = Mm(left)
    section.right_margin = Mm(right)

    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(11)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    normal.paragraph_format.line_spacing = 1.35
    normal.paragraph_format.space_after = Pt(0)

    content_width = Mm(width_mm - left - right)

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_run(title.add_run(practice.get("title") or "同步练习"), size=16, bold=True)

    sub = subtitle(practice)
    if sub:
        line = doc.add_paragraph()
        line.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_run(line.add_run(sub), size=9.5, color="444444")
    created = (practice.get("created_at") or "")[:10]
    line = doc.add_paragraph()
    line.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_run(
        line.add_run(
            f"共 {len(items)} 题 · 生成日期 {created} · {'教师版' if teacher else '学生版'}"
        ),
        size=9.5,
        color="444444",
    )
    line = doc.add_paragraph()
    _set_run(line.add_run("班级：____________    姓名：____________    得分：__________"), size=9.5)

    ordered, sections = arrange(items)
    group_counts: dict[str, int] = {}
    for item in items:
        group_id = item["snapshot"].get("group_id")
        if group_id:
            group_counts[group_id] = group_counts.get(group_id, 0) + 1

    def meta_paragraph(snapshot: dict, sub_count: int) -> None:
        paragraph = doc.add_paragraph()
        left_bits = []
        created_at = (snapshot.get("created_at") or "").strip()
        if created_at:
            left_bits.append(created_at)
        if snapshot.get("used_in"):
            left_bits.append(f"被组卷 {snapshot['used_in']} 次")
        if opts["source"] == "before" and (snapshot.get("source_ref") or "").strip():
            left_bits.append(snapshot["source_ref"])
        right_bits = [type_label(snapshot.get("question_type"))]
        if sub_count > 1:
            right_bits.append(f"{sub_count}个小题")
        difficulty = difficulty_label(snapshot.get("difficulty"))
        if difficulty:
            right_bits.append(difficulty)
        _set_run(paragraph.add_run(" | ".join(left_bits) + "    "), size=8, color="888888")
        _set_run(paragraph.add_run(" · ".join(right_bits)), size=8, color="888888")

    def add_images(snapshot: dict) -> None:
        for image in snapshot.get("images") or []:
            size = _size_mm(image)
            buffer = _image_stream(image)
            if size is None or buffer is None:
                continue
            paragraph = doc.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            try:
                paragraph.add_run().add_picture(buffer, width=Mm(size[0]))
            except Exception:  # noqa: BLE001
                continue
            caption = (image.get("caption") or "").strip()
            if caption:
                caption_paragraph = doc.add_paragraph()
                caption_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                _set_run(caption_paragraph.add_run(caption), size=8.5, color="555555")

    def add_options(snapshot: dict) -> None:
        options_list = snapshot.get("options") or []
        if not options_list:
            return
        columns = option_columns(options_list)
        rows = (len(options_list) + columns - 1) // columns
        table = doc.add_table(rows=rows, cols=columns)
        table.autofit = False
        cell_width = int(content_width / columns)
        for index, option in enumerate(options_list):
            cell = table.cell(index // columns, index % columns)
            cell.width = cell_width
            paragraph = cell.paragraphs[0]
            _set_run(
                paragraph.add_run(
                    f'{option.get("label", "")}．{option.get("content", "")}'
                ),
                size=11,
            )

    def add_answer(snapshot: dict, prefix: str = "") -> None:
        paragraph = doc.add_paragraph()
        _set_run(paragraph.add_run(f"{prefix}答案："), size=9.5, bold=True, color="333333")
        _set_run(paragraph.add_run(snapshot.get("answer") or ""), size=9.5, color="333333")
        if opts["source"] == "answer" and (snapshot.get("source_ref") or "").strip():
            source_paragraph = doc.add_paragraph()
            _set_run(source_paragraph.add_run(f"来源：{snapshot['source_ref']}"), size=9.5, color="666666")
        if opts["analysis"] and (snapshot.get("analysis") or "").strip():
            analysis_paragraph = doc.add_paragraph()
            _set_run(analysis_paragraph.add_run(f"解析：{snapshot['analysis']}"), size=9.5, color="666666")
        paragraph.paragraph_format.space_before = Pt(3)

    number = 0
    for section_index, (label, members) in enumerate(sections, start=1):
        heading = doc.add_paragraph()
        heading.paragraph_format.space_before = Pt(10)
        heading.paragraph_format.space_after = Pt(4)
        _set_run(heading.add_run(f"{section_numeral(section_index)}、{label}"), size=12, bold=True)

        last_group = None
        for item in members:
            snapshot = item["snapshot"]
            group_id = snapshot.get("group_id")
            if group_id and group_id != last_group:
                material = str((snapshot.get("group") or {}).get("material") or "").strip()
                if material:
                    material_paragraph = doc.add_paragraph()
                    material_paragraph.paragraph_format.left_indent = Mm(4)
                    _set_run(material_paragraph.add_run("材料　"), size=10, bold=True, color="0f6b5c")
                    _set_run(material_paragraph.add_run(material), size=10, color="444444")
            last_group = group_id
            number += 1

            meta_paragraph(snapshot, group_counts.get(group_id, 1))
            stem = doc.add_paragraph()
            stem.paragraph_format.first_line_indent = Mm(7.4)
            _set_run(stem.add_run(f"{number}. "), size=11, bold=True)
            content = snapshot.get("content") or ""
            parts = content.split("\n")
            _set_run(stem.add_run(parts[0]), size=11)
            for extra in parts[1:]:
                stem.add_run().add_break()
                _set_run(stem.add_run(extra), size=11)
            add_options(snapshot)
            add_images(snapshot)
            if opts["answers"] == "post":
                add_answer(snapshot)
            if opts["blank"]:
                for _ in range(5):
                    doc.add_paragraph()

    if opts["answers"] == "tail" and ordered:
        doc.add_page_break()
        heading = doc.add_paragraph()
        heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_run(heading.add_run("参考答案与解析"), size=14, bold=True)
        for index, item in enumerate(ordered, start=1):
            add_answer(item["snapshot"], prefix=f"{index}. ")

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
