# 教材目录与知识点词表

GeoBank 用**两棵树**解决"课件按教材存放、题目按知识点组卷"：

| 树 | 文件 | 回答的问题 | 谁引用 |
| --- | --- | --- | --- |
| 教材目录树 | `data/curriculum/<版本>/<册次>.json` | 这节课/这个课件在**哪本教材的哪个单元哪一节** | 课件、导学案、试题卷（按教学进度组卷） |
| 知识点词表 | `data/knowledge/geography.json` | 这道题考的是**哪个知识点** | 题目 `knowledge_points`、按知识点组卷 |

两棵树通过 `knowledge_codes` 建立映射：教材目录的每个单元/节标注它对应的知识点，所以"讲到鲁教版必修一第二单元第一节"就能自动带出"地球上的大气/大气的受热过程"这组考点。

## 一、code 规则（稳定不可变）

```
册次：lujiao-gz-bx1          鲁教版 · 高中 · 必修第一册
单元：lujiao-gz-bx1-u1       第一单元
节：  lujiao-gz-bx1-u1s1     第一节
活动：lujiao-gz-bx1-u1a1     单元活动
知识点：nature.atmos.heating 自然地理 / 地球上的大气 / 大气的受热过程
```

- 册次代码由 `版本 + 学段 + 册次` 拼成：`lujiao` / `renjiao` / `xiangjiao` / `zhongtu` / `zhonghua-ditu`，学段 `gz`（高中）/ `cz`（初中），册次 `bx1` `bx2` `xx1` `xx2` `xx3`（初中用 `q7s`/`q7x`/`q8s`/`q8x`）。
- **code 一旦发布就不改**：改名只改 `name`，否则题目标签、课件挂载会全部失联。必须改时，改完同步迁移引用方并升 `schema_version`。
- 知识点 code 用点分层级，必须与父节点前缀一致（`tools/catalog.py validate` 会检查）。

## 二、数据从哪来

`data/curriculum` 的每一册都必须写清 `source`：

```json
"source": {
  "platform": "国家中小学智慧教育平台",
  "resource_id": "8fdae729-505e-47b2-b351-fc9bb3bd02a4",
  "resource_url": "https://basic.smartedu.cn/tchMaterial/detail?...",
  "fetched_at": "2026-11-29",
  "method": "toc-page-images",
  "toc_pages": [6, 7],
  "platform_node_count": 20,
  "verified": true
}
```

`platform_node_count` 是平台 `ebook_mapping` 里的章节节点数（单元+节+活动的总数）。`tools/catalog.py validate` 会把它和实际条目数对比，**不一致就报错**——这是防止转录漏项的关键闸门。

## 三、新增一册的操作流程

```sh
# 1. 看平台上有哪些册次、拿到 resource id
python tools/fetch_catalog.py list --subject 地理 --phase 高中 --version 人教版

# 2. 抓目录页图片（默认落在 data/.cache/toc/<book_id>/，不入库）
python tools/fetch_catalog.py toc --book-id <resource_id> --pages 3

# 3. 用视觉逐页读目录页图片，按单元/节转录
#    目录通常在正文首页之前 1–2 页；先看 p00N 是否是「目录」

# 4. 复制 data/curriculum/lujiao/gaozhong-bixiu-1.json 改 name/code/page，
#    把每节挂上 knowledge_codes（必须是词表叶子节点）

# 5. 校验：节点数、code 前缀、知识点引用
python tools/catalog.py validate
python tools/catalog.py tree --volume renjiao-gz-bx1 --with-knowledge
```

## 四、复核清单（为什么 `verified` 重要）

转录自教材目录页时逐条核对：

1. 单元标题含"第X单元"前缀，节标题含"第X节"前缀，活动写"单元活动 xxx"。
2. 页码是**教材印刷页码**，不是 PDF 页序号（本项目 `source.toc_pages` 才记 PDF 页）。
3. 单元内 `order` 连续、不重复；活动排在节之后。
4. 平台节点数 = 单元数 + 节数 + 活动数，否则说明漏了某个"单元活动"或"问题研究"。
5. 知识点挂到**叶子**（`nature.atmos.heating`），不要挂到 `nature.atmos`，否则按知识点统计会失真。

## 五、当前进度

已完成（`verified: true`，节点数与平台一致）：

| 版本 | 册次 | 节点数 |
| --- | --- | --- |
| 鲁教版 高中 | 必修 第一册 | 20 |
| 鲁教版 高中 | 必修 第二册 | 21 |
| 鲁教版 高中 | 选择性必修1 自然地理基础 | 22 |
| 鲁教版 高中 | 选择性必修2 区域发展 | 19 |
| 鲁教版 高中 | 选择性必修3 资源、环境与国家安全 | 12 |
| 人教版 高中 | 必修 第一册 | 29 |
| 人教版 高中 | 必修 第二册 | 24 |
| 人教版 高中 | 选择性必修1 自然地理基础 | 23 |
| 人教版 高中 | 选择性必修2 区域发展 | 19 |
| 人教版 高中 | 选择性必修3 资源、环境与国家安全 | 22 |

节点数口径：**单元 + 节 + 活动**。人教版把"问题研究"记为 `kind: project`，鲁教版把"单元活动"记为 `kind: activity`；两版的**附录**（词汇表、地图图例）不计入，平台也不计。

知识点词表只做**高中**（初中区域地理考点未细分）。平台上有、尚未录入：湘教版/中图版/中图中华地图版（高中各 5 册）、各版本初中地理。按第三节流程，每册 2 页目录图 + 一次 `validate` 即可。

## 六、平台接口备忘（2026-11 实测）

| 用途 | 地址 |
| --- | --- |
| 教材清单版本号 | `https://s-file-1.ykt.cbern.com.cn/zxx/ndrs/resources/tch_material/version/data_version.json` |
| 教材元数据分片 | `data_version.json` 的 `urls` 字段（part_100..103.json，共 33MB，本地缓存于 `data/.cache/`） |
| 单册详情 | `https://s-file-1.ykt.cbern.com.cn/zxx/ndrv2/resources/tch_material/details/<book_id>.json` |
| 章节映射 | 详情 `ti_items` 中 `ti_file_flag=ebook_mapping` 的 txt，含 `front_page` 与节点 `page_number` |
| 页面图片 | 详情 `ti_items` 中 `ti_file_flag=image` 的目录 + `/<页码>.jpg` |

注意：`ti_storages` 给的是 `*-ndr-private.ykt.cbern.com.cn` 内网域名，直接访问返回 401/403，去掉 `-private` 才是公开 CDN（`tools/fetch_catalog.py` 已自动处理）。平台**不提供**章节标题的结构化接口，标题只能从目录页图片转录；`chapter_tree` / `chapter_paths` 字段目前均为空。
