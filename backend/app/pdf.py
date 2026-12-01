"""服务端 PDF 导出（fpdf2 + 中文字体）。

字体查找顺序：GEOBANK_PDF_FONT → data/fonts/*.ttf|otf → 常见系统 CJK 字体。
找不到字体时抛 PdfUnavailable，接口返回 409 并说明如何补字体，而不是产出乱码 PDF。
"""

from __future__ import annotations

import io
import os
from pathlib import Path

from . import assets
from .config import settings

FONT_CANDIDATES = (
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simsun.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)
FONT_SUFFIXES = {".ttf", ".otf", ".ttc"}


class PdfUnavailable(RuntimeError):
    pass


def find_font() -> Path | None:
    override = os.environ.get("GEOBANK_PDF_FONT", "").strip()
    if override:
        path = Path(override).expanduser()
        # 覆盖路径写错不应让整个 PDF 功能不可用，继续按下面的顺序回退
        if path.is_file():
            return path

    fonts_dir = settings.data_dir / "fonts"
    if fonts_dir.is_dir():
        for candidate in sorted(fonts_dir.iterdir()):
            if candidate.suffix.lower() in FONT_SUFFIXES:
                return candidate

    for raw in FONT_CANDIDATES:
        path = Path(raw)
        if path.is_file():
            return path
    return None


def _image_bytes(image: dict) -> io.BytesIO | None:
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
    except Exception:  # noqa: BLE001 - 单张图失败不该让整份 PDF 崩掉
        return None


MAX_IMAGE_WIDTH_MM = assets.MAX_IMAGE_WIDTH_MM
MAX_IMAGE_HEIGHT_MM = assets.MAX_IMAGE_HEIGHT_MM


def _display_size(buffer: io.BytesIO, spatial_meta: dict | None = None) -> tuple[float, float]:
    """与打印页共用 assets.display_size，优先使用原文档记录的显示尺寸。"""
    return assets.display_size(buffer.getvalue(), spatial_meta)


def _meta_line(snapshot: dict, sub_count: int = 1, show_source: bool = True) -> str:
    """卷面元信息：日期 | 被组卷次数 | 来源　题型 · 小题数 · 难度。"""
    from .print_view import difficulty_label, type_label

    head = []
    created = (snapshot.get("created_at") or "").strip()
    if created:
        head.append(created)
    used = snapshot.get("used_in") or 0
    if used:
        head.append(f"被组卷 {used} 次")
    source = (snapshot.get("source_ref") or "").strip()
    if show_source and source:
        head.append(source)

    tail = [type_label(snapshot.get("question_type"))]
    if sub_count > 1:
        tail.append(f"{sub_count}个小题")
    difficulty = difficulty_label(snapshot.get("difficulty"))
    if difficulty:
        tail.append(difficulty)

    return (" | ".join(head) + "　　" + " · ".join(tail)).strip()


def _write_answer(pdf, snapshot: dict, opts: dict, prefix: str = "") -> None:
    """答案块：答案 / 来源 / 解析，按下载参数取舍。"""
    pdf.set_font("cn", size=10)
    pdf.set_text_color(60)
    lines = [f"{prefix}答案：{snapshot.get('answer') or ''}"]
    if opts["source"] == "answer":
        source = (snapshot.get("source_ref") or "").strip()
        if source:
            lines.append(f"来源：{source}")
    if opts["analysis"]:
        analysis = (snapshot.get("analysis") or "").strip()
        if analysis:
            lines.append(f"解析：{analysis}")
    pdf.multi_cell(0, 5.2, "\n".join(lines), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0)


def _write_options(pdf, options: list[dict]) -> None:
    """选项按固定列宽排版，与打印页保持同一套列数规则。"""
    from .print_view import option_columns

    if not options:
        return
    columns = option_columns(options)
    usable = pdf.w - pdf.l_margin - pdf.r_margin
    width = usable / columns
    line_height = 5.2
    cells = [
        f'{option.get("label", "")}．{option.get("content", "")}' for option in options
    ]
    for start in range(0, len(cells), columns):
        if pdf.will_page_break(line_height * 2):
            pdf.add_page()
        row = cells[start : start + columns]
        top = pdf.get_y()
        tallest = 0.0
        for index, text in enumerate(row):
            pdf.set_xy(pdf.l_margin + index * width, top)
            pdf.multi_cell(width, line_height, text, new_x="LMARGIN", new_y="NEXT")
            tallest = max(tallest, pdf.get_y() - top)
        pdf.set_y(top + tallest)


