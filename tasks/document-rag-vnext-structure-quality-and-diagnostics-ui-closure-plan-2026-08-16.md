# Document RAG vNext 结构质量与诊断 UI 闭环开发计划

> 状态：`Development Ready`。Claude Opus 聚焦评审已完成 closure，结论为“可进入开发”；未经用户再次确认，不进入开发。
>
> 当前分支：`main`
>
> 当前基线：`HEAD == origin/main == 5384fd73be5b28b3799af652437e91552f2bc097`，ahead/behind=`0/0`
>
> 本计划只定义下一轮实现与验收，不修改生产代码、数据库、索引、运行服务、Git 分支或发布状态。

## 1. 总体判断

当前系统已经具备 vNext 的核心骨架：Document IR v3、Structure Annotation v1、Retrieval Projection v3、child ranking、semantic parent runtime hydration、exact evidence scope、双预算和统一 gateway 都真实存在并在运行。

用户看到的“零碎切片”不等于父子结构没有实现。当前问题由三个独立但必须协同闭环的缺口造成：

1. **解析质量缺口**：MinerU 的单个 item 可能把双栏、跨页或 bbox 外文字合并为一个字符串；现有严格 source-boundary receipt 会正确拒绝污染块，但拒绝后会造成真实小节缺失。
2. **结构标注缺口**：长文本块开头的可靠编号标题会被 180 字长度上限整体跳过；浮动表格又按物理位置继承当前章节，导致错误 parent/section path。
3. **产品可见性缺口**：普通“查看解析内容”只展示扁平 Document IR；管理员“索引诊断”只展示 `chunk_text`。当前 UI 看不到结构树、child/parent 关系、排除原因、dual text 和真实 parent expansion。

因此本轮目标不是重写 RAG，也不是把所有切片机械合并，而是在现有 vNext 架构上闭合“可信解析片段 → 正确结构 → 正确投影 → 可观察 UI → 真实查询验收”。

## 2. 已验证的当前事实

### 2.1 真实验收文档与活动身份

主要验收对象：`质子泵抑制剂临床应用指导原则(2020年版).pdf`

- `file_id=45205544-80a0-47dc-8f65-55775bebe730`
- `doc_id=764d7b6d-7b1f-4e19-aa65-c31e640a1925`
- `active_parse_run_id=prun_5ee64367e6c1984ee7c3b9aeb71492b4`
- `active_structure_annotation_id=dsa_1c5621aee9f96223d31fa3bccd48f4c7`
- `active_retrieval_projection_id=drp_c9f3bdd55fe42bb3d3718db35fd737bd`
- parser=`mineru_table_first`
- IR=`document_ir/v3`
- annotation=`document_structure_annotation/v1` + `document_structure_rules/v4`
- projection=`document_retrieval_projection/v3`

这些 ID 只作为当前取证锚点，不得硬编码进生产代码或长期测试；实现验收应按文件 hash/标题发现当前活动身份。

当前 artifact 统计：

- 137 个 source unit；111 resolved，26 unresolved，resolved coverage 约 81.0%。
- 151 个 child、65 个 semantic parent；139 个 child 有 parent，12 个为 flat。
- projection 中 43 个 source unit 为 `excluded_with_reason`。

原 vNext Gate 2 要求：已标 resolved 的 wrong parent=0；支持的结构样本 resolved coverage≥90%；两个验收文档目标 100%。当前文档不满足该门槛。

### 2.2 已复现的解析与结构故障

#### A. `1.2.1` 被 MinerU 跨栏合并后整体排除

- IR block：`dblock_f73d7724c9b5e4a46fd2ac4f`
- PDF 第 2 页左栏 bbox：`[102,370,477,449]`
- parser 文本包含 bbox 之外的右栏续文。
- source-boundary receipt：`unresolved/source_pdf_bbox_text_mismatch`
- similarity=`0.857143`，length ratio=`1.333333`
- annotation 无 section node，projection 为 `excluded_with_reason`，生成 0 个 child。
- 真实查询 `1.2.1` 时，top candidate 偏移到 `1.2.2`。

#### B. `1.2.3` 被跨页/跨区域合并后整体排除

- IR block：`dblock_4f78a8f354e5897b90a8654e`
- PDF 第 2 页右栏 bbox：`[505,370,882,449]`
- receipt similarity=`0.669492`，length ratio=`1.987342`
- annotation unresolved，projection 排除。

#### C. `1.1.3` 被错误挂到 `1.1.2.4`

`1.1.3 特殊情况下的药物合理使用` 与正文在一个长 block 中。当前 `document_structure_annotation_service._deterministic_heading()` 在编号解析前先执行 `len(value)>180 -> None`，因此可靠的 `1.1.3` 前缀被忽略，后续正文继续继承 `1.1.2.4`。

#### D. 表 1-1 错误继承 `1.2.2`

