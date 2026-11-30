"""练习打印视图：服务端渲染的 A4 页面，学生版无答案，教师版附答案页。

不依赖前端框架；导出的 HTML 可离线打开、直接浏览器打印为 PDF。
"""

from __future__ import annotations

import base64
import html
from pathlib import Path

from . import assets

CSS = """
@page { size: A4; margin: 18mm 16mm 16mm; }
* { box-sizing: border-box; }
body { margin: 0; font-family: "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", "Source Han Sans SC", sans-serif;
       font-size: 11pt; line-height: 1.75; color: #111; background: #fff; }
.sheet { max-width: 180mm; margin: 0 auto; }
.sheet-head { text-align: center; border-bottom: 1.5px solid #111; padding-bottom: 8px; margin-bottom: 14px; }
.sheet-head h1 { font-size: 17pt; margin: 0 0 6px; letter-spacing: 1px; }
.sheet-head .sub { font-size: 9.5pt; color: #444; }
.sheet-info { display: flex; justify-content: space-between; font-size: 9.5pt; color: #333; margin: 10px 0 16px; }
article.q-item { break-inside: avoid; margin: 0 0 14px; }
.q-line { display: flex; gap: 6px; align-items: baseline; }
.q-no { font-weight: 700; }
.q-type { font-size: 8pt; color: #666; border: 1px solid #bbb; border-radius: 3px; padding: 0 4px; }
.q-content { white-space: pre-wrap; flex: 1; }
.q-options { list-style: none; margin: 4px 0 0; padding-left: 1.8em; }
.q-options li { padding: 1px 0; }
.q-images { display: flex; flex-wrap: wrap; gap: 10px; margin: 8px 0 0; }
.q-images figure { margin: 0; max-width: 62%; }
.q-images img { max-width: 100%; max-height: 92mm; }
.q-images figcaption { font-size: 8.5pt; color: #555; margin-top: 2px; }
.q-material { margin: 0 0 12px; padding: 8px 10px; border-left: 3px solid #0f6b5c; background: #f6f8f7;
              white-space: pre-wrap; font-size: 10.5pt; break-inside: avoid;
              break-after: avoid; page-break-after: avoid; }
.q-material .m-title { font-weight: 700; margin-right: 4px; color: #0f6b5c; }
.q-material .q-images { margin: 6px 0 0; }
.answers { break-before: page; page-break-before: always; }
.answers h2 { font-size: 15pt; text-align: center; margin: 0 0 14px; letter-spacing: 2px; }
.ans-item { break-inside: avoid; margin-bottom: 12px; }
.ans-no { font-weight: 700; margin-right: 4px; }
.ans-body { white-space: pre-wrap; }
.ans-analysis { color: #333; font-size: 10pt; margin-top: 2px; white-space: pre-wrap; }
.blank { color: #888; }
.toolbar { position: sticky; top: 0; display: flex; gap: 10px; align-items: center; justify-content: center;
           padding: 10px; background: #f6f7f9; border-bottom: 1px solid #ddd; font-size: 12px; }
.toolbar a, .toolbar button { font: inherit; padding: 5px 12px; border: 1px solid #0f6b5c; border-radius: 6px;
           background: #fff; color: #0f6b5c; text-decoration: none; cursor: pointer; }
.toolbar .active { background: #0f6b5c; color: #fff; }
@media print { .toolbar { display: none; } .sheet { max-width: none; margin: 0; } }
"""


def _image_src(image: dict, embed: bool) -> str:
    asset_id = image.get("asset_id")
    if not asset_id:
        return ""
    if not embed:
        return f"/api/assets/{asset_id}"
    record = assets.get(asset_id)
    if record is None:
        return ""
    try:
        data = assets.path_of(record).read_bytes()
    except (OSError, ValueError):
        return ""
    return f"data:{record['media_type']};base64,{base64.b64encode(data).decode()}"


def _render_question(index: int, snapshot: dict, embed: bool, with_answer: bool) -> str:
    parts = ['<article class="q-item">']
    parts.append(
        '<div class="q-line">'
        f'<span class="q-no">{index}.</span>'
        f'<span class="q-type">{html.escape(snapshot.get("question_type") or "")}</span>'
        f'<div class="q-content">{html.escape(snapshot.get("content") or "")}</div>'
        "</div>"
    )
    options = snapshot.get("options") or []
    if options:
        items = "".join(
            f'<li>{html.escape(option.get("label", ""))}. {html.escape(option.get("content", ""))}</li>'
            for option in options
        )
        parts.append(f'<ul class="q-options">{items}</ul>')
    figures = []
    for image in snapshot.get("images") or []:
        src = _image_src(image, embed)
        if not src:
            continue
        caption = html.escape(image.get("caption") or "")
        figures.append(
            f'<figure><img src="{src}" alt="{caption}" />'
            + (f"<figcaption>{caption}</figcaption>" if caption else "")
            + "</figure>"
        )
    if figures:
        parts.append(f'<div class="q-images">{"".join(figures)}</div>')
    if with_answer:
        answer = html.escape(snapshot.get("answer") or "")
        analysis = html.escape(snapshot.get("analysis") or "")
        parts.append(
            f'<div class="blank" style="margin-top:6px">答案：{answer}</div>'
            + (f'<div class="blank" style="font-size:10pt">解析：{analysis}</div>' if analysis else "")
        )
    parts.append("</article>")
    return "".join(parts)


