---
name: geobank-question-import
description: 把地理试卷、讲义、练习册或题目图片转换为 GeoBank 题库导入文件（JSON Lines + Question Schema v1.0.0），本地校验通过后交付用户导入 Web 端。当用户提到地理题目录入/题库导入/拆题/GeoBank 时使用。
---

# GeoBank 题目导入 Skill

这是 GeoBank 的**方式 B** 导入通道：由本地 Agent 完成"读材料 → 结构化 → 自检"，只把结构化文本交给服务端，省掉服务端的 OCR 与解析 token。

本 skill 只做**转换与校验**，不做入库。入库由用户在 GeoBank Web 界面选择"导入 skill 输出文件"完成，导入后一律进入 `draft` 暂存区，需人工审核。

## 0. 安装

把 `skill/` 目录整体复制到 Agent 的 skills 目录（Claude Code 为 `~/.claude/skills/geobank-question-import/`），保证 `validate.py` 与 `SKILL.md` 同目录。校验脚本只依赖 Python 3.10+ 与 `jsonschema`：

```sh
pip install "jsonschema>=4.18"
```

schema 文件的定位顺序：脚本同级的 `../schemas/question.schema.json`；找不到时用 `--schema <路径>` 显式指定（例如从 GeoBank 仓库根运行 `python skill/validate.py ...` 时会自动命中）。

## 1. 输入材料怎么交给 Agent

任选其一，优先使用可复制文本：

| 材料 | 处理方式 |
| --- | --- |
| 纯文本 / Markdown | 直接作为题干来源 |
| .docx / .pdf / 图片 | 由 Agent 自身多模态能力读取；题目与图注必须逐字核对，公式用 LaTeX 重写 |
| 网页 / URL | 先抓取正文，再按同一流程处理 |

一次任务只处理用户明确指定范围的材料。**不要**顺手把整个文件目录批量转换，除非用户明确要求批量。

## 2. 工作流

1. **确认范围**：材料路径、题目数量、是否包含答案解析、学科章节。
2. **拆题**：按题号切分，保留原始题号在 `source_ref` 或报告里，便于用户回查。
3. **判定题型**：`单选` / `多选` / `填空` / `简答` / `材料分析` / `读图题`。带图且要求读图作答的用 `读图题`；含大段材料的综合题用 `材料分析`。
4. **标注知识点**：输出**路径数组**，从粗到细，最多 4 级，如 `[["自然地理","大气","气候类型"],["区域地理","东亚"]]`。一道题可挂多条路径，但不要堆砌无关标签。
5. **处理图像**：图片是题目的一部分，不能丢也不能编。能在本地定位到原图时，按 `images/q<N>-<含义>.png` 命名并把文件放到输出文件同级的 `images/` 目录；无法获取文件时**不要**凭描述生成图片，改为在报告里列出缺失清单。
6. **写 JSONL**：一条记录一行，UTF-8 无 BOM，LF 换行。
7. **跑校验**：`python validate.py <输出文件>`，直到 0 error。
8. **交付报告**：见第 8 节。

## 3. 输出文件格式

- 文件名：`geobank-<主题>-<YYYYMMDD>.jsonl`
- 一行一个 JSON 对象，不允许注释、不允许尾逗号、不允许数组包裹
- 每行必须能单独解析；任何一行失败都不影响其他行
- 记录里**禁止出现** `id`、`status`、`created_at`、`updated_at`、`content_hash`：这些由服务端生成
- `schema_version` 填 `"1.0.0"`
- 同一批次内用 `client_ref`（如 `q1`、`q2`）标识记录，方便报错定位与图像分组；它入库后会被丢弃

`record` 完整字段定义见 `schemas/question.schema.json` 的 `$defs/QuestionInput`，这是唯一权威来源，本文件只是摘要。

