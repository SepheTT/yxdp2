# 文档蒸馏 Source-Coverage + Table IR 完整改造计划

日期：2026-07-15
基线：`origin/main@34197451`
计划分支：`codex/document-distillation-source-coverage-table-ir`
交付方式：一个实现分支、一个完整开发周期、一次端到端真实文档验收、一次对抗性 Review

## 0. 决策摘要

### 0.1 要解决的真实问题

当前蒸馏失败不是单点 bug，也不是模型不够强。现场证据显示问题发生在四层之间：

1. **解析层**：新上传共识 `doc_9c35aec32cf5d0bf96f100c25b2f2f69` 的 run `distill-20260715-28ceeffc36` 实际走 `parse_strategy=fast`，`parse_sources=["pymupdf"]`，没有走 MinerU。
2. **结构层**：PDF 10 页、约 25,110 字已进入 `source_packet`，但 `structure_map` 只生成 6 个节点；正文编号短句被误当章节标题，页 1-2 大量正文被归为 `metadata`。
3. **表格层**：该文档的高价值内容主要在表 1-7；当前 `table_evidence_packet` 只有 `table_count=1`、`candidate_table_count=0`、`verified_table_count=0`、`table_structure_proven=false`。
4. **OCR adapter 边界层**：MinerU 即使识别出表格，当前 ocr-adapter 对外响应也只有 `md_results/layout_details/data_info/usage/request_id`，并会把 table HTML 通过 `_html_to_text` 拍平成普通文本；后端拿不到 cell/bbox/rowspan/colspan。
5. **发布/检索层**：此前抗癫痫不良反应指南 current KB doc 只绑定到 3 条心血管 knowledge_items；旧 collection 中有孕期条目但未成为 current projected KB，说明 source file -> run -> collection -> version -> KB doc 链路缺少可查询硬回指、coverage 回归门和验收。

因此，本计划不做“调 prompt”“补正则”“手工补 chunk”“只切 MinerU 开关”这类短期路径。目标是把文档蒸馏改成可靠的知识资产生产线。

### 0.2 本期唯一目标

让中文医学共识 PDF 能完成下面这条可审计主路径：

```text
上传 PDF
  -> 自动识别文档形态并选择/授权解析策略
  -> MinerU/table-first 解析生成统一 Document IR
  -> 正文块和表格都进入 source coverage ledger
  -> 强模型基于 Document IR 抽取段落知识和表格知识
  -> 人工审核候选知识 + 未覆盖来源单元
  -> 发布 current distilled version
  -> 同时投影自然语言 KB chunks 与结构化 table assets
  -> Chat/Default Agent/Skill 检索命中新版本并返回原文证据
```

### 0.3 核心决策

1. **Source coverage first**：原文页块、正文块、表格、表格行/单元格先进入覆盖账本；结构识别只做导航，不再作为蒸馏资格闸门。
2. **Table first-class**：表格不再压平成普通段落；必须有 canonical table model、表题、表头、行列、合并单元格、脚注、bbox、cell/row 级证据。
3. **OCR adapter contract 是地基**：MinerU 的 content_list/table_html/bbox/cell 信息必须先穿过 ocr-adapter 返回给后端；只返回压平 `md_results` 等同于没有表格结构。
4. **MinerU 是解析入口，不是蒸馏替代品**：MinerU 负责版式和表格识别；强模型负责医学语义抽取；程序负责证据、覆盖、版本和发布约束。
5. **强模型不能绕过 IR**：即使使用强模型，也必须消费 Document IR 或表格截图修复后的结构化结果，不能直接把 PDF 压成乱序文本后让模型“猜”。
6. **人工审核从候选审核扩展到覆盖审核**：用户不仅审核系统抽出来的候选，还要能看到哪些页、段、表、行没有被抽取或需要人工确认。
7. **发布不再只有自然语言 chunk**：发布产物包括 text chunks、structured table assets、source refs、doc/version/table metadata 和检索验收 trace。
8. **版本链路强绑定**：document、source_file、parse_run、distillation_run、collection、version、projected_kb_doc 必须有可查硬关系。当前发布/投影不是 title matching；真正要补的是 DB 回指、coverage_hash 落库、parse/distillation 身份分层和跨版本覆盖回归门。
9. **隐私授权前置可见**：UI 必须说明 fast parse 与 MinerU/table-first parse 的差异；未授权外部 OCR/MinerU 时可走本地 fast，但必须显示表格质量风险。

### 0.4 不再走的路

- 不再把 scope/structure 识别结果作为“全文有价值内容”的事实真相。
- 不再把表格当普通 page text 交给段落蒸馏。
- 不再让用户审核少量候选后误以为文档已经完整蒸馏。
- 不再允许“能发布”只代表每条已抽候选有证据，而不代表重要来源内容未漏。

## 1. 已核实现场事实

### 1.1 新上传联合用药共识

文档：

- `document_id=doc_9c35aec32cf5d0bf96f100c25b2f2f69`
- 标题：`【2024年2月发布】抗癫痫发作药物联合使用中国专家共识`
- `source_file_id=d2493fdb-ab37-4ab7-a21c-92473fefdd47`
- `file_sha256=f80c240a778137525dba1a3b7b8666d1bbcc7b3363ee86091c3cebbec861b7de`
- run：`distill-20260715-28ceeffc36`

运行状态：

- `stage=scope_pending`
- `unit_count=0`
- `parse_strategy=fast`
- `ocr_transmission_authorized=false`
- `parse_sources=["pymupdf"]`
- `total_pages=10`
- `packet_block_count=10`
- `page_anchor_coverage=1.0`
- `packet_to_parse_reconstruction_rate=1.0`

结构误判：

