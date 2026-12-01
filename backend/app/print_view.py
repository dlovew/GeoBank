"""练习打印视图：服务端渲染的卷面页面，学生版无答案，教师版可带答案页。

不依赖前端框架；导出的 HTML 可离线打开、直接浏览器打印为 PDF。
换题弹窗与下载弹窗的参数体系参照组卷网：答案位置 / 解析内容 / 试题来源 / 纸张 / 格式。
"""

from __future__ import annotations

import base64
import html
from pathlib import Path

from . import assets

PAGE_SIZES = {
    "a4": ("A4", "@page { size: A4; margin: 18mm 16mm 16mm; }"),
    "a3": ("A3", "@page { size: A3; margin: 20mm 18mm 18mm; }"),
}

CSS = """
__PAGE__
* { box-sizing: border-box; }
body { margin: 0; background: #eef0f3; color: #111; font-size: 11pt; line-height: 1.75;
       font-family: "Times New Roman", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", "Source Han Sans SC", sans-serif; }
.sheet { max-width: 180mm; margin: 0 auto; padding: 14mm 12mm; background: #fff;
         border-radius: 4px; box-shadow: 0 1px 8px rgba(0, 0, 0, .10); }
.sheet-head { text-align: center; border-bottom: 1.5px solid #111; padding-bottom: 8px; margin-bottom: 10px; }
.sheet-head h1 { font-size: 17pt; margin: 0 0 6px; letter-spacing: 1px; }
.sheet-head .sub { font-size: 9.5pt; color: #444; }
.sheet-info { display: flex; justify-content: space-between; font-size: 9.5pt; color: #333; margin: 8px 0 10px; }
.sec-title { font-size: 12pt; font-weight: 700; margin: 16px 0 8px; }
article.q-item { break-inside: avoid; margin: 0 0 12px; }
.q-meta { display: flex; align-items: center; gap: 6px; font-size: 8pt; color: #999; margin-bottom: 2px; }
.q-meta-left { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.q-src { color: #0f6b5c; background: #eef7f3; border-radius: 2px; padding: 0 6px; }
.q-meta-right { margin-left: auto; color: #888; }
.q-body { cursor: pointer; }
.q-actions { display: flex; justify-content: flex-end; align-items: center; gap: 8px; margin-top: 2px; }
.q-tip { font-size: 8pt; color: #aaa; }
.q-btn { font: inherit; font-size: 8pt; color: #0f6b5c; background: #fff; border: 1px solid #0f6b5c;
         border-radius: 3px; padding: 0 8px; cursor: pointer; }
.q-btn:disabled { color: #aaa; border-color: #ccc; cursor: default; }
.q-answer { display: none; margin: 6px 0 0; padding: 6px 10px; background: #f5f9f7;
            border-left: 3px solid #0f6b5c; font-size: 9.5pt; color: #222; white-space: pre-wrap; }
.q-answer.show { display: block; }
.q-stem { margin: 0; text-indent: 2em; white-space: pre-wrap; }
.q-stem .q-no { font-weight: 700; }
.q-opt-table { width: 100%; table-layout: fixed; border-collapse: collapse; margin: 2px 0 0; text-indent: 0; }
.q-opt-table td { padding: 1px 8px 1px 0; vertical-align: top; }
/* 按原卷物理尺寸排版：图片宽度由后端按 DPI 写成内联样式，小图不放大、大图只在超宽时收缩。 */
.q-images { display: flex; flex-wrap: wrap; gap: 8px 10px; margin: 6px 0 0; }
.q-images figure { margin: 0; max-width: 100%; }
.q-images img { display: block; width: auto; height: auto; max-width: 100%; max-height: 200mm; }
.q-images figcaption { font-size: 8.5pt; color: #555; margin-top: 2px; }
.q-material { margin: 0 0 10px; padding: 8px 10px; border-left: 3px solid #0f6b5c; background: #f6f8f7;
              white-space: pre-wrap; font-size: 10.5pt; break-inside: avoid;
              break-after: avoid; page-break-after: avoid; }
.q-material .m-title { font-weight: 700; margin-right: 4px; color: #0f6b5c; }
.q-material .q-images { margin: 6px 0 0; }
.q-ans-block { margin: 6px 0 0; padding: 6px 10px; background: #f5f9f7; border-left: 3px solid #0f6b5c;
               font-size: 9.5pt; color: #222; break-inside: avoid; }
.q-ans-block .ans-line { white-space: pre-wrap; }
.q-blank { height: 26mm; border-bottom: 1px dashed #ddd; margin: 6px 0 0; }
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
/* 弹窗：换题候选、下载参数 */
.gn-mask { position: fixed; inset: 0; background: rgba(0, 0, 0, .45); display: none;
           align-items: center; justify-content: center; z-index: 50; }
.gn-mask.show { display: flex; }
.gn-modal { width: 860px; max-width: 92vw; max-height: 86vh; background: #fff; border-radius: 6px;
            display: flex; flex-direction: column; box-shadow: 0 8px 30px rgba(0, 0, 0, .22); }
.gn-head { display: flex; align-items: center; justify-content: space-between; padding: 12px 16px;
           border-bottom: 1px solid #eee; }
.gn-head h3 { margin: 0; font-size: 14pt; }
.gn-close { border: 0; background: none; font-size: 16pt; line-height: 1; color: #999; cursor: pointer; }
.gn-body { padding: 12px 16px; overflow: auto; }
.gn-sub { font-size: 9pt; color: #666; margin-bottom: 10px; }
.gn-sub.error { color: #c0392b; }
.gn-foot { display: flex; justify-content: flex-end; gap: 8px; padding: 10px 16px; border-top: 1px solid #eee; }
.gn-btn { font: inherit; font-size: 10pt; padding: 5px 14px; border-radius: 4px;
          border: 1px solid #0f6b5c; background: #fff; color: #0f6b5c; cursor: pointer; }
.gn-btn.primary { background: #0f6b5c; color: #fff; }
.gn-btn:disabled { opacity: .6; cursor: default; }
.gn-card { border: 1px solid #e9e9e9; border-radius: 4px; padding: 10px 12px; margin-bottom: 10px; }
.gn-card .q-stem { font-size: 10.5pt; }
.gn-card-foot { display: flex; justify-content: flex-end; margin-top: 8px; }
.gn-row { display: flex; align-items: center; gap: 10px; margin: 0 0 12px; font-size: 10.5pt; }
.gn-row > .gn-label { width: 96px; color: #333; flex: none; white-space: nowrap; }
.gn-row select { font: inherit; font-size: 10.5pt; padding: 3px 6px; border: 1px solid #ccc; border-radius: 3px; }
.gn-opt { display: inline-flex; align-items: center; gap: 5px; padding: 3px 10px; margin-right: 8px;
          border: 1px solid #ddd; border-radius: 3px; cursor: pointer; }
.gn-opt input { margin: 0; }
.gn-opt:has(input:checked) { border-color: #0f6b5c; background: #eef7f3; color: #0f6b5c; }
@media print { .toolbar { display: none; } body { background: #fff; }
               .q-actions, .q-answer, .gn-mask { display: none !important; }
               .sheet { max-width: none; margin: 0; padding: 0; border-radius: 0; box-shadow: none; } }
"""