“不同质子泵抑制剂口服剂的适应证”在版面上是后置浮动表格，但正文 `1.1.1` 明确通过“见表 1-1”引用它。当前结构单元只按物理 page/order 排序，表格继承当时的 current section，最终错误落入 `1.2.2 老年患者`。

### 2.3 当前 fail-closed 是正确的，不能放宽

`document_mineru_ir_service.pdf_bbox_text_alignment_receipt()` 当前用原 PDF native words 与 MinerU bbox 对齐，只有归一化字母数字完全一致才签发 `verified`。这能阻止跨栏污染文字变成可引用 evidence。

本轮不得通过以下方式“提高覆盖率”：

- 降低 similarity 或 length ratio 阈值；
- 把 unresolved block 直接恢复为可检索 child；
- 用 parser 字符串覆盖原 PDF source identity；
- 将 parent context 当成 evidence；
- 在活动 artifact 上原地改字节或状态。

### 2.4 父子结构与多层查询当前已经存在

当前 projection 遵循原 vNext 决策：

- child 是唯一被 FTS/vector 排名并可引用的 evidence 单位；
- semantic parent 是关系，不是第三份索引；
- child 保存 `semantic_parent_id` 与 `child_order_in_parent`；
- gateway 命中 child 后按 exact `(doc,parse,projection,parent)` hydrate 有序 siblings；
- parent expansion 有最多 4 个 parent 和 context token budget；
- parent context 明确 `context_is_evidence=false`。

真实查询 `1.1.5 关注药物相互作用包括哪些内容？` 已看到一个命中 child 与同 parent 的两个 ordered siblings，证明该架构已运行。UI 目前没有把它呈现出来。

### 2.5 当前 UI 把三个层次混在一起

- `document_parsed_content_service._canonical_items()` 把所有 Document IR block 映射为扁平 `{kind:text,text,page}`。
- `DocumentParsedContentDrawer` 每项只显示页码、类型和文本。
- 因此页码、页眉、页脚等 raw parser 单元会在“解析内容”中出现；这不代表它们进入 active retrieval projection。
- 管理员 `KbPreviewDrawer` 调用 `/kb/documents/{doc_id}/chunks`，后端只返回 `chunk_order/page_no/chunk_text`。
- 当前 UI 无法回答：某段是否 resolved、属于哪个 section、是否被排除、child 属于哪个 parent、search text 与 evidence text 有何区别、一次真实查询为何扩展哪些 siblings。

## 3. 本轮唯一目标与完成条件

### 3.1 目标

在不削弱 evidence fail-closed、ACL、活动版本一致性和 child-only evidence invariant 的前提下，让当前 vNext 对双栏/跨页指南中的可证明文本形成更完整且正确的结构投影，并让用户/管理员看懂“原始解析、结构关系、实际检索切片和运行时父级扩展”的差异。

### 3.2 完成条件

同时满足以下条件才算本轮完成：

1. PPI 文档中 `1.2.1`、`1.2.3` 的可证明原文形成 exact source-aligned fragments，并能被准确检索；无法唯一对齐的剩余文字继续 unresolved/excluded。
2. `1.1.3` 不再归属于 `1.1.2.4`；真实验收集中 resolved wrong parent=0。
3. 表 1-1 不再因物理位置错误继承 `1.2.2`；其归属来自唯一明确的表号引用，歧义时 fail closed。
4. PPI 的 structure-bearing resolved coverage≥90%。分母固定为最终 IR 中 `_source_boundary_required()==True` 的非噪声 block fragment 加每个 table unit；分子是其中 unit annotation `resolution_status=resolved` 的单元。本轮列出的四个已知故障点为 100% 正确或明确 unresolved，不得错挂。
5. `1.1.5` 的 child ranking + parent expansion 保持工作，parent context 仍不可作证据。
6. 咽喉反流专家共识的双栏污染回归保持关闭：5.7 污染串不得重新进入 active child；6/6.3 结构和 exact query 不退化。
7. 用户在“查看解析内容”中可切换原始解析与结构视图；管理员在“索引诊断”中可查看 active projection、child/parent、排除原因、dual text，并可显式运行一次有范围的检索预览。
8. local artifact、PostgreSQL、Qdrant 对新 active projection 的 child ID、双 hash、parent relation、source ref 全量一致，mismatch=0。
9. 相关后端、API、前端测试与两份真实 PDF 验收通过；前端 production build 通过。

## 4. 范围边界

### 4.1 Now

- MinerU native-text PDF 的双栏/跨页 source-aligned fragment repair。
- parse fact 版本身份更新，确保新算法不会复用旧 parse artifact。
- 长文本块编号标题识别和父前缀结构修正。
- 基于明确表号引用的浮动表格归属。
- structure ruleset 版本更新和新 annotation/projection rebuild。
- 用户结构视图与管理员 retrieval diagnostics UI/API。
- 两份真实 PDF 的 targeted rebuild、查询和浏览器验收。

### 4.2 Later

