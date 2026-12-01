"""HTTP 接口：目录、知识点、题库、导入、同步练习生成。"""

from __future__ import annotations

import json

from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from . import (
    assets,
    assessments,
    contract,
    coursewares,
    db,
    docx_export,
    imports,
    multimodal,
    pdf as pdf_export,
    practice,
    print_view,
    questions,
    skillpack,
)
from .catalog import catalog

router = APIRouter(prefix="/api")


class PracticeRequest(BaseModel):
    section_code: str | None = Field(default=None, description="教材某一节的 code")
    section_codes: list[str] = Field(default_factory=list, description="多节组卷的节 code 列表")
    knowledge_codes: list[str] = Field(default_factory=list, description="勾选的知识点 code")
    count: int = Field(default=6, ge=1, le=practice.MAX_COUNT)
    difficulty_quota: dict[str, int] | None = Field(
        default=None, description='各难度题量，如 {"1":2,"3":3,"5":1}'
    )
    question_type_quota: dict[str, int] | None = Field(
        default=None,
        description='各题型题量，如 {"单项选择":4,"综合题":2}',
    )
    regions: list[str] = Field(default_factory=list, description="优先抽取的来源地区，如 江苏、全国")
    year_from: int | None = Field(default=None, description="优先抽取该年份及之后的题，如 2023")
    seed: str = Field(default="", description="随机种子，同一 seed 结果可复现")
    max_per_code: int = Field(default=2, ge=1, le=10, description="同一知识点最多抽几题")
    include_answers: bool = True
    whole_groups: bool = Field(default=False, description="整组抽取：抽到材料组任一题时带入整组")


class PracticeSaveRequest(PracticeRequest):
    title: str = Field(default="", max_length=80, description="练习标题，留空用自动标题")


class ReplaceRequest(BaseModel):
    question_id: str = Field(min_length=1, description="用户在候选列表里选中的题目 id")


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _safe_filename(name: str | None) -> str:
    """还原中文文件名。

    浏览器按 WHATWG 以 UTF-8 原始字节提交 filename，Starlette 却按 latin-1 解码，
    于是拿到 "å¯¼å¦..."。这里把 latin-1 字符串还原成字节后依次按 utf-8 / gb18030 解码，
    兼容浏览器（UTF-8）与 Windows 命令行客户端（GBK）。
    """
    if not name:
        return ""
    try:
        raw = name.encode("latin-1")
    except UnicodeEncodeError:
        return name
    for encoding in ("utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return name


@router.get("/info", tags=["system"])
def info() -> dict:
    return {
        "database": db.stats(),
        "catalog": {
            "versions": len(catalog.versions()),
            "volumes": len(catalog.volumes),
            "sections": len(catalog.sections),
            "knowledge_nodes": len(catalog.nodes),
            "errors": catalog.errors,
        },
    }


@router.get("/catalog/versions", tags=["catalog"])
def catalog_versions() -> dict:
    return {"versions": catalog.versions()}


@router.get("/catalog/volumes/{code}", tags=["catalog"])
def catalog_volume(code: str) -> dict:
    detail = catalog.volume_detail(code)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"未知册次：{code}")
    return detail


@router.get("/catalog/sections/{code}", tags=["catalog"])
def catalog_section(code: str) -> dict:
    section = catalog.section(code)
    if section is None:
        raise HTTPException(status_code=404, detail=f"未知节：{code}")
    data = section.to_dict()
    data["volume_code"] = catalog.volume_of_section(code)
    return data


@router.get("/knowledge/tree", tags=["catalog"])
def knowledge_tree() -> dict:
    return {"nodes": catalog.tree, "errors": catalog.errors}


