# ---- Stage 1: 编译 Python 依赖（含 Pillow 原生扩展）----
FROM python:3.12-alpine AS builder

ARG PIP_INDEX_URL=""

RUN apk add --no-cache build-base jpeg-dev zlib-dev

WORKDIR /build
COPY backend/requirements.txt ./requirements.txt
RUN if [ -n "$PIP_INDEX_URL" ]; then \
        pip install --no-cache-dir --no-compile --prefix=/install --index-url "$PIP_INDEX_URL" -r requirements.txt; \
    else \
        pip install --no-cache-dir --no-compile --prefix=/install -r requirements.txt; \
    fi

# ---- Stage 2: 最小运行时镜像 ----
FROM python:3.12-alpine

ARG INSTALL_FONTS="1"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    GEOBANK_DATA_DIR=/data \
    GEOBANK_HOST=0.0.0.0 \
    GEOBANK_PORT=8000 \
    TZ=Asia/Shanghai

# 运行时系统依赖：
#   tzdata   — 时区
#   gosu     — PUID/PGID 降权启动
#   fontconfig — 字体发现（PDF 渲染用）
#   font-noto-cjk — 中文字体（INSTALL_FONTS=0 时跳过，改挂载 /data/fonts）
RUN apk add --no-cache tzdata gosu fontconfig \
    && if [ "$INSTALL_FONTS" = "1" ]; then apk add --no-cache font-noto-cjk; fi \
    && fc-cache -f 2>/dev/null || true

# 从 builder 阶段复制编译好的 Python 包（不含 gcc / build-base）
COPY --from=builder /install /usr/local

WORKDIR /app

# 目录布局必须与 backend/app/config.py 的 resolve_* 一致：
#   /app/app            -> 应用代码
#   /app/schemas        -> 题目契约
#   /app/skill          -> skill + 校验器（含便携 schema.json）
#   /app/data           -> 教材目录与知识点词表
#   /app/backend/static -> 无构建前端
#   /app/tools          -> 备份/恢复脚本
COPY backend/app ./app
COPY schemas ./schemas
COPY skill ./skill
COPY data ./data
COPY backend/static ./backend/static
COPY tools ./tools
COPY entrypoint.sh /usr/local/bin/entrypoint.sh

# Alpine 无 useradd/groupadd，用 addgroup/adduser 创建固定 UID=1000 的用户；
# entrypoint.sh 在运行时用 sed 修正 UID/GID 以适配 NAS。
RUN chmod +x /usr/local/bin/entrypoint.sh \
    && addgroup -g 1000 geobank 2>/dev/null || true \
    && adduser -u 1000 -G geobank -D -s /bin/sh geobank 2>/dev/null || true \
    && mkdir -p /data/assets /data/backups /data/fonts

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).status == 200 else 1)"

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
