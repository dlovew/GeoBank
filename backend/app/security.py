"""可选共享口令保护。

未设置 GEOBANK_ACCESS_TOKEN 时保持原有内网行为（不拦截）；设置后所有 /api/* 都必须带
X-GeoBank-Token 头，只有 /api/health 例外，供 Docker 健康检查使用。这里不是多用户账号体系，
只是一个"持有口令即可访问"的门禁，配合 Tailscale 或带认证的反向代理使用。
"""

from __future__ import annotations

import logging
import os
import secrets
import tempfile
from pathlib import Path

from fastapi import Request
from fastapi.responses import JSONResponse

log = logging.getLogger("geobank.security")

TOKEN_ENV = "GEOBANK_ACCESS_TOKEN"
TOKEN_HEADER = "X-GeoBank-Token"
HEALTH_PATH = "/api/health"


def configured_token() -> str:
    return os.environ.get(TOKEN_ENV, "").strip()


def auth_enabled() -> bool:
    return bool(configured_token())


def is_authorized(request: Request) -> bool:
    expected = configured_token()
    if not expected:
        return True
    supplied = request.headers.get(TOKEN_HEADER, "")
    return bool(supplied) and secrets.compare_digest(supplied, expected)


async def access_middleware(request: Request, call_next):
    if request.url.path == HEALTH_PATH or not request.url.path.startswith("/api/"):
        return await call_next(request)
    if not is_authorized(request):
        return JSONResponse(
            status_code=401,
            content={"detail": "需要访问口令"},
            headers={"WWW-Authenticate": "GeoBankToken"},
        )
    return await call_next(request)


def check_startup_storage(data_dir: Path) -> None:
    """启动前实测数据目录可写；NAS 权限问题在这里给出明确失败原因。"""
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "assets").mkdir(parents=True, exist_ok=True)
    (data_dir / "backups").mkdir(parents=True, exist_ok=True)
    (data_dir / "fonts").mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.NamedTemporaryFile(dir=data_dir, prefix=".write-test-", delete=True) as probe:
            probe.write(b"geobank")
            probe.flush()
            os.fsync(probe.fileno())
    except OSError as exc:
        raise RuntimeError(f"数据目录不可写：{data_dir}（{exc}）。请检查 NAS 共享目录权限/PUID/PGID") from exc


def log_access_mode() -> None:
    if auth_enabled():
        log.info("访问口令已启用：/api/* 需要 %s 头", TOKEN_HEADER)
    else:
        log.warning("未设置 %s：仅应在 Trusted 内网使用，远程访问请先设置口令", TOKEN_ENV)