@router.get("/knowledge/lookup", tags=["catalog"])
def knowledge_lookup(q: str = Query(default="", max_length=40), limit: int = 20) -> dict:
    keyword = q.strip().lower()
    hits = []
    for node in catalog.nodes.values():
        haystack = [node.code, node.name, *node.aliases, node.path_text]
        if keyword and not any(keyword in item.lower() for item in haystack):
            continue
        hits.append(
            {
                "code": node.code,
                "name": node.name,
                "path": node.path_text,
                "level": node.level,
                "leaf": node.is_leaf,
            }
        )
    hits.sort(key=lambda item: (not item["leaf"], item["code"]))
    return {"total": len(hits), "items": hits[:limit]}


def _quota(payload: PracticeRequest) -> dict[int, int] | None:
    if not payload.difficulty_quota:
        return None
    try:
        return {int(key): int(value) for key, value in payload.difficulty_quota.items()}
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="difficulty_quota 必须是 {难度: 数量}")


def _generate(payload: PracticeRequest) -> dict:
    try:
        return practice.generate(
            section_code=payload.section_code,
            section_codes=payload.section_codes,
            knowledge_codes=payload.knowledge_codes,
            count=payload.count,
            difficulty_quota=_quota(payload),
            question_type_quota=payload.question_type_quota,
            regions=payload.regions,
            year_from=payload.year_from,
            seed=payload.seed,
            max_per_code=payload.max_per_code,
            include_answers=True,
            whole_groups=payload.whole_groups,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0] if exc.args else exc))
    except ValueError as exc:
        raise _bad_request(exc)


@router.post("/practice/generate", tags=["practice"])
def practice_generate(payload: PracticeRequest) -> dict:
    """即时预览，不落库；需要留存/打印/导出时用 POST /api/practices。"""
    result = _generate(payload)
    if not payload.include_answers:
        for question in result["questions"]:
            question.pop("answer", None)
            question.pop("analysis", None)
    return result


@router.post("/practices", tags=["practice"])
def save_practice(payload: PracticeSaveRequest) -> dict:
    """生成并保存练习：题库快照落库，日后改题/删题不影响历史练习。"""
    result = _generate(payload)
    if not result["questions"]:
        raise HTTPException(status_code=400, detail="没有可保存的题目：先给该节/知识点发布题目")
    return practice.save(result, payload.title)


@router.get("/practices", tags=["practice"])
def list_practices(
    limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)
) -> dict:
    return practice.list_practices(limit, offset)


@router.get("/practices/{practice_id}", tags=["practice"])
def get_practice(practice_id: str) -> dict:
    record = practice.get(practice_id)
    if record is None:
        raise HTTPException(status_code=404, detail="练习不存在")
    return record


@router.delete("/practices/{practice_id}", tags=["practice"])
def delete_practice(practice_id: str) -> dict:
    if not practice.delete(practice_id):
        raise HTTPException(status_code=404, detail="练习不存在")
    return {"deleted": True, "id": practice_id}


def _load_practice(practice_id: str) -> dict:
    record = practice.get(practice_id)
    if record is None:
        raise HTTPException(status_code=404, detail="练习不存在")
    return record


def _version(version: str) -> str:
    if version not in {"student", "teacher"}:
        raise HTTPException(status_code=400, detail="version 只支持 student / teacher")
    return version


def _render_options(
    answers: str | None,
    source: str | None,
    analysis: bool | None,
    paper: str | None,
    blank: bool | None,
) -> dict:
    return {
        "answers": answers,
        "source": source,
        "analysis": analysis,
        "paper": paper,
        "blank": blank,
    }