SCRIPT = """
(function () {
  var pid = "__PID__";
  var version = "__VERSION__";
  var currentPosition = null;

  var saved = sessionStorage.getItem("geobank.scroll");
  if (saved) {
    sessionStorage.removeItem("geobank.scroll");
    window.scrollTo(0, parseInt(saved, 10) || 0);
  }

  function qs(sel, root) { return (root || document).querySelector(sel); }
  function postJSON(url, body) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (res) {
      return res.json().then(function (data) {
        if (!res.ok) throw new Error(data.detail || "操作失败");
        return data;
      });
    });
  }

  var cards = document.querySelectorAll(".q-item");
  for (var i = 0; i < cards.length; i++) {
    (function (card) {
      var body = qs(".q-body", card);
      var panel = qs(".q-answer", card);
      if (!body || !panel) return;
      body.addEventListener("click", function () {
        if (panel.classList.contains("show")) { panel.classList.remove("show"); return; }
        panel.classList.add("show");
        if (panel.getAttribute("data-loaded")) return;
        panel.textContent = "加载中…";
        fetch("/api/practices/" + pid + "/items/" + card.getAttribute("data-position") + "/answer")
          .then(function (res) { return res.json(); })
          .then(function (data) {
            var text = "答案：" + (data.answer || "—");
            if (data.analysis) text += "\\n解析：" + data.analysis;
            panel.textContent = text;
            panel.setAttribute("data-loaded", "1");
          })
          .catch(function () { panel.textContent = "答案加载失败"; });
      });
    })(cards[i]);
  }

  var switchMask = qs("#gnSwitch");
  var switchBody = qs("#gnSwitchBody");
  var switchSub = qs("#gnSwitchSub");

  function closeSwitch() {
    switchMask.classList.remove("show");
    switchBody.innerHTML = "";
  }

  Array.prototype.forEach.call(document.querySelectorAll("[data-replace]"), function (btn) {
    btn.addEventListener("click", function (ev) {
      ev.stopPropagation();
      currentPosition = btn.getAttribute("data-replace");
      switchSub.className = "gn-sub";
      switchSub.textContent = "正在按同题型、相近难度检索候选…";
      switchBody.innerHTML = "";
      switchMask.classList.add("show");
      fetch("/api/practices/" + pid + "/items/" + currentPosition + "/candidates?limit=10")
        .then(function (res) {
          return res.json().then(function (data) {
            if (!res.ok) throw new Error(data.detail || "检索失败");
            return data;
          });
        })
        .then(function (data) {
          if (!data.items.length) {
            switchSub.textContent = "题库里没有可替换的同类型题目";
            return;
          }
          switchSub.textContent = "共 " + data.items.length + " 道候选，挑一道替换当前题";
          switchBody.innerHTML = data.items.map(function (item) {
            return item.html + '<div class="gn-card-foot">' +
              '<button type="button" class="gn-btn primary" data-pick="' + item.question_id + '">用这题替换</button>' +
              "</div>";
          }).join("");
        })
        .catch(function (err) {
          switchSub.className = "gn-sub error";
          switchSub.textContent = err.message || "检索失败";
        });
    });
  });

  if (switchMask) {
    switchMask.addEventListener("click", function (ev) { if (ev.target === switchMask) closeSwitch(); });
    qs("#gnSwitchClose").addEventListener("click", closeSwitch);
    switchBody.addEventListener("click", function (ev) {
      var btn = ev.target.closest ? ev.target.closest("[data-pick]") : null;
      if (!btn) return;
      btn.disabled = true;
      btn.textContent = "替换中…";
      postJSON("/api/practices/" + pid + "/items/" + currentPosition + "/replace", {
        question_id: btn.getAttribute("data-pick")
      })
        .then(function () {
          sessionStorage.setItem("geobank.scroll", String(window.scrollY));
          location.reload();
        })
        .catch(function (err) {
          btn.disabled = false;
          btn.textContent = "用这题替换";
          switchSub.className = "gn-sub error";
          switchSub.textContent = err.message || "替换失败";
        });
    });
  }

  var exportMask = qs("#gnExport");
  function openExport() { exportMask.classList.add("show"); }
  function closeExport() { exportMask.classList.remove("show"); }
  if (exportMask) {
    qs("#btnExport").addEventListener("click", openExport);
    qs("#gnExportClose").addEventListener("click", closeExport);
    qs("#gnExportCancel").addEventListener("click", closeExport);
    exportMask.addEventListener("click", function (ev) { if (ev.target === exportMask) closeExport(); });
    qs("#gnExportGo").addEventListener("click", function () {
      function radio(name) {
        var picked = document.querySelector('input[name="' + name + '"]:checked');
        return picked ? picked.value : "";
      }
      var params = [
        "version=" + version,
        "answers=" + radio("exAnswers"),
        "source=" + radio("exSource"),
        "paper=" + radio("exPaper"),
        "analysis=" + (qs("#exAnalysis").checked ? 1 : 0),
        "blank=" + radio("exBlank")
      ].join("&");
      var format = radio("exFormat");
      var suffix = format === "docx" ? "/docx?" : format === "html" ? "/export?" : "/pdf?";
      var link = document.createElement("a");
      link.href = "/api/practices/" + pid + suffix + params;
      link.rel = "noopener";
      document.body.appendChild(link);
      link.click();
      link.remove();
      closeExport();
    });
  }
})();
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


def _image_style(image: dict) -> str:
    """把原卷上的物理尺寸写成内联样式，与 PDF 共用同一套尺寸换算。"""
    asset_id = image.get("asset_id")
    if not asset_id:
        return ""
    record = assets.get(asset_id)
    if record is None:
        return ""
    try:
        width_mm, height_mm = assets.display_size(
            assets.path_of(record).read_bytes(), image.get("spatial_meta")
        )
    except (OSError, ValueError):
        return ""
    return f' style="width:{width_mm:.1f}mm;height:{height_mm:.1f}mm"'


DIFFICULTY_LABELS = {1: "容易", 2: "较易", 3: "适中", 4: "较难", 5: "难"}
TYPE_LABELS = {
    "单选": "单选题",
    "单项选择": "单选题",
    "多选": "多选题",
    "多项选择": "多选题",
    "填空": "填空题",
    "判断": "判断题",
    "简答": "简答题",
    "综合": "综合题",
    "综合题": "综合题",
}
_CN_NUMERALS = "一二三四五六七八九十"

ANSWER_MODES = {"tail", "post", "none"}
SOURCE_MODES = {"before", "answer", "none"}


def type_label(raw: str | None) -> str:
    """把题库里的题型短标签补成卷面用语（单选 → 单选题）。"""
    text = (raw or "").strip()
    if not text:
        return "试题"
    if text in TYPE_LABELS:
        return TYPE_LABELS[text]
    return text if text.endswith("题") else f"{text}题"


def difficulty_label(level: object) -> str:
    if isinstance(level, int):
        return DIFFICULTY_LABELS.get(level, "")
    return ""


def section_numeral(position: int) -> str:
    if 1 <= position <= 10:
        return _CN_NUMERALS[position - 1]
    if 11 <= position < 20:
        return f"十{_CN_NUMERALS[position - 11]}"
    return str(position)


def resolve_options(version: str, options: dict | None = None) -> dict:
    """把下载弹窗的参数归一化；缺省值随学生版/教师版变化。"""
    teacher = version == "teacher"
    raw = dict(options or {})
    answers = raw.get("answers") or ("tail" if teacher else "none")
    if answers not in ANSWER_MODES:
        answers = "tail" if teacher else "none"
    source = raw.get("source") or "before"
    if source not in SOURCE_MODES:
        source = "before"
    paper = str(raw.get("paper") or "a4").lower()
    if paper not in PAGE_SIZES:
        paper = "a4"

    def flag(name: str, default: bool) -> bool:
        value = raw.get(name)
        return default if value is None else bool(value)

    return {
        "answers": answers,
        "source": source,
        "paper": paper,
        "analysis": flag("analysis", True),
        "blank": flag("blank", False),
    }


def option_columns(options: list[dict]) -> int:
    """A4 内容宽 180mm、11pt 中文每字约 3.9mm：四列每列约 7 字（含「A．」），两列约 17 字。"""
    if not options:
        return 1
    longest = max(len(str(option.get("content") or "")) for option in options)
    if longest <= 7:
        columns = 4
    elif longest <= 17:
        columns = 2
    else:
        columns = 1
    return max(1, min(columns, len(options)))


def _render_options(options: list[dict]) -> str:
    """选项按列宽排版：短选项四列、中等两列、长选项单列，靠固定表格保证对齐。"""
    if not options:
        return ""
    columns = option_columns(options)
    cells = [
        f'<td>{html.escape(str(option.get("label") or ""))}．{html.escape(str(option.get("content") or ""))}</td>'
        for option in options
    ]
    rows = []
    for start in range(0, len(cells), columns):
        chunk = cells[start : start + columns]
        chunk += ["<td></td>"] * (columns - len(chunk))
        rows.append(f"<tr>{''.join(chunk)}</tr>")
    return f'<table class="q-opt-table">{"".join(rows)}</table>'


def _meta_row(snapshot: dict, sub_count: int = 1, show_source: bool = True) -> str:
    left = []
    created = (snapshot.get("created_at") or "").strip()
    if created:
        left.append(f'<span class="q-date">{html.escape(created)}</span>')
    used = snapshot.get("used_in") or 0
    if used:
        left.append(f'<span class="q-used">被组卷 {used} 次</span>')
    source = (snapshot.get("source_ref") or "").strip()
    if show_source and source:
        left.append(f'<span class="q-src">{html.escape(source)}</span>')

    right = [html.escape(type_label(snapshot.get("question_type")))]
    if sub_count > 1:
        right.append(f"{sub_count}个小题")
    difficulty = difficulty_label(snapshot.get("difficulty"))
    if difficulty:
        right.append(difficulty)
    return (
        '<div class="q-meta">'
        f'<span class="q-meta-left">{" | ".join(left)}</span>'
        f'<span class="q-meta-right">{" · ".join(right)}</span>'
        "</div>"
    )


def _answer_block(snapshot: dict, opts: dict, prefix: str = "") -> str:
    rows = [
        f'<div class="ans-line"><b>{prefix}答案：</b>{html.escape(snapshot.get("answer") or "")}</div>'
    ]
    if opts["source"] == "answer":
        source = (snapshot.get("source_ref") or "").strip()
        if source:
            rows.append(f'<div class="ans-line"><b>来源：</b>{html.escape(source)}</div>')
    if opts["analysis"]:
        analysis = (snapshot.get("analysis") or "").strip()
        if analysis:
            rows.append(f'<div class="ans-line"><b>解析：</b>{html.escape(analysis)}</div>')
    return f'<div class="q-ans-block">{"".join(rows)}</div>'


def _render_images(snapshot: dict, embed: bool) -> str:
    figures = []
    for image in snapshot.get("images") or []:
        src = _image_src(image, embed)
        if not src:
            continue
        caption = html.escape(image.get("caption") or "")
        style = _image_style(image)
        figures.append(
            f'<figure><img src="{src}" alt="{caption}"{style} />'
            + (f"<figcaption>{caption}</figcaption>" if caption else "")
            + "</figure>"
        )
    return f'<div class="q-images">{"".join(figures)}</div>' if figures else ""


def candidate_html(snapshot: dict) -> str:
    """换题弹窗里的单张候选卡片（不编号，其余与卷面一致）。"""
    parts = ['<div class="gn-card">']
    parts.append(_meta_row(snapshot, 1, show_source=True))
    parts.append(f'<p class="q-stem">{html.escape(snapshot.get("content") or "")}</p>')
    parts.append(_render_options(snapshot.get("options") or []))
    parts.append(_render_images(snapshot, embed=False))
    parts.append("</div>")
    return "".join(parts)


def _render_question(
    index: int,
    snapshot: dict,
    embed: bool,
    opts: dict,
    sub_count: int = 1,
    item_position: int | None = None,
    interactive: bool = False,
) -> str:
    position_attr = f' data-position="{item_position}"' if item_position else ""
    parts = [f'<article class="q-item"{position_attr}>']
    parts.append(_meta_row(snapshot, sub_count, show_source=opts["source"] == "before"))
    parts.append('<div class="q-body">')
    parts.append(
        f'<p class="q-stem"><span class="q-no">{index}.</span> '
        f'{html.escape(snapshot.get("content") or "")}</p>'
    )
    parts.append(_render_options(snapshot.get("options") or []))
    parts.append(_render_images(snapshot, embed))
    if opts["answers"] == "post":
        parts.append(_answer_block(snapshot, opts))
    parts.append("</div>")
    if opts["blank"]:
        parts.append('<div class="q-blank"></div>')
    if interactive and item_position:
        parts.append(
            '<div class="q-actions"><span class="q-tip">点击题目查看答案与解析</span>'
            f'<button type="button" class="q-btn" data-replace="{item_position}">换一题</button></div>'
        )
        parts.append('<div class="q-answer"></div>')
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
        style = _image_style(image)
        figures.append(
            f'<figure><img src="{src}" alt="{caption}"{style} />'
            + (f"<figcaption>{caption}</figcaption>" if caption else "")
            + "</figure>"
        )
    if figures:
        parts.append(f'<div class="q-images">{"".join(figures)}</div>')
    parts.append("</section>")
    return "".join(parts)


def arrange(items: list[dict]) -> tuple[list[dict], list[tuple[str, list[dict]]]]:
    """按题型分节；同一材料组整体跟随首个成员，避免材料与题目被拆到两节。"""
    units: list[tuple[str, list[dict]]] = []
    groups: dict[str, list[dict]] = {}
    for item in items:
        snapshot = item["snapshot"]
        group_id = snapshot.get("group_id")
        if not group_id:
            units.append((type_label(snapshot.get("question_type")), [item]))
            continue
        members = groups.get(group_id)
        if members is not None:
            members.append(item)
            continue
        members = [item]
        groups[group_id] = members
        units.append((type_label(snapshot.get("question_type")), members))

    sections: list[tuple[str, list[dict]]] = []
    slots: dict[str, int] = {}
    for label, members in units:
        slot = slots.get(label)
        if slot is None:
            slots[label] = len(sections)
            sections.append((label, list(members)))
            continue
        sections[slot][1].extend(members)

    ordered = [item for _, members in sections for item in members]
    return ordered, sections


def _stylesheet(paper: str) -> str:
    page_rule = PAGE_SIZES.get(paper, PAGE_SIZES["a4"])[1]
    return CSS.replace("__PAGE__", page_rule)


def _version_href(version: str, opts: dict) -> str:
    params = [
        f"version={version}",
        f"answers={opts['answers']}",
        f"source={opts['source']}",
        f"paper={opts['paper']}",
        f"analysis={int(opts['analysis'])}",
        f"blank={int(opts['blank'])}",
    ]
    return "?" + "&".join(params)


def _export_modal(opts: dict) -> str:
    def choices(name: str, pairs: list[tuple[str, str]], current: str) -> str:
        return "".join(
            '<label class="gn-opt">'
            f'<input type="radio" name="{name}" value="{value}"'
            f'{" checked" if value == current else ""}>{text}</label>'
            for value, text in pairs
        )

    answers = choices(
        "exAnswers",
        [("tail", "卷尾"), ("post", "题后"), ("none", "不显示")],
        opts["answers"],
    )
    sources = choices(
        "exSource",
        [("none", "不显示"), ("before", "题文前"), ("answer", "答案处")],
        opts["source"],
    )
    papers = choices("exPaper", [(key, key.upper()) for key in PAGE_SIZES], opts["paper"])
    formats = choices(
        "exFormat",
        [("pdf", "PDF"), ("docx", "DOCX"), ("html", "HTML")],
        "pdf",
    )
    blanks = choices(
        "exBlank",
        [("0", "否"), ("1", "是")],
        "1" if opts["blank"] else "0",
    )
    analysis_checked = " checked" if opts["analysis"] else ""
    return (
        '<div class="gn-mask" id="gnExport"><div class="gn-modal">'
        '<div class="gn-head"><h3>试卷下载</h3>'
        '<button type="button" class="gn-close" id="gnExportClose">×</button></div>'
        '<div class="gn-body">'
        f'<div class="gn-row"><span class="gn-label">答案位置：</span>{answers}</div>'
        '<div class="gn-row"><span class="gn-label">解析内容：</span>'
        f'<label class="gn-opt"><input type="checkbox" id="exAnalysis"{analysis_checked}>解析</label></div>'
        f'<div class="gn-row"><span class="gn-label">试题来源：</span>{sources}</div>'
        f'<div class="gn-row"><span class="gn-label">纸张大小：</span>{papers}</div>'
        f'<div class="gn-row"><span class="gn-label">文件格式：</span>{formats}</div>'
        f'<div class="gn-row"><span class="gn-label">添加作答区域：</span>{blanks}</div>'
        "</div>"
        '<div class="gn-foot"><button type="button" class="gn-btn" id="gnExportCancel">取消</button>'
        '<button type="button" class="gn-btn primary" id="gnExportGo">下载</button></div>'
        "</div></div>"
    )


def _switch_modal() -> str:
    return (
        '<div class="gn-mask" id="gnSwitch"><div class="gn-modal">'
        '<div class="gn-head"><h3>试题替换</h3>'
        '<button type="button" class="gn-close" id="gnSwitchClose">×</button></div>'
        '<div class="gn-body"><div class="gn-sub" id="gnSwitchSub"></div>'
        '<div id="gnSwitchBody"></div></div>'
        "</div></div>"
    )


def render(
    practice: dict,
    version: str = "student",
    embed_images: bool = False,
    interactive: bool | None = None,
    options: dict | None = None,
) -> str:
    """version: student / teacher；options: 下载弹窗那组参数（答案位置、来源、纸张等）。

    interactive: 点题看答案、单题换题；导出与嵌图场景默认关闭，避免把答案写进分发文件。
    """
    if interactive is None:
        interactive = not embed_images
    teacher = version == "teacher"
    opts = resolve_options(version, options)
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
        f'{"教师版" if teacher else "学生版"}</div>'
        "</div>"
    )
    body.append(
        '<div class="sheet-info"><span>班级：____________</span>'
        "<span>姓名：____________</span><span>得分：__________</span></div>"
    )

    ordered, sections = arrange(items)
    group_counts: dict[str, int] = {}
    for item in items:
        group_id = item["snapshot"].get("group_id")
        if group_id:
            group_counts[group_id] = group_counts.get(group_id, 0) + 1

    position = 0
    for section_index, (label, members) in enumerate(sections, start=1):
        body.append(
            f'<h2 class="sec-title">{section_numeral(section_index)}、{html.escape(label)}</h2>'
        )
        last_group = None
        for item in members:
            snapshot = item["snapshot"]
            group_id = snapshot.get("group_id")
            if group_id and group_id != last_group:
                body.append(_render_material(snapshot.get("group") or {}, embed_images))
            last_group = group_id
            position += 1
            body.append(
                _render_question(
                    position,
                    snapshot,
                    embed_images,
                    opts,
                    sub_count=group_counts.get(group_id, 1),
                    item_position=item.get("position"),
                    interactive=interactive,
                )
            )
    body.append("</div>")

    if opts["answers"] == "tail" and ordered:
        answers = ['<div class="sheet answers">', "<h2>参考答案与解析</h2>"]
        for index, item in enumerate(ordered, start=1):
            snapshot = item["snapshot"]
            answers.append(
                f'<div class="ans-item">{_answer_block(snapshot, opts, prefix=f"{index}. ")}</div>'
            )
        answers.append("</div>")
        body.append("".join(answers))

    toolbar = ""
    if not embed_images:
        toolbar = (
            '<div class="toolbar">'
            f'<a class="{"active" if not teacher else ""}" href="{_version_href("student", opts)}">学生版</a>'
            f'<a class="{"active" if teacher else ""}" href="{_version_href("teacher", opts)}">教师版</a>'
            '<button type="button" id="btnExport">试卷下载</button>'
            '<button type="button" onclick="window.print()">打印 / 存为 PDF</button>'
            "</div>"
        )

    modals = ""
    script = ""
    if interactive and practice.get("id"):
        pid = html.escape(str(practice["id"]))
        modals = _switch_modal() + _export_modal(opts)
        script = (
            "<script>"
            + SCRIPT.replace("__PID__", pid).replace("__VERSION__", "teacher" if teacher else "student")
            + "</script>"
        )

    return (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\" />"
        f"<title>{title}</title><style>{_stylesheet(opts['paper'])}</style></head><body>"
        f"{toolbar}{''.join(body)}{modals}{script}</body></html>"
    )


def filename(practice: dict, version: str) -> str:
    safe = "".join(ch for ch in (practice.get("title") or "同步练习") if ch not in '\\/:*?"<>|').strip()
    return f"{safe or '同步练习'}-{'教师版' if version == 'teacher' else '学生版'}.html"
