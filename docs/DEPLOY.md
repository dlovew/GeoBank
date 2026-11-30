# GeoBank 部署指南（Docker / NAS / 远程访问）

> 适用版本：0.9.0（数据库 schema v6）。
> 安全基线：默认只监听宿主机回环地址；**远程访问必须同时设置访问口令，并经 Tailscale 或带认证的 HTTPS 反向代理进入**。不要让 38888 端口裸奔到公网。

## 一、要求

| 项 | 要求 |
| --- | --- |
| 硬件 | x86_64 / arm64，内存 512 MB 起（识别走外部多模态 API，不在本地跑模型） |
| 系统 | 任何能跑 Docker 的 Linux/macOS/Windows；NAS 需支持 Docker Compose v2 |
| Docker | 20.10+，Compose v2（`docker compose` 而非 `docker-compose`）；Dockerfile 不依赖 BuildKit 专有语法 |
| 磁盘 | 镜像约 300–350 MB（不再打包本地 PDF/Word 解析库）；数据按题目图片与课件实际占用增长 |
| 数据卷 | SQLite 使用 WAL，务必放在 NAS **本地卷**，不要放 SMB/NFS 网络共享 |

## 二、快速开始（NAS 本地）

```sh
# 1. 准备配置
cp .env.example .env

# 2. 构建并启动（默认 127.0.0.1:38888，容器内为 8000）
docker compose up -d --build

# 3. 看状态与日志
docker compose ps
docker compose logs -f geobank

# 4. 本机浏览器打开
#    http://127.0.0.1:38888/
```

首次启动会建库、加载教材目录与知识点词表，并创建 `/data/{assets,backups,fonts}`。健康检查通过后 `docker compose ps` 显示 `healthy`。

容器以非 root 运行，默认 UID/GID 1000。若 NAS 上 `./data` 属主不同，在 `.env` 改 `PUID`/`PGID` 后重建容器；入口脚本会在启动前自动修正 `/data` 属主。

## 三、打包镜像

### 3.1 本机构建

```sh
docker build -t geobank:0.9.0 .
docker tag geobank:0.9.0 geobank:latest

# 国内网络加速
docker build -t geobank:0.9.0 \
  --build-arg APT_MIRROR=mirrors.aliyun.com \
  --build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple .
```

`.dockerignore` 已排除 `reference/`、`.tools/`、本地数据库与备份，构建上下文只有源码与契约数据。

跳过系统字体（PDF 改用挂载的字体）：

```sh
docker build -t geobank:0.9.0 --build-arg INSTALL_FONTS=0 .
# 把任意 .ttf/.ttc 放进 ./data/fonts/，PDF 会自动发现
# 注意：tzdata 与非 root 运行不受 INSTALL_FONTS 影响
```

### 3.2 导出到没有外网的 NAS

`docker save` 得到的是**单架构**镜像，架构必须与目标 NAS 一致：

```sh
# 有网机器上（arm64 NAS 用 --platform linux/arm64 构建）
docker buildx build --platform linux/arm64 -t geobank:0.9.0 --load .
docker save geobank:0.9.0 -o geobank-0.9.0.tar

# NAS 上
docker load -i geobank-0.9.0.tar
GEOBANK_IMAGE=geobank:0.9.0 docker compose up -d
```

### 3.3 GitHub Actions 多架构镜像

推送到 `main` 或推送 `v*` 标签会自动构建 `linux/amd64` + `linux/arm64`，同时推送到 Docker Hub 与 GHCR（含 QEMU 跨架构步骤）：

```text
dlovew/geobank:latest                    # Docker Hub，公开可匿名拉取
dlovew/geobank:0.10.0
ghcr.io/dlovew/geobank:latest            # GHCR（包可见性需单独设为 Public）
ghcr.io/dlovew/geobank:sha-<短哈希>
```

Docker Hub 公开镜像直接拉取，无需登录：

```sh
docker pull dlovew/geobank:latest
```

在 `.env` 里设置 `GEOBANK_IMAGE=dlovew/geobank:latest` 后 `docker compose pull && docker compose up -d`。

若 GHCR 包仍是私有，需先登录（PAT 勾 `read:packages`）：

```sh
echo "<你的PAT>" | docker login ghcr.io -u dlovew --password-stdin
docker pull ghcr.io/dlovew/geobank:latest
```