@router.get("/practices/{practice_id}/print", response_class=HTMLResponse, tags=["practice"])
def print_practice(
    practice_id: str,
    version: str = "student",
    answers: str | None = Query(default=None, description="答案位置：tail 卷尾 / post 题后 / none 不显示"),
    source: str | None = Query(default=None, description="试题来源：before 题文前 / answer 答案处 / none 不显示"),
    analysis: bool | None = Query(default=None, description="是否输出解析"),
    paper: str | None = Query(default=None, description="纸张大小：a4 / a3"),
    blank: bool | None = Query(default=None, description="是否在题后留作答区域"),
) -> HTMLResponse:
    """打印页：浏览器打开后直接 Ctrl+P 存 PDF，样式已按纸张适配。"""
    record = practice.with_usage(_load_practice(practice_id))
    options = _render_options(answers, source, analysis, paper, blank)
    return HTMLResponse(
        print_view.render(record, _version(version), options=options),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/practices/{practice_id}/export", tags=["practice"])
def export_practice_html(
    practice_id: str,
    version: str = "student",
    answers: str | None = Query(default=None),
    source: str | None = Query(default=None),
    analysis: bool | None = Query(default=None),
    paper: str | None = Query(default=None),
    blank: bool | None = Query(default=None),
) -> Response:
    """自包含 HTML（图片转 data URI），可离线分发或另存。"""
    record = practice.with_usage(_load_practice(practice_id))
    chosen = _version(version)
    options = _render_options(answers, source, analysis, paper, blank)
    body = print_view.render(record, chosen, embed_images=True, options=options)
    name = quote(print_view.filename(record, chosen))
    return Response(
        content=body,
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename=practice-{practice_id[:8]}.html; filename*=UTF-8''{name}"
        },
    )


@router.get("/practices/{practice_id}/pdf", tags=["practice"])
def practice_pdf(
    practice_id: str,
    version: str = "student",
    answers: str | None = Query(default=None),
    source: str | None = Query(default=None),
    analysis: bool | None = Query(default=None),
    paper: str | None = Query(default=None),
    blank: bool | None = Query(default=None),
) -> Response:
    record = practice.with_usage(_load_practice(practice_id))
    chosen = _version(version)
    options = _render_options(answers, source, analysis, paper, blank)
    try:
        payload = pdf_export.build(record, chosen, options)
    except pdf_export.PdfUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    name = quote(print_view.filename(record, chosen).replace(".html", ".pdf"))
    return Response(
        content=payload,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=practice-{practice_id[:8]}.pdf; filename*=UTF-8''{name}"
        },
    )


@router.get("/practices/{practice_id}/docx", tags=["practice"])
def practice_docx(
    practice_id: str,
    version: str = "student",
    answers: str | None = Query(default=None),
    source: str | None = Query(default=None),
    analysis: bool | None = Query(default=None),
    paper: str | None = Query(default=None),
    blank: bool | None = Query(default=None),
) -> Response:
    """Word 导出：与打印页、PDF 共用同一套版式参数。"""
    record = practice.with_usage(_load_practice(practice_id))
    chosen = _version(version)
    options = _render_options(answers, source, analysis, paper, blank)
    payload = docx_export.build(record, chosen, options)
    name = quote(print_view.filename(record, chosen).replace(".html", ".docx"))
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename=practice-{practice_id[:8]}.docx; filename*=UTF-8''{name}"
        },
    )


@router.get("/practices/{practice_id}/items/{position}/candidates", tags=["practice"])
def practice_item_candidates(
    practice_id: str, position: int, limit: int = Query(default=10, ge=1, le=15)
) -> dict:
    """换题候选：弹窗里展示，由用户手动挑一道。"""
    try:
        items = practice.candidates(practice_id, position, limit)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {
        "items": [
            {"question_id": snapshot.get("question_id"), "html": print_view.candidate_html(snapshot)}
            for snapshot in items
        ]
    }


