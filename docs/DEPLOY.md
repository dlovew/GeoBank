# GeoBank 部署指南（Docker / NAS）

> 适用版本：0.8.0（数据库 schema v5）
> 系统本身**不带登录与权限**，按"单人内网自用"设计。**不要把它直接暴露到公网**，外网访问用 VPN 或带认证的反向代理。

## 一、要求

| 项 | 要求 |
| --- | --- |
| 硬件 | x86_64 / arm64，内存 512 MB 起（OCR 走外部 API，不在本地跑模型） |
| 系统 | 任何能跑 Docker 的 Linux/macOS/Windows；NAS 需支持 Docker Compose v2 |
| Docker | 20.10+，Compose v2（`docker compose` 而非 `docker-compose`） |
| 磁盘 | 镜像约 350 MB；数据按题目图片与课件实际占用增长 |

## 二、快速开始

```sh
# 1. 准备配置（可选：端口、时区、OCR）
cp .env.example .env

# 2. 构建并启动
docker compose up -d --build

# 3. 看状态与日志
docker compose ps
docker compose logs -f geobank

# 4. 打开浏览器
#    http://<NAS_IP>:8000/
#    接口文档 http://<NAS_IP>:8000/api/docs
```

首次启动会自动建库（schema v5）、加载教材目录与知识点词表、创建 `/data/assets`。健康检查通过后 `docker compose ps` 显示 `healthy`。

## 三、打包镜像

### 3.1 本机构建

```sh
# 带版本号构建（推荐，便于回滚）
docker build -t geobank:0.8.0 .
docker tag geobank:0.8.0 geobank:latest
```

**国内网络（构建卡在 `apt-get update` 或 pip 下载慢）**：换镜像源，通常能从十几分钟降到 1–2 分钟。

```sh
docker build -t geobank:0.8.0 \
  --build-arg APT_MIRROR=mirrors.aliyun.com \
  --build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple .

# 或用 compose（写进 .env 后自动透传）
#   APT_MIRROR=mirrors.aliyun.com
#   PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple
docker compose build
```

构建阶段已为 apt 列表与 pip 缓存加了 BuildKit 缓存挂载（`--mount=type=cache`），**中途失败后重试不会重新下载已拿到的索引/包**。看进度用 `docker build --progress=plain .`。

实在装不上系统字体时可以跳过（PDF 改用挂载的字体）：

```sh
docker build -t geobank:0.8.0 --build-arg INSTALL_FONTS=0 .
# 然后把任意 .ttf/.ttc 放进 ./data/fonts/（容器内 /data/fonts），PDF 会自动发现
```

`.dockerignore` 已排除 `reference/`、`.tools/`、`data/.cache`、本地数据库等，构建上下文只有源码与契约数据（约 2 MB，不含缓存）。

### 3.2 导出到没有外网的 NAS

```sh
# 在有网的机器上
docker save geobank:0.8.0 -o geobank-0.8.0.tar
gzip geobank-0.8.0.tar

# 拷到 NAS 后
gunzip geobank-0.8.0.tar.gz
docker load -i geobank-0.8.0.tar
docker images | grep geobank
```

随后在 NAS 上用同一个 `docker-compose.yml`，把 `image:` 改成 `geobank:0.8.0`（或设置 `GEOBANK_IMAGE=geobank:0.8.0`），并**删掉 `build:` 段**或保持原样（有 build 段时 compose 只在本地无镜像时才构建）：

```sh
GEOBANK_IMAGE=geobank:0.8.0 docker compose up -d
```

### 3.3 由 GitHub Actions 自动构建（推荐，NAS 直接拉）

仓库自带 `.github/workflows/docker.yml`：推送到 `main` 或打 `v*` 标签时，自动构建 **amd64 + arm64** 并推送到 GHCR。

```text
ghcr.io/dlovew/geobank:latest       # 默认分支最新
ghcr.io/dlovew/geobank:0.9.0        # 取自 backend/app/config.py 的 APP_VERSION
ghcr.io/dlovew/geobank:sha-172412e  # 每次提交
```

镜像只构建 `linux/amd64`（NAS 若为 arm64 需要在 workflow 里加回 `linux/arm64`）。

私有仓库的镜像默认也是私有，NAS 上需要先登录（密码用 PAT，勾 `read:packages`）：

```sh
echo "你的PAT" | docker login ghcr.io -u dlovew --password-stdin
docker pull ghcr.io/dlovew/geobank:latest
```

NAS 上不用改 `docker-compose.yml`，在 `.env` 里指定镜像即可（compose 的 `image:` 已经是变量）：

```dotenv
GEOBANK_IMAGE=ghcr.io/dlovew/geobank:0.9.0
```

`docker compose pull` 会拉取它；本机没有该镜像时 `build:` 段才会触发构建，所以 NAS 上不会重新编译。

更新：

```sh
docker compose pull && docker compose up -d
```

### 3.4 多架构（群晖/树莓派等 arm64）

```sh
docker buildx build --platform linux/amd64,linux/arm64 -t geobank:0.8.0 --push <你的镜像仓库>
# 或只给本机架构导出：
docker buildx build --platform linux/arm64 -t geobank:0.8.0 --load .
```

## 四、目录与数据卷

```
./data/                    →  容器 /data（唯一需要备份的目录）
├─ geobank.db              SQLite 主库（WAL 模式，配 -wal/-shm）
├─ assets/questions/       题目配图
├─ assets/courseware/      课件 / 导学案文件
├─ backups/                 backup.py 默认输出目录
└─ fonts/                   （可选）放 .ttf/.ttc 覆盖 PDF 字体
```