- 120 条人工 gold 和统计性 recall/precision/latency ablation。它仍是正式 release-quality 量化门，不是本轮根因修复的前置开发门。
- 对所有文档类型的大规模 reset rehearsal。若未来执行全量历史清理、不可逆 reset 或正式多用户发布，再单独执行。
- scanned PDF 的 OCR 几何级 source fragment repair；当前无 native text 时继续 unresolved。
- 图形/流程图的人审、复杂跨页表格拼接和通用版面理解模型。
- 多文档 exhaustive 能力。

### 4.3 Not needed

- 重写 unified retrieval gateway、LinearRAG、RRF、reranker 或 embedding 模型。
- 改变 child 384、parent 1800、overlap 48、candidate 36/model 12 等已冻结预算。
- 新建独立向量库或第三份 parent 索引。
- 放宽 source receipt、evidence quote、ACL 或 complete receipt guard。
- 为这两个故障启动新的全域架构 review。

## 5. 不可破坏的系统不变量

1. **Evidence child 唯一性**：只有 exact evidence child 能成为引用依据；parent 只提供上下文。
2. **Source identity**：每个可检索 fragment 必须能重放到 source file hash + page + bbox/word span + evidence text hash。
3. **Fail closed**：映射非唯一、顺序冲突、跨栏污染、无 native text、hash drift 均 unresolved/excluded。
4. **Immutable generations**：parse/annotation/projection 均新建版本；不原地修改 active artifact。
5. **Pair activation**：只有 local/PG/Qdrant exact parity 验证完成后，才原子激活 `(parse_run_id, projection_id)`。
6. **ACL before data**：结构视图沿用 file readable ACL；管理员 diagnostics 和 preview 必须验证持久化 admin actor。
7. **No internal leakage**：API 不返回 write token、storage path、lease token、secret、任意服务器路径。
8. **Backward compatibility**：现有 parsed-content raw API 和调用者保持可用；新增视图为 additive contract。

## 6. 设计决策

### D1. 不降低阈值，增加 deterministic source fragment repair

#### 输入

- 原 MinerU item text、declared page/bbox/item id/order；
- source PDF SHA-256；
- PyMuPDF native words（page、word bbox、block/line/word order）；
- 已冻结的 parser/IR builder revision。

#### 算法

1. 把 native words 归并为行，并基于页面水平区间与稳定 gutter 形成 reading regions；区域内按 top-to-bottom，区域间按 left-to-right，页面按 page number 排序。region 推断策略、最大相邻 region/page 搜索窗口必须是具名、版本化常量并进入 receipt。
2. 以 MinerU declared page/bbox 为起点，只在有界相邻区域与下一页连续区域中寻找 parser text 的单调 source alignment。
3. alignment 必须覆盖 parser 归一化字母数字的全部字符，并能拆成一个或多个各自连续的 native word spans；不允许跳过无法解释的 source/parser 字符。
4. alignment 必须唯一。出现多个等价候选、逆序跨栏、非连续拼接或需要模糊接受时，整个未证明部分保持 unresolved。
5. 对每个唯一 span 生成独立 IR fragment：自己的 page、bbox、page order、text、hash、source ref 和 boundary receipt；不能把跨页文字继续铸成单页 identity。
6. 每页必须在 fragment repair 后，对该页全部 block fragments 和 table anchors 统一按 `(region_ordinal, bbox_top, bbox_left, unit_kind_tiebreaker, parser_order, fragment_index, stable_id)` 排序，再压成从 1 开始且唯一的 `page_order_index`。fragment 不得直接复用原 `(page_idx,item_id)` 的 `page_item_order_map` anchor；跨页 fragment 必须使用目标页自己的 region/order。排序策略名与版本进入 fragment identity 和 receipt。
7. per-fragment receipt 的 `status` 只允许现有 `verified|unresolved|not_applicable`。成功拆出的每个 source-proven fragment 都是 `verified`；拆分事实放在独立的 `repair_kind=column_split|page_continuation|column_and_page_split`、`fragment_index`、`fragment_count` 字段。第 10 节的 split 仅为 artifact 级统计，不是新的 receipt 状态。
8. child 的 `char_start/char_end` 永远相对 fragment 自己的 `evidence_text`；source ref 另外保存原 parser item id 与 exact native word span，禁止使用相对原污染 item 的 offset 作 evidence reload。
9. fragment ID 由 source file hash、parser item id、fragment index、page、bbox/word span、text hash、reading-order revision 和 builder revision 决定，确保 deterministic replay。
10. header/footer/page number 仍是 raw-not-applicable，不进入 retrieval projection；figure/table 继续走原专用通道。fragment 化后仍要按 fragment text key 排除与 table caption 重复的 parser text，避免 caption 重新混入 prose。

#### 安全性质

