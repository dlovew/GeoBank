---
name: geobank-geo-import
description: 把地理试卷、讲义、练习册或题目图片转换为 GeoBank 题库导入文件（JSON Lines + Question Schema v1.0.0），本地校验通过后交付用户导入 Web 端。当用户提到地理题目录入/题库导入/拆题/GeoBank 时使用。
license: MIT
when_to_use: Use when user asks to import geography questions into GeoBank, convert exam papers to question bank format, or process geography exam materials.
---

# GeoBank 题目导入 Skill

本 skill 适用于任何支持文件读取和代码执行的 AI Agent（如 Claude Code、Doubao、WordBuddy 等）。

工作流程：Agent 读取用户提供的材料 → 按本 skill 规则拆题并结构化 → 用 `validate.py` 自检 → 交付 JSONL 文件给用户导入 GeoBank Web 界面。

本 skill 只做**转换与校验**，不做入库。入库由用户在 GeoBank Web 界面完成。

## 0. 安装

### 方式 A：放入 Agent 的 skills 目录

将 `skill/` 文件夹整体复制到 Agent 的技能目录：
- Claude Code: `~/.claude/skills/geobank-geo-import/`
- 其他 Agent: 按 Agent 文档放置，确保 `SKILL.md`、`validate.py`、`schema.json` 在同一目录

### 方式 B：作为对话上下文加载

如果 Agent 不支持 skills 目录，可将 `SKILL.md` 内容直接粘贴到对话开头，并把 `validate.py` 和 `schema.json` 放在工作目录，告知 Agent 执行 `python validate.py <输出文件>` 进行校验。

### 依赖

校验脚本只依赖 Python 3.10+ 和 `jsonschema`：

```sh
pip install "jsonschema>=4.18"
```

`validate.py` 会自动查找同级目录的 `schema.json`（便携模式），找不到时回退到 `../schemas/question.schema.json`（仓库内运行）。也可以用 `--schema <路径>` 显式指定。

## 1. 输入材料

| 材料类型 | 处理方式 |
| --- | --- |
| 纯文本 / Markdown | 直接作为题干来源 |
| .docx / .pdf / 图片 | 由 Agent 自身多模态能力读取；题目与图注必须逐字核对，公式用 LaTeX 重写 |
| 网页 / URL | 先抓取正文，再按同一流程处理 |

一次任务只处理用户明确指定范围的材料。**不要**顺手把整个文件目录批量转换。

## 2. 工作流

1. **确认范围**：材料路径、题目数量、是否包含答案解析、学科章节。
2. **拆题**：按题号切分，保留原始题号在 `source_ref` 里，便于用户回查。
3. **判定题型**（只有两种）：
   - `单项选择`：只有一个正确答案的选择题，必须带 2–10 个选项，答案为单个字母（如 `"B"`）。
   - `综合题`：涵盖多选、填空、简答、材料分析、读图作答等所有非单项选择题。可带选项（多选），也可不带；答案写文本或多字母（如 `"AC"`）。
4. **标注知识点**：输出**路径数组**，从粗到细，最多 4 级，如 `[["自然地理","大气","气候类型"],["区域地理","东亚"]]`。一道题可挂多条路径。
5. **处理图像**：图片是题目的一部分，不能丢也不能编。能在本地定位到原图时，按 `images/q<N>-<含义>.png` 命名并放到输出文件同级的 `images/` 目录；无法获取文件时**不要**凭描述生成图片，改为在报告里列出缺失清单。
6. **写 JSONL**：一条记录一行，UTF-8 无 BOM，LF 换行。
7. **跑校验**：`python validate.py <输出文件>`，直到 0 error。
8. **交付报告**：见第 8 节。

## 3. 输出文件格式

- 文件名：`geobank-<主题>-<YYYYMMDD>.jsonl`
- 一行一个 JSON 对象，不允许注释、不允许尾逗号、不允许数组包裹
- 每行必须能单独解析；任何一行失败都不影响其他行
- 记录里**禁止出现** `id`、`status`、`created_at`、`updated_at`、`content_hash`：这些由服务端生成
- `schema_version` 填 `"1.0.0"`
- 同一批次内用 `client_ref`（如 `q1`、`q2`）标识记录

`record` 完整字段定义见 `schema.json` 的 `$defs/QuestionInput`，这是唯一权威来源。