- `structure_map.nodes=6`
- `metadata` 节点覆盖页 1-2，约 4,694 字，其中含摘要、背景和联合用药目的。
- 可蒸馏节点只有 4 个，标题来自正文编号短句，例如 `1 种ASM 治疗无效；`、`3 种或以上的ASMs 治疗无效时...`。
- 真实标题如 `何时启动ASMs联合治疗`、`ASMs联合治疗方案选择`、`ASMs联合治疗的注意事项` 未成为稳定结构主轴。

表格失败：

- `table_evidence_packet.parser.name=pymupdf_find_tables`
- `table_count=1`
- `candidate_table_count=0`
- `verified_table_count=0`
- `blocked_table_count=1`
- `table_structure_proven=false`
- source text 中可见表 1、表 3、表 4、表 5、表 6、表 7 等高价值内容，但未形成可用结构化表格。

### 1.2 旧抗癫痫不良反应指南

当前 KB doc：

- `doc_id=distilled_kb_doc_c9fc75e3704c02e4ac74ae5cdabe2d48`
- 标题：`抗癫痫发作药物不良反应管理指南（2023）`
- current collection：`knowledge-scope-chat-pilot-20260711`
- `knowledge_items` 总数 3，全部 `approved`，全部投影，内容均为心血管不良反应。

另有旧 staging collection：

- `knowledge-v3b1b-5bdfa630e493af77feb685c9`
- 10 条 knowledge_items，其中 5 approved、5 pending。
- approved 中包含孕期原则、丙戊酸避免、血药浓度监测等内容。
- 该 collection 未成为当前 KB doc 投影来源。

结论：不能只修“审核更多条目”；必须修发布和版本绑定链。

### 1.3 OCR adapter 表格合同缺口

代码已核实：

- `ocr-adapter/app/backends/mineru_api.py` 会把 `enable_table=true`、`enable_formula=true` 发给 MinerU。
- `ocr-adapter/app/models/schemas.py` 的 `LayoutParsingResponse` 只有 `md_results`、`layout_details`、`data_info`、`usage`、`request_id`，没有 table/cell/bbox 字段。
- `ocr-adapter/app/backends/mineru_common.py` 对 table item 走 `_html_to_text(...)`，会把 `table_body/table_html/html` 拍平成文本。

结论：只授权 MinerU 或只在后端写 Table IR 不够。必须先改 ocr-adapter 对外合同，让 MinerU 的结构化表格原料穿过服务边界。

### 1.4 已核实的 MinerU-vlm 真实输出形态（云端探针 2026-07-15，脚本 `scripts/dev/mineru_bbox_probe.py`）

用真实共识 PDF 打了一次 mineru.net（`model_version=vlm`，`enable_table/formula=true`），实测返回 zip 含 14 个成员，Table IR 所需原料**全部存在**，但形态与"泛指 content_list/HTML"不同，Codex 必须对准以下确切结构，否则会抽空：