- 本算法的目标是把“一个污染 item 中可证明的连续源片段”拆出来，而不是信任整个 parser 字符串。
- 如果 1.2.1/1.2.3 可按原 PDF 连续阅读顺序唯一分解，则输出多 fragment；如果不能，则保持 excluded。
- 咽喉反流文档 5.7 的逆序跨栏/跨页污染不得因为该 repair 被接受。

#### 版本身份

当前 `PDF_BBOX_TEXT_ALIGNMENT_VERSION` 不参与 `parse_fact_identity_hash`，若只修改算法会错误复用旧 parse fact。本轮必须同时：

- `PDF_BBOX_TEXT_ALIGNMENT_VERSION: v1 -> v2`；
- `PARSER_CONTRACT_VERSION: kb_parser/v2 -> kb_parser/v3`，让现有 `parse_input_identity_hash` 与 `parse_fact_identity_hash` 自然产生新 parse fact；
- 在 IR artifact/receipt 中记录 source alignment contract 与 verifier engine；
- loader/replay 验证 builder version，不允许同 parse identity 下出现不同 IR bytes。

本轮只改 `PARSER_CONTRACT_VERSION` 与 `PDF_BBOX_TEXT_ALIGNMENT_VERSION`；`RETRIEVAL_PROJECTION_SCHEMA_VERSION` 必须继续保持 v2，vNext projection 继续使用独立的 `VNEXT_RETRIEVAL_PROJECTION_SCHEMA_VERSION=v3`。同步修正 `document_ingest_contract.py` 中已经过期的“v3 尚未实现”注释，但不把 v2 常量指向 v3。本轮不新造第四层 identity，也不把 projection policy 塞回 parse identity。

旧 `kb_parser/v2` parse fact 与其 exact active projection 允许继续只读服务；部署新代码不会自动重解析全部文档。只有显式 `ensure/reparse` 请求在新 identity 下构建 v3 parse fact，本轮主动重建范围仍限两份验收文档。

### D2. 编号标题解析先于通用长度限制

`_deterministic_heading()` 改为两段：

1. 先在文本开头解析可信编号前缀和短 heading label span；支持 `1.1.3 标题 + 正文` 位于同一 block。`_deterministic_heading()` 必须返回独立 `label_span`，section node `label/path_json/section_path_json` 只使用该 span，不得把同 block 的整段正文写进 section path/search context。
2. 仅对无可靠编号的 parser/bracket heading 使用通用长度限制。

约束：

- 保留当前“最长编号前缀”规则，禁止把 `3.1共识意见` 回溯为 3。
- 保留单级无分隔年份保护，`2020年` 不能误当 top-level heading。
- numbered child 的父编号必须等于 `numbering.rsplit('.',1)[0]`；当前 v4 已有该规则，本轮只保留并补长块/fragment 回归，不重写已闭合逻辑。
- 一个长 block 建立 section boundary 后，证据仍是原 fragment，不人为把 heading 文本复制成独立 evidence。
- `STRUCTURE_RULESET_VERSION: v4 -> v5`，触发新 annotation/projection identity。

### D3. 浮动表格由明确 reference owner 归属

1. 从 table caption 提取标准化 key，例如 `表1-1`，保留原 caption 作为 evidence。标准化复用当前 table fragment 的 caption-key 语义：NFKC、去空白、全角/半角与连接号归一，不另造第二套 caption normalizer。
2. 在已 resolved prose source units 中寻找明确 reference token，例如 `见表1-1`/`表1-1显示`。
3. builder 改为确定性的两遍：第一遍只建立 prose/list section nodes 与 unit annotations；第二遍按 caption key 解析 table reference owner，不能在当前单遍 `current_section` 状态上临场打补丁。
4. 所有 reference 都落在同一 resolved section 时，将该 section 记为 `reference_owner_section_id`，并把关系 provenance 标记为 `deterministic_table_reference/v1`。
5. table unit annotation 字段冻结如下：唯一 owner 命中时，`section_node_id=reference_owner_section_id`、`section_path_json=owner.path_json`、`list_group_node_id=NULL`、`semantic_group_node_id=NULL`、`resolution_status=resolved`、`structure_source_kind=deterministic_table_reference/v1`。projection 继续用现有 `group_key=table:{table_id}` 创建表格自己的 semantic parent，绝不使用 owner section 作为 prose parent。
6. reference 跨多个 section、caption key 不唯一或没有明确 reference 时，不继承物理当前位置的 current section：上述四个 relation id/path 字段均为空，`resolution_status=unresolved`、reason=`table_reference_ambiguous|table_reference_missing`，projection 仍可按 table-local evidence contract 检索表格，但不得声称章节归属。
7. 表格 row/caption/footnote 仍形成自己的 table parent，不与 prose siblings 混成 semantic parent。
8. `search_text` 只有在唯一 owner 命中时才包含可信 owner section path，并始终包含 caption；`evidence_text` 仍只含 exact table caption/row/footnote。

### D4. 普通用户看到“结构视图”，管理员看到“投影视图”

#### 普通用户：`查看解析内容`

