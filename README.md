# GeoBank · 地理题库与同步练习

面向地理教师的本地题库：按教材节存题、审核发布、按节或知识点生成同步练习、打印成 PDF，并支持课件/导学案挂载与班级学情分析。Docker 部署在 NAS 上，**默认只监听本机**；远程使用需设置共享访问口令，并接入 Tailscale 或带认证的 HTTPS 反向代理。没有账号体系，不适合多人共享。

## 功能

- **题库**：手动录入 / 图片·PDF·Word 多模态解析 / **试卷导入**（Word 试卷交给 WorkBuddy、豆包等 Agent，按技能拆题并把配图一起打成 zip，上传即导入）；题库页采用“筛选 + 列表 + 详情”布局，详情展示知识点与推导出的关联教材节；内容哈希去重，题库只进草稿，审核后才可用。题型精简为**单项选择**与**综合题**两类。
- **材料组**：一则材料下的多道小题归为一组，材料与材料图只存一份；抽到组内任一题都带材料，组内题目连续排列，打印时材料只出现一次。
- **教材目录**：鲁教版、人教版高中各 5 册（168 个节/活动节点），按教材节浏览；知识点为学科网式三级词表（99 节点）。
- **AI 组卷**：按教材节（可整章全选、跨册多选）或任意层级知识点抽题，支持难度配额、`seed` 复现、同知识点上限、整组抽取（材料组一抽全带）；生成的练习存题目快照，改题不影响历史练习。
- **出题成品**：A4 打印页、自包含 HTML、服务端 PDF（学生版 / 教师版，答案页独立）。
- **课件与导学案**：教材版本 → 册次 → 单元 → 节四级目录直接嵌在侧栏“课件导学案”下，进入工作区自动展开、再点可收起；在对应节“+”直接上传，PDF/图片在线预览，Office 下载。
- **学情分析**：导入批阅结果（CSV/JSON）→ 每题正确率、知识点掌握度、薄弱点一键强化出题；可选 AI 诊断。
- **界面**：苹果风明暗主题，侧栏工作区（工作台 / AI 组卷 / 题库管理 / 自动导入 / 试卷导入 / 学情 / 课件），无构建原生 JS，手机端自动转为横向导航。

## 快速开始

创建一个目录，放入以下两个文件，然后启动：

```sh
mkdir geobank && cd geobank
```

**`docker-compose.yml`**

```yaml
services:
  geobank:
    image: dlovew/geobank:latest
    container_name: geobank
    restart: unless-stopped
    ports:
      - '38888:8000'
    volumes:
      - './data:/data'
    environment:
      - 'TZ=Asia/Shanghai'
      - 'PUID=1000'
      - 'PGID=1000'
      # 远程访问时取消注释并填入口令（openssl rand -hex 24 生成）
      # - 'GEOBANK_ACCESS_TOKEN=你的口令'
      # 多模态 AI 导入（可选，三项都填才能启用）
      # - 'GEOBANK_AI_BASE_URL='
      # - 'GEOBANK_AI_API_KEY='
      # - 'GEOBANK_AI_MODEL='
```

启动：

```sh
docker compose up -d
```

打开 `http://localhost:38888/`。数据落在 `./data`。

**远程访问**：在 `environment` 里加 `GEOBANK_ACCESS_TOKEN` 和端口映射改为 `'0.0.0.0:38888:8000'`，然后 `docker compose up -d` 重建。

首次启动自动建库并加载教材目录与知识点词表。

## 目录结构

```
backend/app/        FastAPI 应用（题目、练习、课件、导入、学情、可选口令门禁）
backend/static/     无构建前端（原生 JS，苹果风明暗主题）
backend/tests/      pytest 测试（87 个用例）
schemas/            JSON Schema：题目 / 教材目录 / 知识点词表
data/curriculum/    教材目录（只读契约数据）
data/knowledge/     知识点词表
skill/              本地 Agent 试卷导入 skill（便携，含 schema.json / knowledge.json / pack.py，支持 Claude Code / Doubao / WordBuddy 等；可在「试卷导入」页直接下载）
tools/              目录抓取、校验、备份、恢复
docs/               目录维护手册、部署指南
```

## 数据与备份

运行数据只在 `./data`：`geobank.db`（SQLite）、`assets/`（配图与课件）、`backups/`。

```sh
python tools/backup.py --data-dir ./data      # 生成 data/backups/geobank-*.zip
python tools/restore.py --archive <zip> --force
```

## 文档

- `docs/DEPLOY.md`：Docker 构建、Docker Hub 镜像、NAS 部署、反向代理、备份恢复
- `docs/CATALOG.md`：教材目录维护与新增册次流程
- `skill/SKILL.md`：本地 Agent 批量录入题目的格式契约

## 测试

```sh
pip install -r backend/requirements-dev.txt
pytest
```

私有项目，未附带开源许可证，未经授权请勿分发。

## CI / 镜像自动构建

镜像通过 GitHub Actions 构建并推送到 **Docker Hub**（`dlovew/geobank`，公开可匿名拉取）：

- **push tag `v*`**：只有发版才构建，一次发布只跑一次；同时打 `latest` + 版本号（如 `0.13.0`） + 短 SHA 标签
- **workflow_dispatch**：在 Actions 页面手动触发，用于补发或重建镜像
- 日常提交到 main **不再**触发构建，镜像保持在上一次发布的状态

构建依赖仓库 secret `DOCKERHUB_USERNAME` 与 `DOCKERHUB_TOKEN`，缺失时 workflow 会直接报错。

发布新版本只需：

```sh
# 1. 修改 backend/app/config.py 的 APP_VERSION
# 2. 提交并推送
git add -A && git commit -m "release: v0.13.0" && git push
# 3. 打版本 tag 触发正式发布
git tag v0.13.0 && git push origin v0.13.0
```