@router.post("/practices/{practice_id}/items/{position}/replace", tags=["practice"])
def replace_practice_item(practice_id: str, position: int, payload: ReplaceRequest) -> dict:
    """按用户选中的候选题替换该位置。"""
    try:
        return practice.replace_item(practice_id, position, payload.question_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/practices/{practice_id}/items/{position}/answer", tags=["practice"])
def practice_item_answer(practice_id: str, position: int) -> dict:
    """点题查看答案：按需下发，学生版页面里不内嵌答案。"""
    record = _load_practice(practice_id)
    item = next(
        (entry for entry in record.get("items") or [] if entry["position"] == position), None
    )
    if item is None:
        raise HTTPException(status_code=404, detail="题目不存在")
    snapshot = item["snapshot"]
    return {
        "position": position,
        "answer": snapshot.get("answer") or "",
        "analysis": snapshot.get("analysis") or "",
    }


@router.get("/practice/availability", tags=["practice"])
def practice_availability(
    section_code: str | None = None,
    section_codes: str = "",
    knowledge_codes: str = "",
    regions: str = "",
    year_from: int | None = None,
) -> dict:
    codes = [item for item in knowledge_codes.split(",") if item.strip()]
    sections = [item for item in section_codes.split(",") if item.strip()]
    region_list = [item for item in regions.split(",") if item.strip()]
    try:
        return practice.availability(section_code, codes, sections, region_list, year_from)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0] if exc.args else exc))
    except ValueError as exc:
        raise _bad_request(exc)


@router.get("/questions", tags=["questions"])
def list_questions(
    status: str | None = None,
    q: str | None = None,
    knowledge_code: str | None = None,
    knowledge_codes: list[str] | None = Query(default=None, description="可重复传入，匹配含子节点"),
    knowledge_mode: str = Query(default="any", pattern="^(any|all)$"),
    difficulty_min: int | None = Query(default=None, ge=1, le=5),
    difficulty_max: int | None = Query(default=None, ge=1, le=5),
    question_type: str | None = None,
    source: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    """组合检索：关键词、知识点（含子节点，any/all）、难度区间、题型、状态、来源。"""
    return questions.list_questions(
        status=status,
        knowledge_code=knowledge_code,
        knowledge_codes=knowledge_codes,
        knowledge_mode=knowledge_mode,
        q=q,
        difficulty_min=difficulty_min,
        difficulty_max=difficulty_max,
        question_type=question_type,
        source=source,
        limit=limit,
        offset=offset,
    )


@router.get("/questions/{question_id}/review-log", tags=["questions"])
def get_review_log(question_id: str) -> dict:
    if questions.get(question_id) is None:
        raise HTTPException(status_code=404, detail="题目不存在")
    return {"items": questions.review_log(question_id)}


@router.get("/questions/{question_id}/sections", tags=["questions"])
def get_question_sections(question_id: str) -> dict:
    """题目知识点能匹配到的教材节（只读推导，不写回题目）。"""
    record = questions.get(question_id)
    if record is None:
        raise HTTPException(status_code=404, detail="题目不存在")
    return catalog.section_matches(record.get("knowledge_codes") or [])


@router.post("/questions/{question_id}/review", tags=["questions"])
def review_question(question_id: str, payload: dict) -> dict:
    """action: approve（待审核→已审核）/ publish（已审核→已发布）/ reject（退回草稿，需原因）/
    archive（归档）/ restore（恢复草稿）。"""
    action = str(payload.get("action", "")).strip()
    note = str(payload.get("note", "")).strip()
    try:
        record = questions.review(question_id, action, note)
    except questions.InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if record is None:
        raise HTTPException(status_code=404, detail="题目不存在")
    return record


@router.post("/questions/bulk-review", tags=["questions"])
def bulk_review(payload: dict) -> dict:
    """批量流转：approve=草稿批量转待发布；publish=待发布批量转已发布。"""
    action = str(payload.get("action", "approve")).strip()
    note = str(payload.get("note", "")).strip()
    if action == "approve":
        return questions.bulk_transition("draft", "reviewed", note or "批量审核通过")
    if action == "publish":
        return questions.bulk_transition("reviewed", "published", note or "批量发布")
    raise HTTPException(status_code=400, detail="action 只支持 approve / publish")


@router.get("/questions/{question_id}", tags=["questions"])
def get_question(question_id: str) -> dict:
    record = questions.get(question_id)
    if record is None:
        raise HTTPException(status_code=404, detail="题目不存在")
    return record


@router.post("/questions", tags=["questions"])
def create_question(record: dict) -> dict:
    try:
        return questions.create(record)
    except questions.DuplicateQuestion as exc:
        raise HTTPException(status_code=409, detail={"message": str(exc), "existing_id": exc.existing_id})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=exc.args[0] if exc.args else [])