保留当前入口，drawer 内新增两个 tab：

- **结构视图（有 active annotation 时默认）**
  - 按 section/list/table hierarchy 展示；
  - section 显示编号、标题、页范围、child 数和 `resolved/unresolved/partial`；
  - 展开后按 source order 显示原文 fragments；
  - 表格显示 caption、reference owner、matrix 状态；
  - unresolved 单独归入“未确认结构”，显示用户可理解的原因，不把它伪装成普通正文。
- **原始解析**
  - 保留当前 page/kind/raw block 展示；
  - 明确提示“这是解析器输出，不等于实际检索切片”；
  - header/footer/page number 仍可见，但标记为“不进入检索”。

普通用户不显示内部 hash/write token/storage path。

#### 管理员：`索引诊断（管理员）`

扩展当前 `KbPreviewDrawer` 为四个 tab：

1. **概览**：active parse/annotation/projection schema 与安全短 ID、resolved/unresolved/excluded、child/parent 数、三方状态。
2. **检索切片**：每个 child 显示 section path、page/source locator、parent id/order、window、evidence text、折叠的 search context。
3. **排除项**：source unit、排除原因、boundary receipt 摘要；不返回服务器路径。
4. **检索预览**：管理员手动输入 query 后才执行；展示 provider/fallback、top children、分数/排名、expanded parents、included/omitted sibling、truncation 和 `parent context is not evidence`。

加载 drawer 不自动运行 embedding/检索，避免额外成本。

### D5. 新 API 使用活动版本快照，不读任意 artifact 路径

保留：

- `GET /api/v1/library/files/{file_id}/parsed-content`：现有 raw contract 不变。

新增：

- `GET /api/v1/library/files/{file_id}/document-structure`
  - 权限：现有 file readable ACL；
  - 排序与分页：tree node 固定按 `(start_unit_order,structure_node_id)`，unit 固定按 `(unit_order,source_unit_id)`；`limit` 默认 50、最小 1、最大 100；
  - 输出白名单：`source_document_id,parse_run_id,annotation_id,projection_id,schema_versions,document_ir_hash,annotation_hash,projection_hash,metrics,nodes,units,unresolved,next_cursor`；node/unit 只含 display id、kind、label/numbering、parent id、path、eligibility/resolution、page/order range、child counts、safe source locator/text preview；
  - cursor 绑定 doc/parse/annotation/projection/hash，活动版本变化返回 409。
- `GET /api/v1/kb/documents/{doc_id}/retrieval-diagnostics`
  - 权限：admin；
  - query：`view=summary|children|parents|excluded`、cursor、`limit`（默认 50、最大 100）、section/node filters；children 固定按 projection `chunk_order/chunk_id`，parents 按首次 child order/parent id，excluded 按 source unit order/id；
  - 输出白名单：安全短 identity/schema/hash、counts/status、child 的 chunk kind/order/page/locator/section path/parent id/order/window/evidence text/search text/hash，parent 的 included child ids/order/token estimate，excluded 的 unit kind/id/order/reason；
  - 输出仅来自同一活动快照和验证后的 repository artifacts。
- `POST /api/v1/kb/documents/{doc_id}/retrieval-diagnostics/preview`
  - 权限：admin；body 仅含 query 与有界显示参数；
  - 调用现有 gateway `AuthorizationContext(kind="admin_diagnostic")`，scope 固定为该 doc；
  - 先复用 document dual-layer 当前的共享 query embedding helper/timeout contract，只计算一次 embedding；将 `query_vector` 与非空 `query_embedding_status` 作为 authoritative embedding 传给 gateway，禁止 gateway/LinearRAG 再做第二次 embedding；embedding 失败时显式 lexical-only status；
  - gateway 参数固定为 `intent=semantic,candidate_budget=36,context_token_budget=3200`，deadline 使用 gateway 现有 3.5s 上限；本接口不调用回答模型，模型可见 12 条上限不适用于只读诊断展示但 UI 默认只展开前 12 条。

新增一个只读 assembler service（建议 `document_retrieval_diagnostics_service.py`），职责是：

- 在同一 DB snapshot 冻结 active doc/parse/annotation/projection；
- 通过现有 repository loader 验证 IR/annotation/projection hash；
- 组装分页 DTO；
- 对 PG live rows 做 exact pair/tier 检查；
- 不自行实现搜索、不绕过 gateway、不直接信任客户端 ID。

API 层把 `admin_diagnostic_forbidden` 固定映射为 HTTP 403；not found、version drift、artifact validation failure 分别沿用 404、409、409，不返回部分 DTO。

### D6. 重建和激活沿用 canonical ingest

1. 代码/测试通过后，对验收文档发起 canonical `reparse`，因 `kb_parser/v3` 产生新 parse fact。
2. 新 IR 构建后用 rules v5 生成 annotation，再生成 projection v3。
3. local/PG/Qdrant staging 完成全量 parity 后执行现有 pair activation。
4. 激活前旧 pair 继续服务；失败时不改变旧 active pointer。
5. 回滚只使用现有 exact pair rollback，不直接 UPDATE pointer/status。

