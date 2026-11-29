FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    GEOBANK_DATA_DIR=/data \
    GEOBANK_HOST=0.0.0.0 \
    GEOBANK_PORT=8000 \
    TZ=Asia/Shanghai

WORKDIR /app

# 构建参数（国内网络建议用镜像源；实在装不上字体可以 INSTALL_FONTS=0 跳过）
#   APT_MIRROR     例：mirrors.aliyun.com 或 mirrors.tuna.tsinghua.edu.cn
#   PIP_INDEX_URL  例：https://mirrors.aliyun.com/pypi/simple
#   INSTALL_FONTS  1=装文泉驿字体（PDF 用）；0=跳过，改挂载 data/fonts 提供字体
ARG APT_MIRROR=""
ARG INSTALL_FONTS="1"

# apt 列表与包缓存用 BuildKit 缓存，重试时不必重新下载索引
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    if [ "$INSTALL_FONTS" = "1" ]; then \
        if [ -n "$APT_MIRROR" ]; then \
            sed -i "s|deb.debian.org|$APT_MIRROR|g; s|security.debian.org|$APT_MIRROR|g" \
                /etc/apt/sources.list /etc/apt/sources.list.d/*.sources 2>/dev/null || true; \
        fi; \
        apt-get update \
        && apt-get install -y --no-install-recommends fonts-wqy-zenhei tzdata; \
    else \
        echo "skip system fonts: mount a .ttf/.ttc into /data/fonts and set GEOBANK_PDF_FONT if needed"; \
    fi

ARG PIP_INDEX_URL=""
COPY backend/requirements.txt ./requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip \
    if [ -n "$PIP_INDEX_URL" ]; then \
        pip install --index-url "$PIP_INDEX_URL" -r requirements.txt; \
    else \
        pip install -r requirements.txt; \
    fi

# 目录布局必须与 backend/app/config.py 的 resolve_* 一致：
#   /app/app            -> 应用代码
#   /app/schemas        -> 题目契约
#   /app/skill          -> skill + 校验器（后端复用同一份校验逻辑）
#   /app/data           -> 教材目录与知识点词表（只读契约数据）
#   /app/backend/static -> 无构建前端
#   /app/tools          -> 备份/恢复脚本（容器内可直接执行）
COPY backend/app ./app
COPY schemas ./schemas
COPY skill ./skill
COPY data ./data
COPY backend/static ./backend/static
COPY tools ./tools

RUN mkdir -p /data/assets /data/backups

EXPOSE 8000

# 健康检查与 compose 的一致；镜像单独 run 时也能自检
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).status == 200 else 1)"

# 以 root 运行：NAS 上 /data 绑定挂载常见为 root 所有，降权需要用户自行配置 PUID/PGID。
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