@router.put("/questions/{question_id}", tags=["questions"])
def update_question(question_id: str, record: dict) -> dict:
    try:
        updated = questions.update(question_id, record)
    except questions.DuplicateQuestion as exc:
        raise HTTPException(
            status_code=409, detail={"message": str(exc), "existing_id": exc.existing_id}
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=exc.args[0] if exc.args else [])
    if updated is None:
        raise HTTPException(status_code=404, detail="题目不存在")
    return updated


@router.delete("/questions/{question_id}", tags=["questions"])
def delete_question(question_id: str, hard: bool | None = None) -> dict:
    result = questions.delete(question_id, hard)
    if result is None:
        raise HTTPException(status_code=404, detail="题目不存在")
    return result


@router.post("/questions/{question_id}/status", tags=["questions"])
def set_question_status(question_id: str, payload: dict) -> dict:
    status = str(payload.get("status", "")).strip()
    try:
        record = questions.set_status(question_id, status, str(payload.get("note", "")))
    except questions.InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if record is None:
        raise HTTPException(status_code=404, detail="题目不存在")
    return record


@router.post("/questions/publish-drafts", tags=["questions"])
def publish_drafts() -> dict:
    return questions.bulk_publish()


@router.post("/assets", tags=["assets"])
async def upload_asset(file: UploadFile = File(...)) -> dict:
    data = await file.read()
    try:
        record = assets.save(data, _safe_filename(file.filename))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return assets.public(record)


@router.get("/assets/{asset_id}", tags=["assets"])
def get_asset(asset_id: str) -> FileResponse:
    record = assets.get(asset_id)
    if record is None:
        raise HTTPException(status_code=404, detail="资产不存在")
    try:
        path = assets.path_of(record)
    except ValueError:
        raise HTTPException(status_code=400, detail="资产路径非法")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="资产文件缺失")
    return FileResponse(
        path,
        media_type=record["media_type"],
        headers={
            "ETag": f'"{record["sha256"]}"',
            "Cache-Control": "public, max-age=31536000, immutable",
        },
    )


@router.post("/import", tags=["questions"])
async def import_questions(request: Request) -> dict:
    """接收 skill 输出的 JSONL（一行一题）或 {"records": [...]} 包装。"""
    raw = (await request.body()).decode("utf-8-sig", errors="replace").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="请求体为空")
    records = _read_import_payload(raw)
    if not records:
        raise HTTPException(status_code=400, detail="没有解析到任何题目记录")
    for record in records:
        if not record.get("source"):
            record["source"] = "skill导入"
    result = questions.import_records(records)
    result["contract"] = {"schema_sha256": contract_hash()}
    counts = {
        "total": result["received"],
        "imported": len(result["imported"]),
        "duplicates": len(result["duplicates"]),
        "invalid": len(result["invalid"]),
    }
    result["batch"] = imports.record_batch(
        kind="skill",
        filename="",
        provider="agent",
        media_type="application/jsonl",
        asset_id=None,
        counts=counts,
    )
    return result


def _read_import_payload(raw: str) -> list[dict]:
    """JSONL / JSON 数组 / {"records": [...]} 三种输入统一成记录列表。"""
    if raw.startswith("{") and '"records"' in raw[:200]:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"JSON 解析失败：{exc.msg}")
        items = payload.get("records") or []
    elif raw.startswith("["):
        try:
            items = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"JSON 解析失败：{exc.msg}")
    else:
        records: list[dict] = []
        for index, line in enumerate(raw.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise HTTPException(status_code=400, detail=f"第 {index} 行不是合法 JSON：{exc.msg}")
            if not isinstance(item, dict):
                raise HTTPException(status_code=400, detail=f"第 {index} 行不是 JSON 对象")
            records.append(item)
        return records
    if not isinstance(items, list):
        raise HTTPException(status_code=400, detail="records 必须是数组")
    if any(not isinstance(item, dict) for item in items):
        raise HTTPException(status_code=400, detail="每条记录必须是 JSON 对象")
    return items


@router.get("/skill", tags=["import"])
def skill_info() -> dict:
    """技能包清单与可粘贴指令（内容随 skill/ 目录实时更新）。"""
    try:
        return skillpack.describe()
    except skillpack.SkillPackError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get("/skill/download", tags=["import"])
def skill_download() -> Response:
    """下载技能包 zip：SKILL.md + schema + 知识点词表 + 样例 + 校验脚本。"""
    try:
        payload = skillpack.build_zip()
    except skillpack.SkillPackError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return Response(
        content=payload,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{skillpack.PACK_NAME}-skill.zip"',
            "Cache-Control": "no-cache",
        },
    )