## 7. 计划修改清单

### 7.1 后端生产文件

预计修改：

- `backend/app/services/document_ingest_contract.py`
  - parser contract v3、rules v5 常量与 identity 测试。
- `backend/app/services/document_mineru_ir_service.py`
  - reading regions、唯一 source alignment、fragment emission、receipt v2。
- `backend/app/services/canonical_ingest_service.py`
  - 仅接入版本化 builder 输出和 ledger metadata；不重写状态机。
- `backend/app/services/document_structure_annotation_service.py`
  - 长块编号标题、严格父前缀、table reference owner。
- `backend/app/services/document_retrieval_projection_service.py`
  - 消费新的 fragment/table owner annotation；不改变 child/parent预算。
- `backend/app/services/document_parsed_content_service.py`
  - 复用活动 artifact loader，提供用户结构 DTO assembler。
- 新增 `backend/app/services/document_retrieval_diagnostics_service.py`
  - 管理员只读 diagnostics DTO 与 gateway preview adapter。
- `backend/app/api/v1/library.py`
  - 用户结构视图 route。
- `backend/app/api/v1/kb.py`
  - 管理员 diagnostics/preview routes；现有 chunks route 兼容保留。

只有实际编译/调用链证明需要时才修改 database schema；当前设计不需要新表或新服务。

### 7.2 前端生产文件

- `frontend/src/components/library/DocumentParsedContentDrawer.tsx`
  - raw/structure tabs、tree、unresolved 与非检索提示。
- `frontend/src/components/library/FileDetailPanel.tsx`
  - 保持现有入口和 admin gate，只调整说明文案/传参。
- `frontend/src/components/kb/KbPreviewDrawer.tsx`
  - 概览/children/excluded/query preview。
- `frontend/src/lib/api.ts`
  - additive typed API contracts。

若组件复杂度超出现有文件可读性，可新增同目录的 `DocumentStructureTree.tsx`、`KbRetrievalDiagnostics.tsx`；不引入新的 UI 框架。

### 7.3 测试文件

优先扩展现有测试，必要时新增：

- `backend/tests/unit/test_document_mineru_ir_service.py`
- `backend/tests/unit/test_document_rag_vnext_builders.py`
- `backend/tests/unit/test_canonical_ingest_v3.py`
- `backend/tests/unit/test_document_parsed_content_service.py`
- `backend/tests/unit/test_document_retrieval_diagnostics_service.py`
- API ACL/version drift tests。
- 对应 frontend component/API tests。

测试 fixture 在运行时生成最小双栏/跨页 PDF，不把受版权保护的完整真实 PDF 提交到仓库。

## 8. 分阶段实施与 Gate

### Phase 0 — Characterization，只读

1. 把 PPI 页 2 与咽喉反流页 9–10 的 native words、MinerU items、现有 receipts 导出为临时测试输入。
2. 冻结 1.2.1、1.2.3、1.1.3、表1-1、5.7、6/6.3 的 expected source/structure sets。
3. 证明 repair 搜索窗口上限、唯一性判定和 column order 对两个正例、一个污染反例可区分；把最终窗口、region/order 策略冻结为具名常量与 receipt 字段，不留到 Phase 1 调参。

**Gate 0：** 若正例与污染反例不能被 deterministic 条件区分，停止开发并回到设计讨论；不得用阈值调参硬过。

### Phase 1 — Source fragment repair 与 parse identity

1. 实现 reading regions 与 source alignment 纯函数。
2. 实现多 fragment IR 输出、receipt v2、稳定 ID/hash。
3. bump parser contract v3，并验证旧 parse 不被 ensure 错误复用。
4. 对 no-native-text、ambiguity、inverse-order、hash drift fail closed。

**Gate 1：** synthetic 双栏/跨页 exact mapping 100%；污染/歧义/扫描件误接受=0；deterministic replay bytes 相同。

### Phase 2 — Structure rules v5 与 table owner

1. 编号前缀解析移到通用长度限制之前。
2. 加 parent-prefix 与 span conflict 回归。
3. 加 table key/reference owner 关联，去掉无证据的 nearest-section 继承。
4. bump rules v5，验证 annotation/projection identity 变化。

**Gate 2：** 冻结故障集中 wrong parent=0；1.1.3、表1-1 正确；不确定结构保持 unresolved。

### Phase 3 — Projection 与 canonical staging/activation 回归

1. 新 fragments 生成 child、dual text、source offsets 和 parent membership。
2. 表格保持 table-local parent，可信 owner 只进入 search context/section relation。
3. stage local/PG/Qdrant，执行 exact parity verifier。
4. 复核 lifecycle、pair activation、rollback、fencing。