## 4. 字段摘要

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `client_ref` | 否 | 批次内引用名，`^[A-Za-z0-9_.-]+$`，≤64 字符 |
| `content` | 是 | 题干，Markdown + 行内 `$...$` LaTeX；≤20000 字符 |
| `options` | 单选/多选必填 | `[{ "label": "A", "content": "..." }]`，单选 2–10 项，多选 3–10 项；填空/简答不得带选项 |
| `answer` | 是 | 选择题写字母（单选 `A`，多选 `AC`），其他写答案文本；≤8000 字符 |
| `analysis` | 否 | 解析，Markdown + LaTeX；难度 ≥4 建议必填 |
| `difficulty` | 是 | 整数 1–5（1 极易，5 极难），不要用 easy/medium/hard |
| `question_type` | 是 | 六种题型之一，见上 |
| `knowledge_points` | 是 | 知识点**路径数组的数组**，1–12 条，每条 1–4 级；路径必须来自 GeoBank 知识点词表（`自然地理 / 地球上的大气 / 大气的受热过程` 这一层级），见第 5 节第 5 条 |
| `images` | 读图题必填 | 见下 |
| `source` | 否 | `手动录入` / `skill导入` / `批量导入`；缺省由服务端按入口补 |
| `source_ref` | 否 | 原始出处：文件名、页码、题号、URL |

### 图像项 `images[]`

| 字段 | 说明 |
| --- | --- |
| `file` | 导入包内相对路径，如 `images/q1-contour.png`。与 `asset_id` 二选一；禁止绝对路径、盘符、反斜杠、`..` |
| `asset_id` | 仅在引用库内已有图像时使用（UUID），一般不要自己写 |
| `role` | `地图` / `示意图` / `图表` / `实景`，必填 |
| `caption` | 图题/图注原文，如 `图1 某区域等高线地形图（单位：米）` |
| `order` | 同题内顺序，从 1 开始 |
| `sha256` | 图片文件哈希（可选，有则服务端按内容去重） |
| `spatial_meta` | 空间元数据，见下 |

`role` 判定：带经纬网/等高线/政区/气候分布等空间信息的图 → `地图`；剖面图、原理图解、流程图 → `示意图`；柱状/折线/饼图/统计表图 → `图表`；照片 → `实景`。

### 空间元数据 `spatial_meta`

只填**材料里确实有**的信息，宁可留空也不要推测：

| 字段 | 示例 |
| --- | --- |
| `regions` | `["黄土高原"]` |
| `points` | `[{"label":"甲","pixel":{"x":0.28,"y":0.34}}]`，`pixel` 为图内归一化坐标（左上 0,0）；有真实经纬度时用 `lat`/`lon` |
| `bbox` | `[73.5, 18.0, 135.0, 53.5]`（minLon/minLat/maxLon/maxLat） |
| `direction` | 方位关系：`北` `东北` `东` `东南` `南` `西南` `西` `西北` |
| `scale` | `1:50000`、`图上1厘米代表实地距离5千米` |
| `elevation_m` | `500` |
| `projection` / `coordinate_system` | 预留，无把握就不填 |

后续要加自定义字段，用 `x-` 前缀（如 `x-source-map`），不要改动已有字段名。

## 5. 硬性规则

1. **不编造**：题干、选项、答案、图注一律来自材料。材料没给答案时，`answer` 写 `原始材料未给出答案`，并在报告里单独列出该题。
2. **不丢图**：材料里有图而输出里没有图像项，视为不合格输出。图缺失时在报告中明确列出。
3. **不改题**：可以修排版、Unicode 特殊符号、明显 OCR 错字，但不得改动数值、地名、条件与问法。
4. **不塞服务端字段**：出现 `id`/`status` 等字段会被 schema 直接拒绝。
5. **知识点用路径**，不要写成 `"自然地理/大气/气候类型"` 这种斜杠字符串，也不要只写一个泛标签 `"地理"`。路径应当命中 GeoBank 知识点词表（`data/knowledge/geography.json`）里的现有节点；`validate.py` 会为不在词表中的路径给出 warning 和最相近的候选。确实需要新词时，先让用户把词加到词表，再用新词打标签——不要为了过校验而硬套一个意思不对的旧词。
6. **难度用整数 1–5**，与后续组卷的难度配额对齐。
7. 同一批次内不要重复录入同一道题（题干+选项+答案相同）。