- **必须用 `*_content_list_v2.json`（不是 legacy `content_list.json`）**：v2 才把表格结构装进 `item.content` 对象。
- **7 张表全部被识别为 `type=table`**（对比 pymupdf 只有 1）。每个 table item：
  - `item.bbox`：表级 bbox（整数像素坐标）。
  - `item.content`（**dict，结构在这层，不在 item 顶层**）：
    - `content.html`：**完整 HTML 表格**（人工查看 raw zip/full.md 曾见 7 表共 80 个 `<tr>`、387 个 `<td>`；正式验收以更新后的探针 `table_html_tag_totals` 为准，二者来源不同，数字不要求相等）——rowspan/colspan 从这里 `<td colspan/rowspan>` 解析，**是 cell 矩阵的唯一权威来源**。
    - `content.table_caption`：表题。
    - `content.table_footnote`：脚注。
    - `content.image_source`：MinerU 裁好的**表格截图**（对应 zip 里 images/*.jpg）——直接用于 T8 人工比对/spot-check。
    - `content.table_nest_level` / `content.table_type`：嵌套层级/类型元数据。
  - 现有 ocr-adapter `mineru_common._first_str(item,"table_body","table_html","html")` 取的是 **item 顶层** html 键，而 v2 的 html 在 `item.content.html`——**现状连取都取不到、必然拍平成空表**，坐实 P0-1。
- **caption 关联可行**：表 1-7 的"表N"既在 `content.table_caption`，也作为相邻 `type=text` item 出现（探针实测 表1~表7 + Table1 全命中）。
- **bbox 充沛**：content_list 161、model.json 633、layout.json 1168 个 bbox 键；layout.json/model.json 无显式 cell/row/col JSON 结构（cell 矩阵**只在** `content.html`）。

结论：**Table IR 经 mineru_api/vlm 完全可行**，N1(a) bbox 死锁风险解除。但 T2A/T3/§2.4 必须对准 `content_list_v2 + content.html/table_caption/table_footnote/image_source`，而非 legacy content_list 或 item 顶层 table_html。

证据固化要求：该结论必须能由 `scripts/dev/mineru_bbox_probe.py` 重新生成的 sanitized report 支撑。报告需记录 `content_list_member`、`tables_with_nested_content`、`table_html_tag_totals`、`tables_with_image_source`、`tables_with_bbox`、`table_number_tokens_detected`，并在验收记录中保存 report hash/path；不能只依赖口头探针结果或 raw zip 人工印象。结构-only report 可作为验收产物提交到 `tasks/document-distillation-source-coverage-table-ir-acceptance/`，文件名建议 `mineru-bbox-probe-YYYY-MM-DD.json`，同目录保存 `SHA256SUMS`；raw zip 仍不得提交。

模型版本边界：§1.4 的形态来自 `model_version=vlm`。T2A/T3 默认钉死 `vlm` 路径；若 ops 使用 `pipeline` 或其它 model_version，必须重新跑探针并在 adapter normalizer 中增加显式兼容分支，不能假设输出结构相同。

## 2. 目标架构

### 2.1 新主线

```text
File
  -> Parse Orchestrator
  -> Document IR
      -> TextBlock IR
      -> TableAsset IR
      -> Figure/Formula placeholder
      -> SourceUnit index
  -> Coverage Ledger
  -> Paragraph Distillation
  -> Table Distillation
  -> Human Review
      -> Candidate Review
      -> Coverage Review
      -> Table Spot Check
  -> Distilled Version
  -> Projection
      -> KB text chunks
      -> structured table assets
      -> retrieval metadata
  -> Chat/Skill acceptance
```

### 2.2 Document IR

新增稳定中间表示，作为解析层和蒸馏层之间唯一输入。

最小实体：

- `DocumentParseRun`
  - `parse_run_id`
  - `document_id`
  - `source_file_id`
  - `source_file_sha256`
  - `parser_backend`
  - `parser_version`
  - `parse_strategy`
  - `status`
  - `metrics_json`
  - `artifact_hash`
- `DocumentBlock`
  - `block_id`
  - `parse_run_id`
  - `page_no`
  - `block_type`: `title | paragraph | list | table_caption | table_footnote | header | footer | table | figure | formula | unknown`
  - `text`
  - `bbox_json`
  - `reading_order`
  - `role_hint`
  - `source_hash`
- `DocumentTable`
  - `table_id`
  - `parse_run_id`
  - `caption`
  - `page_start`
  - `page_end`
  - `bbox_json`
  - `header_rows_json`
  - `footnotes_json`
  - `structure_status`
  - `table_hash`
- `DocumentTableCell`
  - `cell_id`
  - `table_id`
  - `row_index`
  - `column_index`
  - `row_span`
  - `column_span`
  - `is_header`
  - `header_path_json`
  - `text`
  - `bbox_json`
  - `cell_hash`
  - `evidence_locator_json`
- `SourceCoverageUnit`
  - `coverage_unit_id`
  - `parse_run_id`
  - `unit_type`: `block | table | table_row | table_cell | figure | formula`
  - `source_id`
  - `page_numbers_json`
  - `coverage_status`: `pending | extracted | no_eligible_knowledge | needs_human_review | parse_failed | excluded_with_reason`
  - `candidate_item_ids_json`
  - `reviewed_by`
  - `reviewed_at`
  - `reason`

实现可以用 DB tables 加 JSON artifact mirror。DB 承担查询和版本绑定，artifact 承担可审计快照。两者必须有 hash 对齐。

### 2.2A OCR adapter structured response contract

后端不能假设 MinerU 原始 zip 可见。ocr-adapter 必须对后端暴露结构化结果：

- 保留向后兼容的 `md_results`。
- 新增 `structured_content` 或等价字段，至少包含 page blocks、table blocks、HTML table、caption、bbox、cell span、page index、raw artifact refs。
- table HTML/content_list 不得只通过 `_html_to_text` 输出；可额外生成 text fallback，但结构字段必须保留。
- `mineru_api` 与 `mineru_selfhost` 两条 backend 都要满足同一响应合同。
- 响应必须保留 request_id、usage、data_info，且遵守现有上传大小、安全解压和 token 约束。
- ocr-adapter 改动需要单独测试和 release 包；未发布新 adapter 前，后端 Table IR 验收不得标记完成。

### 2.3 Parser Orchestrator

解析策略不是隐藏配置，而是显式产品能力：

- `fast_text`
  - 本地 PyMuPDF 文本层。
  - 适合纯文本、少表格 PDF。
- `mineru_table_first`
  - OCR adapter -> MinerU cloud/selfhost。
  - `enable_table=true`、`enable_formula=true`。
  - 依赖 ocr-adapter structured response contract；若 adapter 只返回压平文本，则必须 fail closed 到 `table_structure_unavailable`。
  - 适合表格密集、双栏、复杂版式 PDF。
- `hybrid_verify`
  - fast 与 MinerU 同时产出；按 page/block/table 对齐，形成差异报告。
  - 仅在开发验收或人工要求时使用，不默认双跑。

自动建议规则：

- PDF 页文本中出现 `表1/表 1/Table 1`、多列药物清单、密集短行、双栏特征、表格密集页时，建议 `mineru_table_first`。
- 若用户未授权外部 OCR/MinerU，允许继续 fast，但 UI 必须显示“表格结构可能不可用，发布前需处理覆盖阻断”。
- `ocr_transmission_authorized=false` 时不能静默走 MinerU。

### 2.4 Table IR

MinerU 输出中的表格结构（见 §1.4 实测形态：`content_list_v2` 的 `item.content.html`，非 legacy content_list、非 item 顶层 table_html）必须归一化成 canonical table：

- 保留 caption、page、bbox、footnotes。
- 解析 `rowspan/colspan`。
- 多级表头展开为 `header_path_json`。
- 跨页表按 caption、continuation marker、表头重复、页序进行拼接。
- 单元格空值必须区分：
  - 真空值；
  - 合并单元格继承；
  - 解析失败；
  - 表格版式占位。
- 每个 row 和 cell 都生成 deterministic hash。
- 每个 cell 必须有 page/bbox 或原文 text locator；无法定位则 `structure_status=needs_human_review`。

表格知识不得直接从压平文本抽取。强模型必须收到表格 JSON，而不是乱序 page text。

### 2.5 Coverage Ledger

coverage ledger 是发布闸门。

每个 source coverage unit 最终必须落入一个终态：

- `extracted`：已有候选知识覆盖。
- `no_eligible_knowledge`：人工或模型给出理由，且可审。
- `needs_human_review`：解析/结构/语义不确定，阻止发布。
- `parse_failed`：解析失败，阻止发布。
- `excluded_with_reason`：人工显式排除，需记录原因。

发布前 hard gate：

- 不允许存在 `pending`。
- 不允许存在未解释的正文 block。
- 不允许存在高价值表格 `structure_status != verified|accepted_by_human`。
- 不允许只因“没有候选”而认为覆盖完成。

**"高价值表格"定义（发布门与回归门共用，禁止 Codex 自行猜测）**：由 coverage 服务判定，满足任一即为高价值——(a) caption 或行列含药物名/剂量/给药方案/特殊人群/相互作用/证据等级等实体；(b) 该表已产出至少一条候选知识 item；(c) 人工显式标记为高价值。人工可对单表升级/降级并记录 reason。不满足者为低价值表：其 `structure_status` **不阻断**发布，但仍须在 coverage 账本中有终态。

**fast 路径假阳性表格解锁**：pymupdf `find_tables()` 存在假阳性（把带框正文/版式块误判为表）。此类被误判的 `DocumentTable` placeholder 必须允许人工在覆盖审核中标记 `excluded_with_reason=not_a_table` 清除阻断。"检测到表格但结构化失败"不得成为无法人工解除的死锁；低价值或假阳性表格不得让一份原本可发布的 fast 文档永久卡死。

### 2.6 蒸馏模型分工

强模型负责：

- 判断医学知识价值。
- 从段落中抽取原则、适用条件、禁忌、监测、特殊人群、处置建议。
- 从 Table IR 中抽取矩阵型知识。
- 合并同义项，避免重复。
- 给出 `source_record_id` 和 evidence refs。

强模型不负责：

- 猜测表格行列结构。
- 替代 OCR/layout/parser。
- 生成无法回到 cell/row/block 的证据。
- 决定发布覆盖是否完整。

### 2.7 发布与检索

发布产物至少两类：

1. **Text KB chunks**
   - 面向 RAG/Default Agent/Skill search。
   - 包含段落知识、表格行知识的自然语言投影。
   - 必须带 `document_id/version_id/parse_run_id/table_id/row_id/cell_ids/item_id`。
2. **Structured table assets**
   - 面向精确问答、过滤、后续 rule/skill 编译。
   - 保留 table matrix、row/column semantics、footnotes、evidence locators。

检索验收必须覆盖：

- 文档标题和别名。
- 表格 caption。
- 药物名/疾病名/特殊人群。
- 表格行列语义。
- 当前版本过滤。
- superseded 版本不可被默认检索。

## 3. 实现任务

### T0. 分支、基线与保护

1. 从 `origin/main@34197451` 创建 `codex/document-distillation-source-coverage-table-ir`。
2. 保留当前本地脏文件，不纳入本分支。
3. 增加计划引用到 closeout，不修改旧计划。
4. 记录现场文档 run IDs：
   - `distill-20260715-28ceeffc36`
   - `doc_9c35aec32cf5d0bf96f100c25b2f2f69`
   - `distilled_kb_doc_c9fc75e3704c02e4ac74ae5cdabe2d48`

### T1. DB schema 与 artifact contract

新增或迁移最小表结构：

- `document_parse_runs`
- `document_blocks`
- `document_tables`
- `document_table_cells`
- `document_coverage_units`
- `document_projection_assets` 或等价结构化 asset 表

要求：

1. 表结构在 `backend/app/core/database_pg.py` 用 SQLAlchemy `Table()` 定义，并通过 `init_pg_tables()` 里的幂等 `_migrations` 演进；不引入 Alembic。
2. 新表主键使用 `document_distillation_lifecycle_service.py` 里的 `_id` 家族或同等 deterministic 规则；与旧 JSON artifact 对齐的 `block_id/structure_node_id` 保持现有 `[:24]` 兼容。
3. hash 列统一使用 `canonical_hash` 风格的 `sha256:` 前缀；裸 `file_sha256` 只作为源文件既有字段保留。
4. 所有 artifact 写入现有 `document_distillation_pipeline.WORKBENCH_ROOT`；不误接 `settings.storage_root` 或 `external_artifact_root`。
5. 业务读写沿用 `app.core.database.execute/fetch_one/fetch_all` 与 `%s` 占位；不混入 ORM session 风格。
6. parse_run 与 document/source_file 强绑定。
7. distillation run 必须引用 parse_run；若新增 deterministic `parse_run_id`，必须明确它与现有随机 `distillation run_id` 的映射关系。
8. version 必须引用 collection、parse_run、scope_hash、coverage_hash、table_asset_hash。
9. projected KB doc 必须能反查 version、collection、parse_run 和 source file。
10. `kb_documents` 增加回指列或等价 sidecar mapping：`distilled_version_id`、`distilled_collection_id`、`distillation_run_id`、`parse_run_id`、`coverage_hash`、`projection_kind`。

测试：

- schema 创建幂等。
- source_file hash drift 失败。
- parse_run artifact hash drift 失败。
- version -> parse_run -> source_file -> projected_kb_doc 可反查。

### T2. Parser Orchestrator

新增 `document_parse_orchestrator_service.py`，统一管理 fast/MinerU/hybrid。

功能：

1. 根据用户选择和自动建议生成 parse plan。
2. 校验 OCR/MinerU 授权。
3. 调用 fast parser 或 OCR adapter。
4. 把 parser 原始输出保存为 artifact。
5. 生成 Document IR。
6. 写 DB tables。
7. 生成 parse quality report。

UI/API：

- upload/intake 返回 recommended parse strategy。
- preflight 页面展示 fast vs MinerU 差异和授权状态。
- 用户可显式选择 `mineru_table_first`。

验收：

- 未授权时不能调用外部 MinerU。
- 表格密集文档默认建议 MinerU。
- fast 失败不自动改用外部 OCR，除非用户授权。
- MinerU 失败时保留可读错误，不能伪装为 fast 成功。

### T2A. OCR adapter contract upgrade

修改 `ocr-adapter`，让 MinerU 表格结构能穿过微服务边界。

范围：

1. 扩展 `ocr-adapter/app/models/schemas.py::LayoutParsingResponse`，新增结构化内容字段；保持 `md_results` 向后兼容。
2. 修改 `ocr-adapter/app/backends/mineru_api.py` 与 `mineru_selfhost.py`，从 MinerU zip 的 **`content_list_v2.json`**（见 §1.4）保留：
   - `table` item 的 `content.html`（cell 矩阵权威源，**勿再用 item 顶层 `table_html`——v2 下取不到**）；
   - `content.table_caption` / `content.table_footnote` / `content.image_source` / `content.table_type`；
   - item `type`、`bbox`、page index；
   - raw artifact refs 或安全裁剪后的 raw payload。
3. 修改 `ocr-adapter/app/backends/mineru_common.py`：`_html_to_text` 只能作为 text fallback，不得成为 table 的唯一输出。
4. 为 adapter 新增 contract fixtures：
   - 单表；
   - 合并单元格；
   - 多级表头；
   - 跨页表；
   - 无 bbox 的 fail-soft 表。
5. 更新后端 OCR parser 对响应的读取逻辑；当 structured payload 缺失时，不得伪造 `table_structure_proven=true`。
6. adapter 改动必须能单独打包/发布；本计划验收需确认本地 stack 实际运行的是新 adapter。

验收：

- 真实或合成 MinerU 响应中的 table HTML/cell/bbox 能进入后端 artifact。
- 后端保存 `raw_ocr_structured_payload` 或等价 artifact hash。
- 老的只消费 `md_results` 的路径不崩。

### T3. MinerU output normalizer

新增 `document_mineru_ir_service.py`。

输入（对准 §1.4 实测形态）：

- ocr-adapter structured response（透传 `content_list_v2` 的 table `item.content`）。
- 每个 table item：`content.html`（cell 矩阵权威源）、`content.table_caption`、`content.table_footnote`、`content.image_source`、item `bbox`。
- page index/bbox。
- raw OCR artifact hash/ref。

输出：

- `DocumentBlock`
- `DocumentTable`
- `DocumentTableCell`

要求：

1. 支持 HTML table 的 `rowspan/colspan`。
2. 支持 Markdown table。
3. 支持跨页表拼接。
4. 支持 caption 与 footnote 绑定。
5. 支持 table body 只有文本流时进入 `needs_human_review`，不得 silent flatten。
6. 对同一 cell 生成稳定 locator。

测试 fixtures：

- 单页简单表。
- 多级表头表。
- 合并单元格表。
- 跨页表。
- 中文医学表格 caption + 注释。
- MinerU 无 bbox 或缺页码时 fail-soft 到 `needs_human_review`。

### T4. Fast parser 兼容 IR

现有 PyMuPDF fast parse 仍可用，但输出必须走同一 Document IR。

要求：

1. 页眉页脚候选进入 `header/footer`，不再整页继承成 `metadata`。
2. 表格样文本如果无法结构化，必须生成 `DocumentTable` placeholder 和 `coverage_unit=parse_failed|needs_human_review`。
3. 结构识别不再把正文编号句当强章节边界。
4. 真实章节标题只作为 `role_hint`，不是覆盖闸门。

验收：

- 新上传联合用药共识 fast parse 下也不能把页 1-2 全部排除。
- fast parse 不能声称 `table_structure_proven=true`。
- fast parse 若发现表格 caption 但无结构化 table，发布必须阻断；但该阻断必须可由人工在覆盖审核中以 `not_a_table`/`excluded_with_reason` 解除（防假阳性死锁，见 §2.5）。

### T5. Coverage Ledger 服务

新增 `document_source_coverage_service.py`。

功能：

1. 从 Document IR 生成 coverage units。
2. 把 table row/cell 纳入 coverage。
3. 在蒸馏后用 item source refs 回填 `extracted`。
4. 生成 coverage report。
5. 支持人工标注 `no_eligible_knowledge`、`excluded_with_reason`、`needs_human_review`。
6. 发布前校验 coverage completeness。
7. 写接口必须使用 `expected_coverage_state_hash` 乐观锁；多人/多 tab 批量标注时 hash 不匹配返回 409，避免覆盖彼此的人工决定。
8. 乐观锁 hash 与发布快照 hash 分口径：
   - `coverage_state_hash`：覆盖所有会被人工或程序写入的 live coverage 字段，包括 `coverage_status`、`reason`、`reviewed_by`、`reviewed_at`、`candidate_item_ids_json`、spot-check 决定和 value-tier override；每次覆盖写入后必须变化，供 `expected_coverage_state_hash`/409 使用。
   - `version.coverage_hash`：发布时冻结的 coverage snapshot hash，写入版本和 projected KB 审计链；不得拿旧 snapshot hash 当 live 乐观锁。

质量规则：

- 段落 block 至少 block 级 coverage。
- 表格至少 table row 级 coverage；高风险表格支持 cell 级 spot check。
- caption/footnote 不能丢。
- 表格 parse_failed 是发布阻断，不是 warning。

### T6. Scope/蒸馏输入改为 Document IR

修改 `backend/app/services/document_distillation_scope.py` 整个模块，并接线 `document_distillation_pipeline.py`：

1. `build_structure_artifacts`、`build_scope_contract`、`build_structure_units`、`build_coverage_ledger`、`verify_evidence_span`、`build_evidence_fragments` 都必须从 Document IR/coverage units 取数。
2. run 不再从 `source_packet` 直接构建 scope-first units。
3. run 必须绑定 parse_run。
4. unit 按 coverage units 组装：
   - paragraph unit
   - table unit
   - table row batch unit
   - footnote/context unit
5. LLM 输入包含：
   - source metadata
   - block/table ids
   - text or table JSON
   - expected output schema
   - evidence locator contract
6. LLM 输出必须指向 block/table/row/cell IDs。

边界：

- 现有文本证据契约已经存在：`block_id` + NFKC 子串校验 + 句级 `evidence_span_id`。本任务复用它，不从零重造文本证据系统。
- 真正新增的是表格等价契约：`table_id/row_id/cell_id` + page/bbox/text locator + cell/row 级 source ref。
- 继续生成兼容的 `structural_packet.json`、`structure_map.json`、`scope_contract.json`、`coverage_ledger.json` artifact mirror；若字段演进，必须提供兼容 adapter，不能让旧消费者读空。

Prompt 拆分：

- `document_distillation_extract_paragraph.md`
- `document_distillation_extract_table.md`
- `document_distillation_extract_table_row.md`
- `document_distillation_coverage_audit.md`

强模型配置：

- 默认可选更强模型作为 distiller。
- reviewer model 仍可选。
- 模型选择不绕过 evidence/coverage gate。

### T7. 表格知识 item schema

扩展 knowledge item 的 normalized payload/source refs，不破坏现有表结构。

新增 item 类型或 payload 类型：

- `table_fact`
- `drug_recommendation_matrix`
- `drug_adverse_reaction_matrix`
- `drug_interaction_matrix`
- `synergy_evidence_matrix`
- `population_specific_recommendation`

source refs 扩展：

```json
{
  "source_type": "document_table_cell|document_table_row|document_block",
  "parse_run_id": "...",
  "table_id": "...",
  "row_id": "...",
  "cell_ids": ["..."],
  "page_no": 5,
  "quote_text": "...",
  "bbox": [...]
}
```

要求：

1. 旧 source refs 继续兼容。
2. table refs 必须能回到 IR。
3. table item 可生成自然语言 projection，但结构化 payload 必须保留。

### T8. 人工审核 UI：候选 + 覆盖 + 表格

> **实现规格见独立设计 `tasks/document-distillation-t8-ui-design-2026-07-15.md`**（数据契约 / 表格查看器交互模型 / 覆盖审核批量处理 / 重跑 MinerU 入口 / 组件清单 / 开放问题）。下列 bullet 是纲要，细节以该设计为准。

修改文档详情页：

1. `概览` 增加 parse strategy、parser backend、table status、coverage status。
2. `内容审核` 保留候选审核，但候选详情支持 table refs。
3. 新增或扩展 `覆盖审核` 区域：
   - page/block/table 列表；
   - coverage 状态筛选；
   - 未覆盖 block/table row 可直接打开；
   - 可标注 no eligible / exclude / needs repair。
4. 表格查看器：
   - 显示 caption、页码、表格矩阵；
   - 高亮已抽取行/单元格；
   - 展示 pending/uncovered cells；
   - 支持 spot check 标记。
5. 发布按钮显示：
   - accepted item count；
   - uncovered block count；
   - table blocked count；
   - parse strategy；
   - current version drift。
6. API 合同必须覆盖读取与写入：
   - coverage units 查询与批量标注；
   - table list/detail/image；
   - spot-check 持久化；
   - publish readiness；
   - 从同一 source_file 新建 MinerU/table-first run。
7. 前端不得直接渲染 MinerU 原始 HTML；默认从结构化 cells 渲染，原始 HTML 只能 escaped 文本展示，除非另行实现严格 sanitizer。

验收：

- 用户能看见表 1-7 的结构状态。
- 用户能看见未覆盖表格行。
- 未处理 coverage 阻断时无法发布。

### T9. 发布编排、版本绑定与覆盖回归门

修改 `document_distillation_publish_service.py` 与 `document_distillation_skill_projection_service.py`：

1. 发布前调用 coverage completeness gate。
2. collection content hash 纳入 parse_run hash 和 coverage hash。
3. version 记录 parse_run_id、coverage_hash、table_asset_hash。
4. projected KB doc 记录 source version/collection/run/parse/source_file 关系，不靠标题推断，也不要求通过标题反查。
5. `kb_documents` 或 sidecar mapping 可按 `version_id/collection_id/parse_run_id` 查询 projected KB doc。
6. 建立跨版本 coverage regression gate：
   - 新 current 的 source unit 覆盖率不得明显低于旧 current；
   - 高价值表格数量、caption 覆盖、特殊人群/药物实体覆盖不得倒退；
   - 若确需接受覆盖倒退，必须管理员显式 override，并记录 reason、old/new coverage diff。
   - **基线口径（关键，否则这道门恰好防不住它要防的事故）**：旧 current 若是 legacy 版本（无 DB coverage units、标 `legacy_coverage_unproven`），source-unit 覆盖率不可比；回归门改用两代都存在的公共分母比较——**已批准知识 item 数 + 特殊人群/药物实体覆盖 + 高价值表格数**，三项任一明显倒退即触发。"3 条心血管顶掉孕期条目"正是 legacy 前驱场景，回归门必须在此能触发。
   - **首个 IR 版本无回归基线**：某文档第一次以 IR 管线发布时，前驱要么不存在、要么 legacy 不可比，此时回归门不阻断，但必须记录"无基线"并保存本版覆盖快照，供下一版比较。
7. collection/version 激活前做 drift 校验：
   - source_file hash；
   - parse artifact hash；
   - coverage_hash；
   - table_asset_hash。
8. 投影 text chunks：
   - paragraph claim chunks；
   - table row summary chunks；
   - table caption/index chunks；
   - high-value matrix chunks。
9. 投影 structured table assets：
   - table JSON；
   - row/cell refs；
   - item links。
10. default-agent/document chat context 写入 exact kb_doc_id/version_id。

硬要求：

- 旧 collection 不能误投到新 KB doc。
- title collision 不影响 intake UI、document context 或投影反查；但本任务不是“修一个不存在的标题投影逻辑”，而是补 DB 回指和回归门。
- superseded version 不被 default scope 检索。
- 新投影必须复用 `activate_version` 的 supersede 流程。
- 新投影到 `kb_documents.source_channel` 必须继续使用严格检索路径识别的 `distillation`，除非同一提交同步扩展 `search_kb_hybrid` 的 strict channel 判断和回归测试。

### T10. 检索与 Chat 验收

修改 search/tool runtime 的最小必要路径：

1. Default Agent 默认 KB scope 保持 all-readable formal，但 document context 必须优先 exact version/kb_doc_id。
2. 对 current document Chat，使用 exact current version/projected KB doc。
3. 蒸馏 KB doc 检索必须走严格路径：PG 二次核验 `is_searchable/current/source_channel='distillation'`，不得直接信任 Qdrant payload。
4. 表格相关 query 增加 table-aware candidates：
   - caption match；
   - row/column header match；
   - drug/entity match；
   - structured payload match。
5. RAG 返回仍必须回到 PG/IR evidence，不直接引用 Qdrant/MinerU 原始输出。
6. 增加回归测试：如果 projected distilled doc 使用非 `distillation` source_channel，测试必须失败或 strict path 必须同步覆盖该 channel。

验收问题：

- `孕期服用抗癫痫药的核心原则`
- `抗癫痫药联合用药什么时候启动`
- `全面性癫痫添加治疗可选哪些药`
- `哪些抗癫痫药可能加重 JME 或失神发作`
- `拉考沙胺常见不良反应是什么`
- `添加丙戊酸对原有 ASM 血药浓度有什么影响`
- `癫痫合并心律失常时应避免哪些 ASM`

每个问题必须返回 current version、来源表/段、页码和 evidence refs。

### T11. 当前问题文档真实验收

用 `【2024年2月发布】抗癫痫发作药物联合使用中国专家共识.pdf` 作为真实开发验收，不把原文提交进 repo。

验收必须新建 run，不能在旧 run 上翻转授权。解析策略默认使用新实现的 `mineru_table_first` 强制全页走 OCR adapter 并进入 Document IR；不能用选择性 `vlm_ocr`，因为该 PDF 文本层充足，选择性 OCR 会跳过全部页面。`force_vlm_ocr` 只有在 T2A 已把 structured payload 读取接入旧 OCR parser 路径后，才可作为兼容入口。

Phase A 已知能力边界：`MINERU_SELFHOST_AB_ENABLED=false` 的默认 selfhost 路径只能得到不可信分页，`mineru_table_first` 必须 fail-closed；T11 云端验收通过不能被表述为院内 selfhost 已验收。院内部署要解除该限制，必须先用真实 selfhost `content_list` 样例完成 A/B 页码校准、打开可信分页并重跑同一验收集。

T11 前置覆盖探针：同一次真实 MinerU 响应的 flat page text 与 structured fragments 必须先跑 source/structure 分歧率探针。覆盖证明只能消费完整、有序 fragment/cell，跨 fragment 必须保留源文本中的真实分隔，禁止退回无边界 substring。报告至少记录非空页数、完全覆盖页数、unmatched 页/segment 数和算法版本；若存在 unmatched source text，必须停止 T11，先增加显式 normalizer 兼容或把差异落为 `unmapped_source_text + needs_human_review`，不得通过放宽匹配静默丢弃。

验收目标：

1. `mineru_table_first` 解析成功，且 adapter structured payload artifact 存在。
2. 表 1-7 以 caption 可见。
3. 表格 rows/cells 数量非零。
4. `table_structure_proven` 或人工 accepted 状态覆盖主要表格。
5. 页 1-2 不再被整体排除为 metadata。
6. coverage ledger 无 unexplained pending。
7. 候选知识至少覆盖：
   - 何时启动联合治疗；
   - 何时继续单药；
   - 难治性癫痫早期联合；
   - 联合用药作用机制互补；
   - 多药失败后的减药/调整原则；
   - 特殊人群：妊娠/育龄妇女、老年患者；
   - 表 1 作用机制分类；
   - 表 3 综合征用药推荐；
   - 表 4 协同组合与证据等级；
   - 表 5 不良反应；
   - 表 6 共病选择/避免；
   - 表 7 药代相互作用。
8. 发布后 Default Agent 和文档 Chat 能命中上述知识。

### T12. 回归与迁移

1. 旧 run 只读可见，不自动升级为完整 coverage。
2. 旧 current versions 继续可查，但标注 `legacy_coverage_unproven`。
3. 对旧蒸馏 KB 不做自动重写；管理员可选择从 source file 重跑。
4. 现有 review/repair/remediation API 保持兼容。
5. 显式回归这些直接读取 run JSON artifact 的隐藏消费者：
   - `document_distillation_repair_service.py`
   - `document_distillation_followup_service.py`
   - `document_grounded_chat_service.py`
   - `document_semantic_retrieval_spike.py`
   - legacy `multi_unit_v1`/scope progress/status 路径
6. 普通 KB 上传、Skill KB、case review、Chart-QC 不回归。

## 4. 测试门

### 4.1 后端单元测试

- ocr-adapter MinerU response contract 保留 table HTML/cell/bbox。
- MinerU content list -> Document IR。
- HTML table -> canonical table with rowspan/colspan。
- Markdown table -> canonical table。
- 跨页表拼接。
- caption/footnote 绑定。
- fast parser table placeholder。
- metadata/header/footer 识别不吞正文。
- coverage unit 生成和终态校验。
- coverage 写入 stale `expected_coverage_state_hash` 返回 409，fresh hash 写入成功且 hash 变化。
- table source refs 回查。
- publish gate 拒绝 pending/uncovered/parse_failed。
- publish gate 拒绝 coverage regression，除非显式 admin override。
- version -> parse_run -> collection -> kb_doc 反查。
- title collision 不影响 document context mapping。
- projected distilled doc 使用非 strict channel 时测试失败。

### 4.2 后端集成测试

- synthetic Chinese medical consensus fixture：
  - 双栏；
  - 页眉页脚；
  - 表格；
  - 跨页表；
  - 脚注；
  - 正文编号列表。
- fast parse 路径产生 coverage 阻断。
- MinerU fixture 路径产生 verified/accepted table assets。
- distillation run 从 IR 产生 paragraph/table candidates。
- publish 后生成 text chunks + structured assets。
- search_skill_kb 返回 table-derived knowledge。
- default-agent document context 不回落标题匹配。
- `document_grounded_chat_service` 与 repair/followup/spike 读取新旧 artifact 都不退化为空。
- rerun parse 与既有 intake/redistill 语义不重复；若新增端点，测试覆盖旧 run 只读、新 run 独立、未发布不 supersede current。

### 4.3 前端测试

- intake 显示 parse strategy 和授权状态。
- 表格密集文档显示 MinerU 推荐。
- 未授权时提示 fast 风险。
- coverage tab 展示 pending/uncovered/table blocked。
- 表格 viewer 展示 rows/cells 和已抽取状态。
- publish disabled reason 准确。
- 文档版本页显示 current projection 和 structured assets 状态。

### 4.4 真实运行验收

使用本地 DB 和本地 stack：

```bash
scripts/dev/status-local-stack.sh
```

上传真实共识 PDF，执行：

1. 新建 run，以 `mineru_table_first` 执行全页 MinerU/table-first parse。`force_vlm_ocr` 只是旧 OCR parser 策略名，只有在 T2A 已把后端 structured payload 读取接入该路径时才可作为兼容入口；T11 正式验收默认不使用它。
2. coverage review。
3. table spot check。
4. strong model distillation。
5. human review。
6. publish current version。
7. publish Skill KB projection。
8. Chat/Default Agent acceptance queries。

验收报告只提交：

- IDs；
- counts；
- hashes；
- coverage status；
- table captions；
- sanitized MinerU probe report path + sha256；
- query/result trace；
- 不提交版权原文、向量、完整表格文本或本地隐私路径。

## 5. 明确不做

- 不做短期手工补 chunk。
- 不把强模型直接读 PDF 作为正式生产路径。
- 不绕过 MinerU/IR/coverage 直接发布模型输出。
- 不在本期做大规模 benchmark、blind holdout 或多角色评测协议。
- 不重做整个 Skill 平台。
- 不把表格知识直接晋升为可自动临床规则；本期仍是 evidence-grounded KB/Chat 使用。
- 不自动迁移所有旧蒸馏文档。

## 6. Hard Stops

出现任一情况必须停止合并：

- MinerU 输出被压平成普通 page text 后进入蒸馏。
- ocr-adapter 只返回压平 `md_results`，没有 structured table payload。
- 表格 caption 可见但没有 table asset，也没有 coverage 阻断。
- 页/块/表/行 coverage 存在 pending 仍可发布。
- LLM item 无法回到 block/table/row/cell evidence。
- 用户未授权外部 OCR/MinerU 时实际调用外部服务。
- 旧 collection 可在没有 version/collection/run 硬回指和 coverage gate 的情况下投影到新 KB doc。
- 新版本 coverage 明显倒退仍可无理由顶掉旧 current。
- document context 仍靠 title-only 映射 KB doc，而不是 exact kb_doc_id/version_id 或可审计 mapping。
- superseded version 默认可被 Default Agent 检索。
- 蒸馏投影使用非 `distillation` source_channel 却没有同步严格检索路径。
- `document_grounded_chat_service`、repair、followup、spike 任一隐藏消费者因新 IR artifact 退化。
- 表格行列错位却显示 `table_structure_proven=true`。
- 强模型生成无法审计的表格知识。
- 真实 MinerU 探针结论没有 sanitized report/hash 可复现。
- 真实 MinerU flat/structured 分歧率探针仍有 unmatched source text，却通过 substring 或擦除 fragment/cell 边界强行判定覆盖。
- 前端把 MinerU 原始 HTML 作为可执行 HTML 注入页面。
- 覆盖审核批量写入没有 `coverage_state_hash` 乐观锁。

## 7. 开发顺序

推荐顺序：

1. T1 schema + artifact contract。
2. T2A ocr-adapter structured contract。
3. T2 parser orchestrator。
4. T3 MinerU normalizer。
5. T4 fast parser IR compatibility。
6. T5 coverage ledger。
7. T6 IR-based distillation。
8. T7 table knowledge schema。
9. T8 UI coverage/table review。
10. T9 publish/projection binding。
11. T10 retrieval/chat acceptance。
12. T12 legacy compatibility。
13. T11 real document acceptance。

不要先改 prompt。prompt 只能在 IR 和 coverage contract 稳定后改。

## 8. 最小完成定义

本计划完成时，必须能用新上传的《抗癫痫发作药物联合使用中国专家共识》证明：

1. 系统能解释为什么选择 MinerU/table-first。
2. ocr-adapter 实际向后端返回 structured table payload，而不是只返回压平 `md_results`。
3. 表 1-7 不再丢失或压平成不可审段落。
4. 用户能在 UI 中看到表格结构和覆盖状态。
5. 发布前所有正文/表格 source units 都有终态。
6. 发布后的 KB 不是几个零散 chunk，而是文档版本 + text chunks + structured table assets。
7. Default Agent 能回答表格和段落来源的问题，并引用 current version 证据。
8. 旧 3 条心血管 KB 的问题不会以同样方式复发。