**配置 Docker Hub 推送**：在仓库 Settings → Secrets and variables → Actions 添加两个 secret：

| Secret | 值 |
| --- | --- |
| `DOCKERHUB_USERNAME` | Docker Hub 用户名（如 `dlovew`） |
| `DOCKERHUB_TOKEN` | Docker Hub Access Token（权限 Read & Write，在 Account Settings → Security 生成） |

未配置这两个 secret 时 workflow 只推 GHCR，不会失败。

## 四、目录与数据卷

```
./data/                    →  容器 /data（唯一需要备份的目录）
├─ geobank.db              SQLite 主库（WAL 模式，配 -wal/-shm）
├─ assets/questions/       题目配图
├─ assets/courseware/      课件 / 导学案文件
├─ backups/                 backup.py 默认输出目录
└─ fonts/                   （可选）放 .ttf/.ttc 覆盖 PDF 字体
```

容器内 `/app/data` 是**只读的契约数据**（教材目录、知识点词表），随镜像分发。新增教材请改仓库 `data/curriculum/` 后重建镜像。

## 五、环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `GEOBANK_BIND_IP` | 127.0.0.1 | 宿主机监听地址；远程访问改 `0.0.0.0` 并务必设置口令 |
| `GEOBANK_PORT` | 38888 | 宿主机映射端口（容器内固定 8000） |
| `GEOBANK_DATA_DIR` | ./data | 数据目录，建议写 NAS 本地绝对路径 |
| `GEOBANK_ACCESS_TOKEN` | 空 | 访问口令；非空时所有 `/api/*` 都要求 `X-GeoBank-Token`，`/api/health` 例外 |
| `PUID` / `PGID` | 1000 / 1000 | 容器内运行用户，与宿主机 data 目录属主一致 |
| `TZ` | Asia/Shanghai | 时区（镜像已装 tzdata，与字体开关无关） |
| `GEOBANK_LOG_LEVEL` | INFO | 日志级别 |
| `GEOBANK_AI_BASE_URL` | 空 | OpenAI 兼容多模态接口地址 |
| `GEOBANK_AI_API_KEY` | 空 | 接口 Key（注意 `.env` 权限设为 600） |
| `GEOBANK_AI_MODEL` | 空 | 模型名，如 `qwen-vl-max` |
| `GEOBANK_AI_TIMEOUT` | 120 | 单次请求超时（秒），允许 10–900，非法值回退默认 |
| `GEOBANK_PDF_FONT` | 空 | PDF 字体覆盖路径；路径无效会自动回退内置字体 |
| `GEOBANK_IMAGE` | geobank:latest | compose 使用的镜像 tag |

多模态 AI 示例（`.env`）：

```dotenv
GEOBANK_AI_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
GEOBANK_AI_API_KEY=sk-xxxx
GEOBANK_AI_MODEL=qwen-vl-max
```

三项都填好即启用“自动导入”与“学情 AI 诊断”。材料原样发给模型，服务端不做本地解析；PDF / Word 识别能力取决于所配模型。

## 六、远程访问：从任何地方使用

GeoBank 是单用户工具，没有账号体系和权限分级。远程访问请按下面顺序做：

### 6.1 设置访问口令（必做）

```sh
# 生成随机口令
openssl rand -hex 24
```

写入 `.env`：

```dotenv
GEOBANK_BIND_IP=0.0.0.0
GEOBANK_ACCESS_TOKEN=<上一步生成的口令>
```

重建容器：`docker compose up -d`。浏览器首次打开会显示口令门，输入后口令只保存在当前浏览器会话（`sessionStorage`），前端所有请求自动带 `X-GeoBank-Token`。

口令保护的是**全部** `/api/*`（包括读取题目和答案），不是只保护写操作。`/api/health` 例外，供容器健康检查使用。口令不是多用户账号，别把它发给别人当共享账号用。

### 6.2 推荐路径 A：Tailscale（最简单）

NAS 装 Tailscale，手机/电脑也装并登录同一账号。设置 `GEOBANK_BIND_IP=0.0.0.0` + 口令后，直接用 Tailscale 分配的 IP 访问：

```text
http://<NAS 的 Tailscale IP>:38888/
```

流量走加密隧道，不需要公网端口、域名或证书。**不要**用 Tailscale Funnel 把这个端口公开到公网。

### 6.3 推荐路径 B：反向代理 + HTTPS + 认证