## 6. 示例

材料（节选）：

> 图1为某区域等高线地形图（单位：米），等高距50米。甲地北侧为一闭合等高线，乙地位于250米等高线上。
> （1）图中甲、乙两地的相对高度最可能是（ ）
> A. 150米　B. 250米　C. 350米　D. 450米

输出一行：

```json
{"schema_version":"1.0.0","client_ref":"q1","content":"读图1，完成下列要求。\n（1）图中甲、乙两地的相对高度最可能是（  ）","options":[{"label":"A","content":"150 米"},{"label":"B","content":"250 米"},{"label":"C","content":"350 米"},{"label":"D","content":"450 米"}],"answer":"B","analysis":"甲地海拔约 500 米，乙地海拔约 250 米，相对高度约 250 米。","difficulty":3,"question_type":"读图题","knowledge_points":[["地理工具与地理实践","地图","等高线地形图"]],"images":[{"file":"images/q1-contour.png","role":"地图","caption":"图1 某区域等高线地形图（单位：米）","order":1,"spatial_meta":{"scale":"1:50000","points":[{"label":"甲","pixel":{"x":0.28,"y":0.34}},{"label":"乙","pixel":{"x":0.62,"y":0.71}}]}}],"source":"skill导入","source_ref":"某区域等高线练习 第12题"}
```

完整三题样例见 `examples/example-questions.jsonl`（读图题 / 单选 / 材料分析各一）。

## 7. 校验

```sh
python validate.py geobank-某主题-20260101.jsonl
python validate.py geobank-某主题-20260101.jsonl --strict --check-files
python validate.py geobank-某主题-20260101.jsonl --json > report.json
```

- 默认模式 `import`，校验导入记录；`--mode record` 用于校验服务端完整记录。
- 知识点词表：脚本会尝试读取仓库内 `data/knowledge/geography.json`，命中即对每条题目的 `knowledge_points` 校验是否在词表中；用 `--knowledge-tree <路径>` 指定其他词表，`--no-knowledge` 关闭该项。
- `--check-files` 额外检查 `images[].file` 是否真实存在（生成图片文件后建议开启）。
- `--strict` 把 warning 当失败；`--json` 输出机器可读报告。
- 退出码：`0` 通过，`1` 有 error，`2` 参数或环境问题（如 schema 路径错、非 UTF-8 编码）。

常见错误与处理：

| 报错 | 处理 |
| --- | --- |
| `/difficulty 6 大于最大值 5` | 难度只能是 1–5 整数 |
| `/answer 'D' 不在选项 ['A','B','C'] 中` | 答案字母与选项不匹配，检查是否漏抄选项 |
| `/question_type '读图题' 缺少必填字段 'images'` | 判断题型错误，或图确实丢了 |
| `/options 选项字母重复` | 重新编号 A/B/C/D |
| `Additional properties are not allowed ('status' was unexpected)` | 删掉服务端字段 |
| `与 xxx 内容重复` | 同批次内重复录入，删除后者 |

## 8. 交付报告模板

```
已完成：<材料名> → <输出文件>（<N> 道题）
校验：0 error / <M> warning（命令：python validate.py <文件>）
题目分布：单选 x，多选 y，读图题 z …
图片：<k> 张已落盘到 images/；缺失 <j> 张（列出题目与图号）
待确认：<答案缺失的题号、无法识别的符号、疑似错字>
下一步：在 GeoBank Web 界面「导入 skill 输出文件」上传该 JSONL（有图片时一并上传 images/ 目录），导入后为 draft 状态，需审核后才会进入正式库。
```

**不要**在报告中声称已完成入库或审核——这两步只能由用户在 Web 端完成。
