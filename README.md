# GeoBank · 地理题库与同步练习

面向地理教师的本地题库：按教材节存题、审核发布、按节或知识点生成同步练习、打印成 PDF，并支持课件/导学案挂载与班级学情分析。单人内网自用，**不内置登录**，请勿直接暴露到公网。

## 功能

- **题库**：手动录入 / JSONL 导入 / 图片·PDF·Word 多模态解析 / zip 打包导入；内容哈希去重，题库只进草稿，审核后才可用。
- **教材目录**：鲁教版、人教版高中各 5 册（168 个节/活动节点），按教材节浏览；知识点为学科网式三级词表（99 节点）。
- **同步练习**：按教材节或勾选知识点抽题，支持难度配额、`seed` 复现、同知识点上限；生成的练习存题目快照，改题不影响历史练习。
- **出题成品**：A4 打印页、自包含 HTML、服务端 PDF（学生版 / 教师版，答案页独立）。
- **课件与导学案**：按教材节挂载多文件，PDF/图片在线预览，Office 下载。
- **学情分析**：导入批阅结果（CSV/JSON）→ 每题正确率、知识点掌握度、薄弱点一键强化出题；可选 AI 诊断。

## 快速开始

### Docker（推荐）

```sh
# 私有镜像需先登录（PAT 勾 read:packages），再拉取
echo "<你的PAT>" | docker login ghcr.io -u dlovew --password-stdin
docker pull ghcr.io/dlovew/geobank:latest
docker compose up -d
```

打开 `http://<主机>:8000/`。数据全部落在 `./data`。

### 本地（Windows）

```bat
start.bat
```

首次启动会自动建库并加载教材目录与知识点词表。

## 目录结构

```
backend/app/        FastAPI 应用（题目、练习、课件、导入、学情）
backend/static/     无构建前端（原生 JS）
backend/tests/      pytest 测试（61 个用例）
schemas/            JSON Schema：题目 / 教材目录 / 知识点词表
data/curriculum/    教材目录（只读契约数据）
data/knowledge/     知识点词表
skill/              本地 Agent 导入 skill + 校验脚本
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