适用于想要正常域名访问的场景（Nginx Proxy Manager / Caddy / 群晖反代）：

1. compose 保持 `GEOBANK_BIND_IP=127.0.0.1`，只让反代访问。
2. 反代配置 HTTPS + 基础认证（或 Authelia/Authentik 等 forward_auth）。
3. 设置 `client_max_body_size 200m`（课件/zip 上传上限）。
4. 传递 `X-Forwarded-*` 头；镜像已用 `--forwarded-allow-ips "*"` 接受反代头。

```nginx
location / {
    auth_basic "GeoBank";
    auth_basic_user_file /etc/nginx/.htpasswd;
    proxy_pass http://127.0.0.1:38888;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 200m;
}
```

仍建议同时设置 `GEOBANK_ACCESS_TOKEN`，形成双层防护。

### 6.4 验收

```sh
curl -s http://127.0.0.1:38888/api/health        # 无需口令，status=ok
curl -s -o /dev/null -w '%{http_code}' http://<地址>/api/info   # 未带口令应为 401
curl -s -H 'X-GeoBank-Token: <口令>' http://<地址>/api/info      # 200
```

## 七、备份与恢复

```sh
# 容器内（推荐，路径一致）
docker compose exec -T geobank python tools/backup.py

# 宿主机
python tools/backup.py --data-dir ./data
```

产物：`data/backups/geobank-<时间>.zip`，内含 `manifest.json`（schema 版本、12 张表行数、文件数）+ 一致性快照的 `geobank.db` + `assets/`。SQLite 用官方 backup API 取快照，服务运行中备份也安全。建议 NAS 计划任务每天执行，并把备份同步到另一块盘。

恢复必须停服务：

```sh
docker compose down
docker compose run --rm -T geobank python tools/restore.py --archive /data/backups/geobank-20261129-1530.zip --force
docker compose up -d
```

恢复脚本会校验包内路径、保留旧库、清理旧 `-wal/-shm`、解包 `assets/`，并逐表比对行数。备份与恢复统一在容器内执行，不提供 Windows 专用脚本。

## 八、升级

```sh
git pull                     # 或替换源码包，保留 .env 与 ./data
docker compose build --no-cache
docker compose up -d
```

启动时会自检数据目录可写性并初始化 SQLite；升级前先备份。前端 CSS/JS 按文件修改时间注入版本参数，升级后浏览器不会继续使用旧缓存。

## 九、常见问题

| 现象 | 处理 |
| --- | --- |
| `docker compose ps` 一直 `starting` | 看 `docker compose logs geobank`；多为 `/data` 权限或目录不可写（启动日志会明确提示） |
| 构建卡在 `apt-get update` | 国内网络加 `--build-arg APT_MIRROR=mirrors.aliyun.com` |
| 构建卡在 pip 下载 | 加 `--build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple` |
| 不想装系统字体 | `--build-arg INSTALL_FONTS=0`，再把字体放进 `./data/fonts/` |
| 打不开页面 | 确认监听地址与端口；远程访问必须设 `GEOBANK_BIND_IP=0.0.0.0` + `GEOBANK_ACCESS_TOKEN` |
| 页面提示"需要访问口令" | 输入 `.env` 里 `GEOBANK_ACCESS_TOKEN` 的值；口令错会明确提示 |
| PDF 中文变方块 | 镜像内置文泉驿；若 `GEOBANK_PDF_FONT` 填错会自动回退，检查 `data/fonts` 字体是否完整 |
| 课件上传 413 | 反代 `client_max_body_size` 调到 200 MB |
| 多模态解析返回 409 | 没配齐 `GEOBANK_AI_*`；`GET /api/multimodal/status` 可查看配置状态 |
| 时间不对 | 确认 `TZ` 与宿主机时区；镜像已装 tzdata |
| 权限问题 | 用 `id -u` / `id -g` 查宿主机 data 属主，填到 `.env` 的 `PUID`/`PGID` |

## 十、部署验收清单

```sh
docker compose up -d --build
docker compose ps                                    # healthy
curl -s http://127.0.0.1:38888/api/health             # status=ok，6 项 checks 全 true
curl -s -H 'X-GeoBank-Token: <口令>' http://127.0.0.1:38888/api/info
docker compose exec -T geobank python tools/backup.py
docker compose restart geobank                       # 重启后数据仍在
```