**Gate 3：** eligible units 全部 returned 或 excluded-with-reason；silent loss=0；三方 mismatch=0；parent 不可引用。canonical ingest 必须在 activation 前调用现有 `_verify_three_way_v3`；操作验收另运行只读 `scripts/document_ir_index_consistency.py`，不得以手工抽样替代全量 identity/hash/parent/source-ref parity。

### Phase 4 — 用户结构视图

1. additive structure API、活动版本 cursor 和 ACL。
2. raw/structure tabs、tree、unresolved 和“非检索原始项”提示。
3. 大文档分页/懒加载；不一次返回完整 evidence body。

**Gate 4：** member 只能看可读文件；活动版本切换 409；raw 与 structure 状态不混淆；桌面/移动 drawer 可用。

### Phase 5 — 管理员投影诊断与查询预览

1. diagnostics assembler 与分页 API。
2. admin-only summary/child/parent/excluded UI。
3. query preview 通过 gateway admin scope，展示真实 trace 和 parent expansion。

**Gate 5：** member 403；admin preview scope 只含目标 doc；展示结果与 gateway bundle identity 一致；加载页面零隐式模型/embedding调用。

### Phase 6 — 两份真实 PDF 验收

在用户授权开发后才执行真实 rebuild/activation：

1. PPI 文档 canonical reparse→annotation→projection→activate。
2. 咽喉反流文档同样重建作为多栏污染回归。
3. 运行第 9 节查询与 browser 验收。
4. 仅在全门通过后报告可提交状态；提交、合并、部署仍需各自授权。

**Gate 6：** 第 3.2 节全部完成条件满足。真实验收脚本输出通过/失败明细；任一 correctness、evidence、ACL、parity 条件失败时，实施者不得宣布完成。若新 pair 已激活，立即使用 Phase 3 记录的上一 exact pair 执行 fenced rollback，再报告失败证据并停止。

## 9. 测试与真实验收矩阵

### 9.1 纯函数/单元测试

- 单栏 exact bbox：保持一个 verified fragment。
- 双栏同 item 的连续阅读文本：拆成两个 exact fragments。
- 跨页连续文本：拆成不同 page/source refs。
- 同一原 item 的多个 fragments 在各自目标页获得唯一且按 region geometry 重排的 `page_order_index`，不得共享旧 anchor。
- repaired fragment receipt status 仍为 `verified`；split/page continuation 只出现在 `repair_kind` 和统计中。
- 双栏逆序/交叉污染：unresolved，不生成 child。
- 多个同文候选：ambiguous/unresolved。
- 无 native text/scanned PDF：unresolved。
- parser text 与 source 多/少一个有效字符：unresolved。
- fragment ID/hash deterministic；source hash 或 builder revision 变化则 identity 变化。
- window 的 `char_start/char_end` 相对 fragment evidence text，native word span 能独立 replay；跨 fragment offset 混用必须拒绝。
- 长 `1.1.3 标题+正文` 正确建立 heading。
- `3.1共识意见` 不回溯；`2020年` 不误判。
- 子编号父前缀冲突 unresolved，祖先不能签 complete。
- 表1-1 单一 reference owner；同 section 多次 reference 仍唯一；跨 section 歧义 unresolved；无 reference 不继承 nearest section。
- fragment 化后与 table caption 同文的 parser text 仍被去重，不重新生成 prose child。

### 9.2 Canonical ingest/状态机回归

- parser v2 artifact 不被 v3 ensure 复用。
- rules v4 annotation 不被 v5 request 复用。
- staging failure 不改变 active pair。
- verified→active、old active→superseded、exact rollback 保持现有 trigger/fencing contract。
- local/PG/Qdrant child identity、search/evidence hash、parent、source ref/count parity。

### 9.3 API/ACL/分页测试

- readable member 可读结构 DTO，不可读 doc 404/403 按现有语义 fail closed。
- admin diagnostics 可用，member 拒绝。
- cursor 对 doc/parse/annotation/projection/hash 全绑定；任一漂移 409。
- mixed/stale artifact 不返回部分结果。
- response 不含 storage path/write token/lease token。
- preview 强制 admin、exact doc scope、bounded query；无 query 不调用 gateway。

### 9.4 前端测试

- active annotation 时默认结构视图；无 annotation 时降级 raw 并说明原因。
- raw header/footer 显示“不进入检索”。
- structure tree 展开、unresolved、table owner、parent children 顺序。
- diagnostics child 展示 evidence/search 分工，parent 明示 non-evidence。
- query preview 的 loading/error/limitation/fallback/truncation。
- role gate 与 stale response protection。
- desktop、窄屏、200% zoom 无关键内容溢出。

### 9.5 真实 PPI 查询

- `1.2.1 肝、肾功能减退患者应用质子泵抑制剂的原则是什么？`
  - top evidence 必须来自 1.2.1 exact fragment，不得以 1.2.2 替代。
- `1.2.3 儿童患者如何应用质子泵抑制剂？`
  - exact subsection 可检索；跨页 source ref 正确。