容器内 `/app/data` 是**只读的契约数据**（教材目录、知识点词表），随镜像分发，不要在宿主机改它——要加教材请改仓库里的 `data/curriculum/` 后重建镜像。

## 五、环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `GEOBANK_PORT` | 8000 | 宿主机映射端口 |
| `TZ` | Asia/Shanghai | 时区（镜像已装 tzdata） |
| `GEOBANK_LOG_LEVEL` | INFO | 日志级别 |
| `GEOBANK_OCR_PROVIDER` | auto | `auto`/`openai`/`mock` |
| `GEOBANK_OCR_BASE_URL` | 空 | OpenAI 兼容接口地址 |
| `GEOBANK_OCR_API_KEY` | 空 | 接口 Key |
| `GEOBANK_OCR_MODEL` | 空 | 模型名，如 `qwen-vl-max` |
| `GEOBANK_OCR_TIMEOUT` | 120 | 解析超时（秒） |
| `GEOBANK_PDF_FONT` | 空 | 指定 PDF 中文字体路径（容器内默认用 `fonts-wqy-zenhei`） |
| `GEOBANK_IMAGE` | geobank:latest | compose 使用的镜像 tag |

OCR 示例（`.env`）：

```dotenv
GEOBANK_OCR_PROVIDER=openai
GEOBANK_OCR_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
GEOBANK_OCR_API_KEY=sk-xxxx
GEOBANK_OCR_MODEL=qwen-vl-max
```

改完 `docker compose up -d` 会重建容器并生效。

## 六、备份与恢复

### 6.1 备份（可在线执行）

```sh
# 容器内（推荐，路径一致）
docker compose exec geobank python tools/backup.py

# 宿主机
python tools/backup.py --data-dir ./data
```

产物：`data/backups/geobank-<时间>.zip`，内含 `manifest.json`（schema 版本、各表行数、文件数）+ 一致性快照的 `geobank.db` + `assets/`。
SQLite 用官方 backup API 取快照，**服务运行中备份也是安全**的。

建议：NAS 计划任务每天执行一次，并把 `data/backups/` 同步到别的盘。

### 6.2 恢复（必须停服务）

```sh
docker compose down
docker compose run --rm geobank python tools/restore.py --archive /data/backups/geobank-20261129-1530.zip --force
docker compose up -d
```

恢复脚本会：校验包内路径（拒绝 `..` 与绝对路径）→ 旧库改名 `geobank.db.bak-<时间>` → 清理旧 `-wal/-shm` → 解包 `assets/` → 逐表比对行数并打印 `[ok]/[不一致]`。

Windows 本地也可以直接双击 `backup.bat` / 把 zip 拖到 `restore.bat` 上。

## 七、升级

```sh
git pull                     # 或替换源码包
docker compose build --no-cache
docker compose up -d
```

数据库迁移在启动时自动执行（`PRAGMA user_version` 逐版补齐），不需要手工 SQL。升级前先备份。

## 八、外网访问与安全

系统**没有账号体系**，因此：

- 首选 **VPN**（WireGuard / Tailscale / NAS 自带 VPN），手机和电脑接进内网后访问 `http://NAS_IP:8000`。
- 其次 **反向代理 + HTTPS + 基础认证**（Nginx Proxy Manager、Caddy、群晖反代均可）：

```nginx
location / {
    auth_basic "GeoBank";
    auth_basic_user_file /etc/nginx/.htpasswd;
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    client_max_body_size 200m;   # 课件与 zip 上传
}
```

- **不要**把 `8000` 端口直接映射到公网，也不要用端口转发裸奔。
- 建议只在局域网监听；如宿主机多网卡，可把 compose 的端口绑定改为 `127.0.0.1:8000:8000`，仅让反代访问。

## 九、常见问题

| 现象 | 处理 |
| --- | --- |
| `docker compose ps` 一直 `starting` | 看 `docker compose logs geobank`；多为 `/data` 权限或 schema 迁移失败 |
| 构建卡在 `apt-get update` / 索引下载 | 国内访问 `deb.debian.org` 慢：加 `--build-arg APT_MIRROR=mirrors.aliyun.com`；重试会命中缓存 |
| 构建卡在 pip 下载 | 加 `--build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple` |
| 不想装系统字体 | `--build-arg INSTALL_FONTS=0`，再把字体放进 `./data/fonts/` |
| 打不开页面 | 确认端口未被占用；反代场景确认 `client_max_body_size` |
| PDF 中文变方块/空白 | 镜像内已有文泉驿；若挂载了 `data/fonts`，确认字体文件完整或设置 `GEOBANK_PDF_FONT` |
| 课件上传 413 | 反代/网关的请求体上限太小，调到 200 MB |
| OCR 返回 409 | 没配 `GEOBANK_OCR_*`；`GET /api/ocr/providers` 可查看缺哪项 |
| 时间不对 | 确认 `TZ` 与宿主机时区；镜像已装 tzdata |
| 想用非 root 运行 | 自行在 compose 里加 `user: "1000:1000"`，并确保 `./data` 属主匹配 |

## 十、部署验收清单

```sh
docker compose up -d --build
docker compose ps                                   # healthy
curl -s http://127.0.0.1:8000/api/health            # status=ok，6 项 checks 全 true
curl -s http://127.0.0.1:8000/api/info              # 目录：2 版本 / 10 册 / 168 节
docker compose exec geobank python tools/backup.py  # 能产出 zip
docker compose restart geobank                      # 重启后数据仍在
```
