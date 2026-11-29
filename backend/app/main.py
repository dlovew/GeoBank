"""GeoBank API：契约下发 + 题库 + 同步练习生成。

启动时初始化 SQLite、加载教材目录与知识点词表，并把无构建前端挂到 `/`。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db, security
from .api import router
from .catalog import catalog
from .config import APP_VERSION, CONTRACT_VERSION, settings

log = logging.getLogger("geobank")
logging.basicConfig(
    level=os.environ.get("GEOBANK_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


class ContractState:
    """进程内缓存的契约快照，健康检查与 /api/schema 共用。"""

    document: dict[str, Any] | None = None
    error: str | None = None
    sha256: str = ""

    @classmethod
    def load(cls) -> None:
        try:
            raw = settings.schema_path.read_text(encoding="utf-8")
            cls.document = json.loads(raw)
            cls.sha256 = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            cls.error = None
            log.info("契约已加载：%s (sha256=%s)", settings.schema_path, cls.sha256[:12])
        except Exception as exc:  # noqa: BLE001 - 启动期任何异常都要变成健康状态
            cls.document = None
            cls.sha256 = ""
            cls.error = f"{type(exc).__name__}: {exc}"
            log.error("契约加载失败：%s", cls.error)


@asynccontextmanager
async def lifespan(app: FastAPI):
    security.check_startup_storage(settings.data_dir)
    settings.asset_dir.mkdir(parents=True, exist_ok=True)
    security.log_access_mode()
    ContractState.load()
    catalog.load()
    version = db.init_db()
    log.info(
        "GeoBank %s 启动：db=%s schema_v%s catalog=%s",
        APP_VERSION,
        settings.data_dir / "geobank.db",
        version,
        settings.catalog_dir,
    )
    yield
    log.info("GeoBank 已停止")


app = FastAPI(
    title="GeoBank API",
    version=APP_VERSION,
    summary="本地部署的地理图库与题库系统",
    description=f"题目契约 v{CONTRACT_VERSION}；支持教材目录、知识点词表与同步练习生成。",
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

app.include_router(router)
app.middleware("http")(security.access_middleware)

if settings.static_dir.is_dir():
    app.mount("/static", StaticFiles(directory=settings.static_dir), name="static")


def _asset_version(name: str) -> str:
    """按文件 mtime 注入版本参数，避免 NAS 上升级后浏览器继续使用旧前端。"""
    path = settings.static_dir / name
    try:
        return str(int(path.stat().st_mtime))
    except OSError:
        return "0"


@app.get("/", include_in_schema=False)
def index():
    page = settings.static_dir / "index.html"
    if page.is_file():
        html = page.read_text(encoding="utf-8")
        runtime = (
            "<script>window.GEOBANK_AUTH_REQUIRED="
            + ("true" if security.auth_enabled() else "false")
            + ";</script>"
        )
        html = html.replace("<!--GEOBANK_RUNTIME-->", runtime)
        html = html.replace("/static/app.css", f"/static/app.css?v={_asset_version('app.css')}")
        html = html.replace("/static/app.js", f"/static/app.js?v={_asset_version('app.js')}")
        return HTMLResponse(
            html,
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )
    return JSONResponse(
        {
            "name": "GeoBank",
            "version": APP_VERSION,
            "hint": f"前端静态目录不存在：{settings.static_dir}",
            "docs": "/api/docs",
        }
    )


@app.get("/api/health", tags=["system"])
def health(request: Request) -> JSONResponse:
    """容器健康检查入口。契约或数据目录不可用时返回 503，便于 compose 自动重启。"""
    data_dir_writable = settings.data_dir.is_dir() and os.access(settings.data_dir, os.W_OK)
    checks = {
        "contract_loaded": ContractState.error is None and ContractState.document is not None,
        "schema_file_exists": settings.schema_path.is_file(),
        "data_dir_writable": data_dir_writable,
        "asset_dir_exists": settings.asset_dir.is_dir(),
        "catalog_loaded": not catalog.errors and bool(catalog.sections),
        "database_ready": db.db_path().is_file(),
    }
    payload: dict[str, Any] = {
        "status": "ok" if all(checks.values()) else "degraded",
        "app": "geobank",
        "version": APP_VERSION,
        "contract_version": CONTRACT_VERSION,
        # 健康检查无需认证，不能泄露容器内绝对路径、契约错误串等内部信息
        "schema": {"sha256": ContractState.sha256},
        "auth_required": security.auth_enabled(),
        "checks": checks,
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "request_id": request.headers.get("x-request-id", ""),
    }
    return JSONResponse(payload, status_code=200 if payload["status"] == "ok" else 503)


@app.get("/api/schema", tags=["system"])
def schema() -> JSONResponse:
    """下发题目契约。前端枚举、skill 校验与后端校验都以这一份为准。"""
    if ContractState.document is None:
        return JSONResponse(
            {
                "status": "error",
                "error": {
                    "type": "contract_unavailable",
                    "message": ContractState.error or "contract not loaded",
                },
            },
            status_code=503,
        )
    return JSONResponse(
        ContractState.document,
        headers={
            "ETag": f'"{ContractState.sha256}"',
            "X-GeoBank-Contract": CONTRACT_VERSION,
        },
    )