def contract_hash() -> str:
    module = contract.contract_module()
    return module.load_schema(module.DEFAULT_SCHEMA_PATH)[1]


# --------------------------------------------------------------------------- #
# 课件 / 导学案
# --------------------------------------------------------------------------- #
@router.post("/coursewares", tags=["courseware"])
async def create_courseware(
    title: str = Form(...),
    kind: str = Form(...),
    section_code: str = Form(""),
    tags: str = Form(""),
    note: str = Form(""),
    files: list[UploadFile] = File(default=[]),
) -> dict:
    """上传课件/导学案；文件与元信息一起提交，章节按 section_code 挂载。"""
    stored = []
    for upload in files:
        data = await upload.read()
        display_name = _safe_filename(upload.filename)
        try:
            stored.append(assets.save_document(data, display_name))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"{display_name}: {exc}")
    try:
        return coursewares.create(title, kind, stored, section_code, tags, note)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0] if exc.args else exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/coursewares", tags=["courseware"])
def list_coursewares(
    section_code: str | None = None,
    kind: str | None = None,
    q: str | None = None,
    status: str | None = "active",
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return coursewares.list_coursewares(section_code, kind, q, status, limit, offset)


@router.get("/coursewares/{courseware_id}", tags=["courseware"])
def get_courseware(courseware_id: str) -> dict:
    record = coursewares.get(courseware_id)
    if record is None:
        raise HTTPException(status_code=404, detail="课件不存在")
    return record


@router.patch("/coursewares/{courseware_id}", tags=["courseware"])
def update_courseware(courseware_id: str, payload: dict) -> dict:
    try:
        record = coursewares.update(courseware_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0] if exc.args else exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if record is None:
        raise HTTPException(status_code=404, detail="课件不存在")
    return record


@router.post("/coursewares/{courseware_id}/files", tags=["courseware"])
async def append_courseware_files(
    courseware_id: str, files: list[UploadFile] = File(default=[])
) -> dict:
    stored = []
    for upload in files:
        data = await upload.read()
        display_name = _safe_filename(upload.filename)
        try:
            stored.append(assets.save_document(data, display_name))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"{display_name}: {exc}")
    record = coursewares.attach_files(courseware_id, stored)
    if record is None:
        raise HTTPException(status_code=404, detail="课件不存在")
    return record


@router.delete("/coursewares/{courseware_id}", tags=["courseware"])
def delete_courseware(courseware_id: str) -> dict:
    if not coursewares.delete(courseware_id):
        raise HTTPException(status_code=404, detail="课件不存在")
    return {"deleted": True, "id": courseware_id}


@router.get("/coursewares/{courseware_id}/files/{index}", tags=["courseware"])
def download_courseware_file(
    courseware_id: str, index: int, download: bool = False
) -> FileResponse:
    record = coursewares.get(courseware_id)
    if record is None:
        raise HTTPException(status_code=404, detail="课件不存在")
    try:
        entry = coursewares.file_at(record, index)
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0] if exc.args else exc))
    asset = entry["record"]
    try:
        path = assets.path_of(asset)
    except ValueError:
        raise HTTPException(status_code=400, detail="文件路径非法")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="文件缺失")
    disposition = "attachment" if download else "inline"
    name = quote(entry.get("name") or f"file{index}")
    return FileResponse(
        path,
        media_type=asset["media_type"],
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{name}",
            "ETag": f'"{asset["sha256"]}"',
            "Cache-Control": "private, max-age=600",
        },
    )