## 4. 字段摘要

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `client_ref` | 否 | 批次内引用名，`^[A-Za-z0-9_.-]+$`，≤64 字符 |
| `content` | 是 | 题干，Markdown + 行内 `$...$` LaTeX；≤20000 字符 |
| `options` | 单项选择必填 | `[{ "label": "A", "content": "..." }]`，2–10 项；综合题可省略 |
| `answer` | 是 | 单项选择写单个字母（如 `"B"`）；综合题写答案文本或多字母（如 `"AC"`）；材料没给答案时写 `原始材料未给出答案` |
| `analysis` | 否 | 解析，Markdown + LaTeX；难度 ≥4 建议必填 |
| `difficulty` | 是 | 整数 1–5（1 极易，5 极难） |
| `question_type` | 是 | `单项选择` 或 `综合题` |
| `knowledge_points` | 是 | 知识点路径数组，1–12 条，每条 1–4 级 |
| `images` | 否 | 见下 |
| `source` | 否 | `手动录入` / `skill导入` / `批量导入`；缺省由服务端补 |
| `source_ref` | 否 | 原始出处：文件名、页码、题号、URL |

### 图像项 `images[]`

| 字段 | 说明 |
| --- | --- |
| `file` | 导入包内相对路径，如 `images/q1-contour.png`；禁止绝对路径和 `..` |
| `asset_id` | 仅在引用库内已有图像时使用（UUID） |
| `role` | `地图` / `示意图` / `图表` / `实景`，必填 |
| `caption` | 图题/图注原文 |
| `order` | 同题内顺序，从 1 开始 |
| `sha256` | 图片文件哈希（可选） |
| `spatial_meta` | 空间元数据（regions/points/bbox/direction/scale/elevation_m） |

## 5. 硬性规则

1. **不编造**：题干、选项、答案、图注一律来自材料。材料没给答案时，`answer` 写 `原始材料未给出答案`。
2. **不丢图**：材料里有图而输出里没有图像项，视为不合格输出。
3. **不改题**：可以修排版，但不得改动数值、地名、条件与问法。
4. **不塞服务端字段**：出现 `id`/`status` 等字段会被 schema 直接拒绝。
5. **知识点用路径**，不要写成 `"自然地理/大气/气候类型"` 斜杠字符串，也不要只写一个泛标签 `"地理"`。
6. **难度用整数 1–5**。
7. 同一批次内不要重复录入同一道题。

## 6. 示例

### 单项选择

```json
{"schema_version":"1.0.0","client_ref":"q1","content":"地中海沿岸地区夏季炎热干燥、冬季温和多雨，其对应的气候类型是（  ）","options":[{"label":"A","content":"温带海洋性气候"},{"label":"B","content":"温带大陆性气候"},{"label":"C","content":"地中海气候"},{"label":"D","content":"热带草原气候"}],"answer":"C","analysis":"地中海气候分布在南北纬 30°–40° 大陆西岸。","difficulty":2,"question_type":"单项选择","knowledge_points":[["自然地理","地球上的大气","气候类型与气候变化"]],"source":"skill导入","source_ref":"人教版必修一第二章课后练习"}
```

### 综合题（含图的材料分析）

```json
{"schema_version":"1.0.0","client_ref":"q2","content":"阅读图文材料，完成下列要求。\n\n材料一 某河段 1990—2020 年输沙量变化如图1所示。\n（1）描述 1990—2020 年该河段输沙量的变化特征。\n（2）从流水作用角度，说明上游植被恢复对该河段河道形态的影响。","answer":"（1）1990—2000 年输沙量总体平稳，2000 年后明显下降。\n（2）植被恢复使地表径流流速减小、侵蚀减弱，河流含沙量下降，河道下切加深。","difficulty":5,"question_type":"综合题","knowledge_points":[["自然地理","地貌","河流地貌"]],"images":[{"file":"images/q2-sediment.png","role":"图表","caption":"图1 某河段输沙量变化","order":1}],"source":"skill导入","source_ref":"2024年全国甲卷地理改编"}
```

## 7. 校验

```sh
python validate.py geobank-某主题-20260101.jsonl
python validate.py geobank-某主题-20260101.jsonl --strict --check-files
python validate.py geobank-某主题-20260101.jsonl --json > report.json
```

- 退出码：`0` 通过，`1` 有 error，`2` 参数或环境问题。

常见错误：

| 报错 | 处理 |
| --- | --- |
| `/difficulty 6 大于最大值 5` | 难度只能是 1–5 整数 |
| `/answer 'D' 不在选项 ['A','B','C'] 中` | 答案字母与选项不匹配 |
| `/question_type '读图题' 不在枚举中` | 已废弃的题型；用 `综合题` |
| `/options 选项字母重复` | 重新编号 A/B/C/D |
| `Additional properties are not allowed` | 删掉服务端字段 |

## 8. 交付报告模板

```
已完成：<材料名> → <输出文件>（<N> 道题）
校验：0 error / <M> warning
题目分布：单项选择 x，综合题 y
图片：<k> 张已落盘到 images/；缺失 <j> 张
待确认：<答案缺失的题号、无法识别的符号>
下一步：在 GeoBank Web 界面「导入 skill 输出文件」上传该 JSONL，导入后为 draft 状态，需审核。
```

**不要**在报告中声称已完成入库或审核。