def subtitle(practice: dict) -> str:
    """标题里已经含教材/节名时不再重复一行副标题。"""
    bits = [practice.get("volume_label") or "", practice.get("section_name") or ""]
    bits = [bit for bit in bits if bit]
    if not bits:
        return ""
    title = practice.get("title") or ""
    if all(bit in title for bit in bits):
        return ""
    return " · ".join(bits)


def _render_material(group: dict, embed: bool) -> str:
    if not group or not str(group.get("material") or "").strip():
        return ""
    parts = [
        '<section class="q-material">'
        f'<span class="m-title">材料</span>{html.escape(group.get("material") or "")}'
    ]
    figures = []
    for image in group.get("images") or []:
        src = _image_src(image, embed)
        if not src:
            continue
        caption = html.escape(image.get("caption") or "")
        figures.append(
            f'<figure><img src="{src}" alt="{caption}" />'
            + (f"<figcaption>{caption}</figcaption>" if caption else "")
            + "</figure>"
        )
    if figures:
        parts.append(f'<div class="q-images">{"".join(figures)}</div>')
    parts.append("</section>")
    return "".join(parts)


def render(practice: dict, version: str = "student", embed_images: bool = False) -> str:
    """version: student（无答案）/ teacher（文末附答案与解析页）。"""
    teacher = version == "teacher"
    title = html.escape(practice.get("title") or "同步练习")
    items = practice.get("items") or []

    sub = subtitle(practice)
    created = html.escape((practice.get("created_at") or "")[:10])

    body = []
    body.append('<div class="sheet">')
    body.append(
        '<div class="sheet-head">'
        f"<h1>{title}</h1>"
        + (f'<div class="sub">{html.escape(sub)}</div>' if sub else "")
        + f'<div class="sub">共 {len(items)} 题 · 生成日期 {created} · '
        f'{"教师版（含答案）" if teacher else "学生版"}</div>'
        "</div>"
    )
    body.append(
        '<div class="sheet-info"><span>班级：____________</span>'
        "<span>姓名：____________</span><span>得分：__________</span></div>"
    )
    last_group = None
    for index, item in enumerate(items, start=1):
        snapshot = item["snapshot"]
        group_id = snapshot.get("group_id")
        if group_id != last_group:
            if group_id:
                body.append(_render_material(snapshot.get("group") or {}, embed_images))
            last_group = group_id
        body.append(_render_question(index, snapshot, embed_images, with_answer=False))
    body.append("</div>")

    if teacher:
        answers = ['<div class="sheet answers">', "<h2>参考答案与解析</h2>"]
        for index, item in enumerate(items, start=1):
            snapshot = item["snapshot"]
            answer = html.escape(snapshot.get("answer") or "")
            analysis = html.escape(snapshot.get("analysis") or "")
            answers.append(
                '<div class="ans-item">'
                f'<span class="ans-no">{index}.</span><span class="ans-body">{answer}</span>'
                + (f'<div class="ans-analysis">{analysis}</div>' if analysis else "")
                + "</div>"
            )
        answers.append("</div>")
        body.append("".join(answers))

    toolbar = ""
    if not embed_images:
        other = "student" if teacher else "teacher"
        toolbar = (
            '<div class="toolbar">'
            f'<a class="{"active" if not teacher else ""}" href="?version=student">学生版</a>'
            f'<a class="{"active" if teacher else ""}" href="?version=teacher">教师版</a>'
            '<button type="button" onclick="window.print()">打印 / 保存为 PDF</button>'
            "</div>"
        )

    return (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\" />"
        f"<title>{title}</title><style>{CSS}</style></head><body>"
        f"{toolbar}{''.join(body)}</body></html>"
    )


def filename(practice: dict, version: str) -> str:
    safe = "".join(ch for ch in (practice.get("title") or "同步练习") if ch not in '\\/:*?"<>|').strip()
    return f"{safe or '同步练习'}-{'教师版' if version == 'teacher' else '学生版'}.html"