- `1.1.3 特殊情况下的药物合理使用包括什么？`
  - section path 不含 1.1.2.4。
- `表1-1列出了哪些口服质子泵抑制剂适应证？`
  - 命中 exact table units；结构 owner 为 1.1.1 的明确 reference，证据仍来自 table slots/caption。
- `1.1.5 关注药物相互作用包括哪些内容？`
  - child 命中后展开 ordered siblings；parent `context_is_evidence=false`。

### 9.6 真实咽喉反流回归

- `共识意见5.7是什么？`
  - 不得返回跨栏/跨页拼接污染 evidence；无法证明时明确 limitation。
- `共识意见6.3是什么？`
  - top1 为 6.3，不是 6.3.6；title、parse、projection、source ref 精确。
- `请列出6治疗章节的全部内容`
  - 只有 exhaustive receipt complete 才能声称全部；partial 必须保持 partial。

## 10. 可观测性与运行验收输出

每次 v3 parse/annotation/projection 构建记录：

- source alignment：`verified_fragment_count`、`repaired_item_count`、`unresolved_item_count`、reason 分布、按 `repair_kind` 统计的跨栏/跨页 fragment 数；`split` 不作为 receipt status；
- structure：`structure_bearing_denominator`、`structure_resolved_numerator`、coverage ratio、resolved/unresolved、wrong-parent acceptance set、table owner resolved/ambiguous/missing；其中 denominator/numerator 严格使用第 3.2 节定义；
- projection：returned/excluded-with-reason、child/parent/flat、oversized windows；
- parity：local/PG/Qdrant counts 与 mismatch 类型；
- activation：old/new exact pair 与 fenced receipt。

管理员 UI 只展示安全摘要；完整内部 ledger 留在现有审计层，不新建日志系统。

## 11. 风险与回滚

| 风险 | 触发 | 预防/处置 |
|---|---|---|
| repair 把污染文本误当连续原文 | 模糊/非唯一映射 | exact full coverage + unique monotonic alignment；否则 unresolved |
| column inference 对复杂版式错误 | 无稳定 gutter/多候选 | 不输出 repaired fragment；保留原排除状态 |
| parser version bump 导致重建范围扩大 | 新 ensure 发现旧 identity | 开发验收只主动重建两份文档；正式批量策略另议 |
| table reference 误归属 | 同表号跨 section | 不选最近项，标 ambiguous/table-local |
| UI 读取到混合版本 | 请求期间 active pointer 变化 | snapshot identity + hash loader + cursor 409 |
| diagnostics 绕过 ACL/gateway | 直接低层查询/搜索 | assembler 只读验证 artifact；preview 只经 admin_diagnostic gateway |
| 新 projection 故障 | staging/parity/activation 失败 | 旧 active pair 不动；通过 exact rollback 恢复 |

回滚不删除新 generation：停止激活或回滚到上一 exact pair，保留失败 ledger 用于诊断。历史数据清理不属于本计划。

## 12. 成本与停止条件

### 12.1 评审成本策略

- 本计划只进行一次 Claude Opus 聚焦评审链；每轮仅复核上轮 P0/P1 与修订 diff。
- 不重复执行全域代码/运行栈/数据库终审。
- 若 Claude 认为必须扩大为全域 review，先说明新增目标、预计成本和必要性，向用户单独申请。

### 12.2 开发停止条件

- 任一 Gate 不通过即停止在该 Phase，不越过失败门继续堆 UI 或上线。
- 连续三次算法调整不能改善“正例 exact repair + 污染反例拒绝”指标，停止调参，回到设计讨论。
- Gate 6 通过后停止；不顺带做 120 gold、全量 reset、正式部署或额外 RAG 重构。

## 13. 开发授权边界

本计划经 Claude 评审达到 `Development Ready` 后，仍需用户明确确认才可进入开发。

用户确认前禁止：

- 修改本计划之外的生产文件；
- 重建两份真实文档或写数据库/Qdrant；
- 重启服务；
- commit、push、PR、merge、deploy；
- 清理任何 tracked/untracked 文件或历史数据。

用户确认后按 Phase 0→6 顺序实施；提交、合并与部署仍在开发完成验收后单独确认。

## 14. Claude 评审记录

- 评审方式：低成本聚焦评审，不做全域终审、不运行测试、不读取数据库、不启动子代理。
- 首轮结论：发现 2 个 P0（fragment 页内顺序、receipt status）与 4 个 P1（table relation 字段、preview embedding 路径、coverage 分母、版本常量边界）。
- 修订结果：上述 P0/P1 全部写入 D1/D3/D5、Gate 和测试矩阵；同时关闭 heading label、两遍 table association、分页、caption 去重、403、source offset、mixed-version、三方 verifier、DTO 白名单和 rollback trigger 等返工点。
- closure-only 复核：逐项 `已关闭`，无剩余 P0/P1。
- 最终 Verdict：`可进入开发`。
