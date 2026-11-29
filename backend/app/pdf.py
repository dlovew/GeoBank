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


def _display_width(buffer: io.BytesIO, max_mm: float = 100.0) -> float:
    """按图片原始像素换算显示宽度（96dpi），避免小图被拉成整页。"""
    try:
        from PIL import Image

        with Image.open(buffer) as image:
            pixels = image.size[0]
        return max(20.0, min(max_mm, pixels * 25.4 / 96))
    except Exception:  # noqa: BLE001
        return max_mm


def build(practice: dict, version: str = "student") -> bytes:
    from fpdf import FPDF

    font_path = find_font()
    if font_path is None:
        raise PdfUnavailable(
            "未找到中文字体：请把 .ttf/.ttc 字体放到 data/fonts/，或设置 GEOBANK_PDF_FONT"
        )

    teacher = version == "teacher"
    items = practice.get("items") or []

    class Document(FPDF):
        def footer(self):
            self.set_y(-14)
            self.set_font("cn", size=8)
            self.set_text_color(120)
            self.cell(0, 6, f"第 {self.page_no()} 页", align="C")
            self.set_text_color(0)

    pdf = Document(format="A4")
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
        f"{'教师版（含答案）' if teacher else '学生版'}",
        align="C",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_text_color(0)
    pdf.ln(2)
    pdf.set_font("cn", size=9)
    pdf.cell(0, 6, "班级：____________    姓名：____________    得分：________", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    for index, item in enumerate(items, start=1):
        snapshot = item["snapshot"]
        pdf.set_font("cn", size=10.5)
        head = f"{index}. [{snapshot.get('question_type') or ''}] "
        pdf.multi_cell(
            0,
            6,
            head + (snapshot.get("content") or ""),
            new_x="LMARGIN",
            new_y="NEXT",
        )
        for option in snapshot.get("options") or []:
            pdf.set_x(pdf.l_margin + 6)
            pdf.multi_cell(
                0,
                5.5,
                f"{option.get('label', '')}. {option.get('content', '')}",
                new_x="LMARGIN",
                new_y="NEXT",
            )
        for image in snapshot.get("images") or []:
            buffer = _image_bytes(image)
            if buffer is None:
                continue
            try:
                width_mm = _display_width(buffer)
                buffer.seek(0)
                pdf.image(buffer, w=width_mm)
                if image.get("caption"):
                    pdf.set_font("cn", size=8)
                    pdf.multi_cell(0, 4.5, image["caption"], new_x="LMARGIN", new_y="NEXT")
                    pdf.set_font("cn", size=10.5)
            except Exception:  # noqa: BLE001
                continue
        pdf.ln(2)

    if teacher:
        pdf.add_page()
        pdf.set_font("cn", size=14)
        pdf.multi_cell(0, 8, "参考答案与解析", align="C", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)
        for index, item in enumerate(items, start=1):
            snapshot = item["snapshot"]
            pdf.set_font("cn", size=10.5)
            pdf.multi_cell(
                0,
                6,
                f"{index}. {snapshot.get('answer') or ''}",
                new_x="LMARGIN",
                new_y="NEXT",
            )
            if snapshot.get("analysis"):
                pdf.set_font("cn", size=9.5)
                pdf.set_text_color(70)
                pdf.multi_cell(0, 5.5, snapshot["analysis"], new_x="LMARGIN", new_y="NEXT")
                pdf.set_text_color(0)
            pdf.ln(1)

    output = pdf.output()
    return bytes(output)