# --------------------------------------------------------------------------- #
# 自动导入（方式 A：图片 / PDF / Word）与 zip 打包导入
# --------------------------------------------------------------------------- #
_MEDIA_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
}


def _guess_media(filename: str, data: bytes, declared: str) -> str:
    if declared and declared != "application/octet-stream":
        return declared
    suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    if suffix in _MEDIA_BY_SUFFIX:
        return _MEDIA_BY_SUFFIX[suffix]
    detected = assets._detect_image(data)  # noqa: SLF001 - 同包内复用魔数判断
    return detected[0] if detected else ""


@router.get("/multimodal/status", tags=["import"])
def multimodal_status() -> dict:
    """查看多模态接口是否已配置（不回显密钥）。"""
    return multimodal.status()


@router.post("/multimodal/extract", tags=["import"])
async def multimodal_extract(
    file: UploadFile = File(...),
    auto_import: bool = Form(True),
) -> dict:
    """材料直传多模态模型拆题并按契约入库（默认落 draft）。"""
    data = await file.read()
    name = _safe_filename(file.filename)
    media_type = _guess_media(name, data, file.content_type or "")
    try:
        result = multimodal.extract(data, name, media_type)
    except multimodal.AiUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except multimodal.AiRequestFailed as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    material_id = None
    try:
        material = assets.save(data, name) if media_type.startswith("image/") else assets.save_document(data, name)
        material_id = material["id"]
    except ValueError:
        material_id = None

    imported = {"received": 0, "imported": [], "duplicates": [], "invalid": []}
    if auto_import and result["records"]:
        imported = questions.import_records(result["records"])
    counts = {
        "extracted": len(result["records"]),
        "imported": len(imported["imported"]),
        "duplicates": len(imported["duplicates"]),
        "invalid": len(imported["invalid"]),
    }
    batch = imports.record_batch(
        kind="multimodal",
        filename=name,
        provider=result["provider"],
        media_type=media_type,
        asset_id=material_id,
        counts=counts,
        note="；".join(result["warnings"][:3]),
    )
    return {
        "batch": batch,
        "provider": result["provider"],
        "counts": counts,
        "records": result["records"],
        "imported": imported["imported"],
        "duplicates": imported["duplicates"],
        "invalid": imported["invalid"],
        "warnings": result["warnings"],
    }


@router.post("/import/zip", tags=["import"])
async def import_zip_package(file: UploadFile = File(...)) -> dict:
    """上传 zip（questions.jsonl + images/），图片按相对路径落盘并回填 asset_id。"""
    data = await file.read()
    try:
        return imports.import_zip(data)
    except imports.ZipImportError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/imports", tags=["import"])
def list_imports(
    limit: int = Query(default=30, ge=1, le=200), offset: int = Query(default=0, ge=0)
) -> dict:
    return imports.list_batches(limit, offset)


# --------------------------------------------------------------------------- #
# 学情分析（导入批阅结果 → 诊断 → 针对性出题）
# --------------------------------------------------------------------------- #
@router.post("/assessments", tags=["assessment"])
async def create_assessment(
    practice_id: str = Form(...),
    title: str = Form(""),
    class_name: str = Form(""),
    file: UploadFile = File(...),
) -> dict:
    data = await file.read()
    name = _safe_filename(file.filename)
    try:
        rows = assessments.parse_rows(data, name)
        record = assessments.create(practice_id, rows, title, class_name, name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0] if exc.args else exc))
    except assessments.AssessmentError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return record


@router.get("/assessments", tags=["assessment"])
def list_assessments(
    limit: int = Query(default=30, ge=1, le=200), offset: int = Query(default=0, ge=0)
) -> dict:
    return assessments.list_assessments(limit, offset)