def build(practice: dict, version: str = "student", options: dict | None = None) -> bytes:
    from fpdf import FPDF

    font_path = find_font()
    if font_path is None:
        raise PdfUnavailable(
            "未找到中文字体：请把 .ttf/.ttc 字体放到 data/fonts/，或设置 GEOBANK_PDF_FONT"
        )

    teacher = version == "teacher"
    items = practice.get("items") or []

    from .print_view import PAGE_SIZES, resolve_options

    opts = resolve_options(version, options)

    class Document(FPDF):
        def footer(self):
            self.set_y(-14)
            self.set_font("cn", size=8)
            self.set_text_color(120)
            self.cell(0, 6, f"第 {self.page_no()} 页", align="C")
            self.set_text_color(0)

    pdf = Document(format=PAGE_SIZES.get(opts["paper"], ("A4",))[0])
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.set_margins(left=18, top=16, right=18)
    try:
        pdf.add_font("cn", "", str(font_path))
    except Exception as exc:  # noqa: BLE001 - ttc/字体损坏时给出可读提示
        raise PdfUnavailable(f"字体加载失败（{font_path.name}）：{exc}")
    pdf.add_page()
    pdf.set_font("cn", size=16)
    pdf.multi_cell(0, 9, practice.get("title") or "同步练习", align="C", new_x="LMARGIN", new_y="NEXT")

    from .print_view import subtitle

    meta = subtitle(practice)
    pdf.set_font("cn", size=9)
    pdf.set_text_color(90)
    if meta:
        pdf.multi_cell(0, 5, meta, align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.multi_cell(
        0,
        5,
        f"共 {len(items)} 题 · 生成日期 {(practice.get('created_at') or '')[:10]} · "
        f"{'教师版' if teacher else '学生版'}",
        align="C",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_text_color(0)
    pdf.ln(2)
    pdf.set_font("cn", size=9)
    pdf.cell(0, 6, "班级：____________    姓名：____________    得分：________", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    from .print_view import arrange, section_numeral

    group_counts: dict[str, int] = {}
    for item in items:
        group_id = item["snapshot"].get("group_id")
        if group_id:
            group_counts[group_id] = group_counts.get(group_id, 0) + 1

    ordered, sections = arrange(items)
    number = 0
    for section_index, (label, members) in enumerate(sections, start=1):
        pdf.set_font("cn", size=12)
        pdf.multi_cell(
            0, 7, f"{section_numeral(section_index)}、{label}", new_x="LMARGIN", new_y="NEXT"
        )
        pdf.ln(1)
        last_group = None
        for item in members:
            snapshot = item["snapshot"]
            group_id = snapshot.get("group_id")
            if group_id and group_id != last_group:
                material = str((snapshot.get("group") or {}).get("material") or "").strip()
                if material:
                    pdf.set_font("cn", size=9.5)
                    pdf.set_text_color(90)
                    pdf.multi_cell(
                        0, 5.4, "材料　" + material, new_x="LMARGIN", new_y="NEXT"
                    )
                    pdf.set_text_color(0)
                    pdf.ln(1)
            last_group = group_id
            number += 1

            pdf.set_font("cn", size=8)
            pdf.set_text_color(130)
            pdf.multi_cell(
                0,
                4.6,
                _meta_line(snapshot, group_counts.get(group_id, 1), show_source=opts["source"] == "before"),
                new_x="LMARGIN",
                new_y="NEXT",
            )
            pdf.set_text_color(0)

            pdf.set_font("cn", size=10.5)
            pdf.multi_cell(
                0,
                6,
                f"　　{number}. {snapshot.get('content') or ''}",
                new_x="LMARGIN",
                new_y="NEXT",
            )
            _write_options(pdf, snapshot.get("options") or [])
            for image in snapshot.get("images") or []:
                buffer = _image_bytes(image)
                if buffer is None:
                    continue
                try:
                    width_mm, height_mm = _display_size(buffer, image.get("spatial_meta"))
                    buffer.seek(0)
                    # 图放不下时整张移到下一页，避免跨页截断；题目本身仍由自动分页处理。
                    if pdf.y + height_mm + 10 > pdf.h - pdf.b_margin:
                        pdf.add_page()
                    pdf.image(buffer, w=width_mm, h=height_mm)
                    if image.get("caption"):
                        pdf.set_font("cn", size=8)
                        pdf.multi_cell(0, 4.5, image["caption"], new_x="LMARGIN", new_y="NEXT")
                        pdf.set_font("cn", size=10.5)
                except Exception:  # noqa: BLE001
                    continue
            if opts["answers"] == "post":
                pdf.ln(1)
                _write_answer(pdf, snapshot, opts)
            if opts["blank"]:
                pdf.ln(24)
            pdf.ln(2)

    if opts["answers"] == "tail" and ordered:
        pdf.add_page()
        pdf.set_font("cn", size=14)
        pdf.multi_cell(0, 8, "参考答案与解析", align="C", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)
        for index, item in enumerate(ordered, start=1):
            snapshot = item["snapshot"]
            pdf.set_text_color(0)
            _write_answer(pdf, snapshot, opts, prefix=f"{index}. ")
            pdf.ln(1)

    output = pdf.output()
    return bytes(output)
