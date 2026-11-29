# GeoBank · 地理题库与同步练习

面向地理教师的本地题库：按教材节存题、审核发布、按节或知识点生成同步练习、打印成 PDF，并支持课件/导学案挂载与班级学情分析。Docker 部署在 NAS 上，**默认只监听本机**；远程使用需设置共享访问口令，并接入 Tailscale 或带认证的 HTTPS 反向代理。没有账号体系，不适合多人共享。

## 功能

- **题库**：手动录入 / JSONL 导入 / 图片·PDF·Word 多模态解析 / zip 打包导入；内容哈希去重，题库只进草稿，审核后才可用。题型精简为**单项选择**与**综合题**两类。
- **教材目录**：鲁教版、人教版高中各 5 册（168 个节/活动节点），按教材节浏览；知识点为学科网式三级词表（99 节点）。
- **同步练习**：按教材节或勾选知识点抽题，支持难度配额、`seed` 复现、同知识点上限；生成的练习存题目快照，改题不影响历史练习。
- **出题成品**：A4 打印页、自包含 HTML、服务端 PDF（学生版 / 教师版，答案页独立）。
- **课件与导学案**：教材版本 → 册次 → 单元 → 节四级目录直接嵌在侧栏“课件导学案”下，进入工作区自动展开、再点可收起；在对应节“+”直接上传，PDF/图片在线预览，Office 下载。
- **学情分析**：导入批阅结果（CSV/JSON）→ 每题正确率、知识点掌握度、薄弱点一键强化出题；可选 AI 诊断。
- **界面**：苹果风明暗主题，侧栏工作区（工作台 / 同步练习 / 题库 / 导入 / 学情 / 课件），无构建原生 JS，手机端自动转为横向导航。

## 快速开始

### Docker（推荐）

```sh
# 公开镜像，直接拉取
docker pull ghcr.io/dlovew/geobank:latest
docker compose up -d
```

打开 `http://<主机>:38888/`（默认仅本机可访问）。数据全部落在 `./data`。容器内部端口仍为 8000，外部映射端口为 38888。

**从外网使用**：在 `.env` 设置 `GEOBANK_ACCESS_TOKEN`（用 `openssl rand -hex 24` 生成）与 `GEOBANK_BIND_IP=0.0.0.0`，重建容器后用 Tailscale IP 访问；或在反向代理层做 HTTPS + 认证并保持只监听本机。详见 `docs/DEPLOY.md` 第六节。

首次启动会自动建库并加载教材目录与知识点词表。项目只提供 Docker 部署方式，没有 Windows 启动脚本。

## 目录结构

```
backend/app/        FastAPI 应用（题目、练习、课件、导入、学情、可选口令门禁）
backend/static/     无构建前端（原生 JS，苹果风明暗主题）
backend/tests/      pytest 测试（65 个用例）
schemas/            JSON Schema：题目 / 教材目录 / 知识点词表
data/curriculum/    教材目录（只读契约数据）
data/knowledge/     知识点词表
skill/              本地 Agent 导入 skill（便携，含 schema.json，支持 Claude Code / Doubao / WordBuddy 等）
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

- `docs/DEPLOY.md`：Docker 构建、GHCR 镜像、NAS 部署、反向代理、备份恢复
- `docs/CATALOG.md`：教材目录维护与新增册次流程
- `skill/SKILL.md`：本地 Agent 批量录入题目的格式契约

## 测试

```sh
pip install -r backend/requirements-dev.txt
pytest
```

私有项目，未附带开源许可证，未经授权请勿分发。

## CI / 镜像自动构建

镜像通过 GitHub Actions 自动构建并推送到 GHCR：

- **push main**：每次合并到 main 自动构建，打 `latest` + 短 SHA 标签
- **push tag `v*`**：推送版本标签（如 `v0.10.0`）触发，额外打 `0.10.0` 版本号标签
- **workflow_dispatch**：在 Actions 页面手动触发

发布新版本只需：

```sh
# 1. 修改 backend/app/config.py 的 APP_VERSION
# 2. 提交并推送
git add -A && git commit -m "release: v0.10.0" && git push
# 3. 打版本 tag 触发正式发布
git tag v0.10.0 && git push origin v0.10.0
```