@router.get("/assessments/{assessment_id}", tags=["assessment"])
def get_assessment(assessment_id: str) -> dict:
    record = assessments.get(assessment_id)
    if record is None:
        raise HTTPException(status_code=404, detail="学情记录不存在")
    return record


@router.delete("/assessments/{assessment_id}", tags=["assessment"])
def delete_assessment(assessment_id: str) -> dict:
    if not assessments.delete(assessment_id):
        raise HTTPException(status_code=404, detail="学情记录不存在")
    return {"deleted": True, "id": assessment_id}


@router.get("/assessments/{assessment_id}/analysis", tags=["assessment"])
def assessment_analysis(assessment_id: str) -> dict:
    try:
        return assessments.analysis(assessment_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0] if exc.args else exc))


@router.post("/assessments/{assessment_id}/analysis/ai", tags=["assessment"])
def assessment_ai(assessment_id: str, payload: dict | None = None) -> dict:
    """可选：把统计结果交给多模态/文本模型写一段讲评建议；未配置时返回 409。"""
    try:
        data = assessments.analysis(assessment_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0] if exc.args else exc))

    if not multimodal.is_configured():
        raise HTTPException(status_code=409, detail="未配置 GEOBANK_AI_* 环境变量，无法生成 AI 诊断")

    weak = [item for item in data["knowledge"] if item["weak"]][:8]
    lines = [
        f"练习：{data['practice'].get('title')}",
        f"学生 {data['summary']['students']} 人，记录 {data['summary']['records']} 条，整体正确率 {data['summary']['overall_rate']:.0%}",
        "薄弱知识点（正确率从低到高）："
        + ("；".join(f"{item['path']} {item['correct_rate']:.0%}（{item['attempts']} 次）" for item in weak) or "无"),
        "难度分层："
        + "；".join(f"{item['level']} 级 {item['correct_rate']:.0%}" for item in data["difficulty"]),
        "请用 150 字以内给出：本班主要问题、下节课需要补讲的两个点、给学生的三条练习建议。"
        "只输出正文，不要标题、不要 Markdown。",
    ]
    messages = [
        {"role": "system", "content": "你是中学地理教研员，基于统计结果给任课教师写简短诊断。"},
        {"role": "user", "content": "\n".join(lines)},
    ]
    try:
        text = multimodal.chat(messages)
    except (multimodal.AiUnavailable, multimodal.AiRequestFailed) as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return {"provider": multimodal.PROVIDER_NAME, "text": text.strip()}


@router.post("/assessments/{assessment_id}/practice", tags=["assessment"])
def assessment_practice(assessment_id: str, payload: dict | None = None) -> dict:
    """按薄弱知识点 + 错题重做生成一份新练习，并自动保存。"""
    payload = payload or {}
    count = int(payload.get("count") or 6)
    only_weak = bool(payload.get("only_weak", True))
    exclude_mastered = bool(payload.get("exclude_mastered", True))
    seed = str(payload.get("seed") or "")
    try:
        data = assessments.analysis(assessment_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0] if exc.args else exc))

    codes = data["weak_codes"] if only_weak else [item["code"] for item in data["knowledge"]]
    if not codes:
        raise HTTPException(status_code=400, detail="没有可用的知识点（该练习可能没有标注知识点）")
    exclude = assessments.mastered_question_ids(assessment_id) if exclude_mastered else []
    try:
        result = practice.generate(
            knowledge_codes=codes,
            count=count,
            seed=seed,
            include_answers=True,
            exclude_ids=exclude,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0] if exc.args else exc))
    except ValueError as exc:
        raise _bad_request(exc)
    if not result["questions"]:
        raise HTTPException(status_code=400, detail="题库中没有可用于强化该薄弱点的题目")

    record = practice.save(result, f"{data['assessment']['title']} · 薄弱点强化")
    record["generation"] = {
        "knowledge_codes": codes,
        "excluded_question_ids": exclude,
        "warnings": result.get("warnings", []),
    }
    return record
