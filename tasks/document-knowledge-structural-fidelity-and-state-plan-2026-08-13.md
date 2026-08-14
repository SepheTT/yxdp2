# 文档知识结构保真、问答门禁与资料库状态统一开发计划

> 状态：`DEVELOPMENT IN PROGRESS — 已获授权；Claude 首轮代码审查 CHANGES REQUIRED 项正在闭环`
> 日期：2026-08-13
> 最后修订：2026-08-14
> 当前分支：`codex/document-knowledge-structural-fidelity`
> 代码基线：`f2f917ce`（`HEAD == main == origin/main`）
> 计划目标：在现有 canonical ingest / Document IR v2 / 双层 RAG 基础上，补齐流程图、复杂表格、状态语义和解析内容入口；不重做已经完成的统一入库架构

## 0. 结论先行

本次只解决一个问题：

> 用户看到“问答可用”时，系统必须明确说明哪些文档内容可以被可靠问答；正文、复杂表格和流程图必须回到同一活动 `parse_run` 的结构化事实，不能把存在文本切片误当成结构理解完成，也不能把“原文可问答”误写成“整理已完成”。

目标链路：

```text
源文件
  → canonical parse run
  → Document IR（正文 + 完整表格矩阵 + 图像资产 + 流程图节点/边）
  → 可重建检索投影
  → 按问题类型选择正文 / 表格矩阵 / 流程图图结构
  → answerability + 确定性证据校验
  → 有充分依据才回答，否则明确说明未结构化或证据不足
```

资料库对每个有文件读取权限的角色只提供一个内容入口：`查看解析内容`。`资料库索引切片`降为管理员的`索引诊断`，不再与用户内容入口平级。

---

## 1. 原始问题与根因

### 1.1 四个表面问题

1. `咽喉反流性疾病诊断与治疗专家共识.pdf` 第 9 页的诊疗流程图没有成为可查询的节点、分支和路径。
2. `质子泵抑制剂临床应用指导原则(2020年版).pdf` 第 2 页的矩阵表虽然识别出单元格，但普通行文本投影会省略空白格，无法安全回答负向、缺失或全矩阵比较问题。
3. 用户进入“开始文档整理”后不创建目标、不保存结果就退出，资料库仍显示“文档知识 可用”并出现“问答”，容易被理解成已经完成整理。
4. 文件详情同时出现“查看资料库索引切片”和“查看原文切片”，要求用户理解内部投影差异。

### 1.2 同一个根因

当前产品把四个不同事实压在“文档知识可用/切片”上：

- 源文件是否完成解析；
- 当前活动检索投影是否可读取；
- 特定结构类型是否可信（表格、流程图）；
- 用户是否真正创建、审核或发布过整理结果。

`parse_status=success`、`index_status=success`、`is_searchable=true`只能证明存在可检索投影，不能证明视觉关系被理解，也不能证明整理完成。

### 1.3 现场证据（2026-08-13，只读）

| 文档 | 活动 parse run | 当前 IR | 结构事实 |
|---|---|---|---|
| 咽喉反流性疾病诊断与治疗专家共识 | `prun_c5a243d1f54e792695d74e82cd3a4dd6` | 522 blocks / 1 table / 18 cells | 第 9 页流程图只成为 `block_kind=figure` 的文本块；IR 没有 figures/nodes/edges，图片资产也未进入 canonical artifact |
| 质子泵抑制剂临床应用指导原则(2020年版) | `prun_9a494d0ff718ea446c3619f14554a314` | 128 blocks / 9 tables / 240 cells | 第 2 页三张表已结构化，但检索行渲染跳过空单元格，矩阵完整性没有进入问答契约 |

两份文档目前均为：

```text
parse_status=success
index_status=success
is_searchable=true
availability_state=ready
ingest_warning_codes=[]
```

两份文档都有 active `distilled_documents` shell，但 `distilled_document_versions=0`。所以“原文可问答”成立，“已整理/已发布”不成立。

运行环境前置风险：`scripts/dev/status-local-stack.sh` 当前报告 `producer_worker_code_commit_mismatch`。开发和真实验收前必须重启到同一代码回执；不能在版本不一致的进程上收集通过证据。

### 1.4 已有能力，不重复建设

以下能力当前代码已经存在，本计划只复用：

- canonical ingest、不可变 parse run、Document IR v2；
- `kb_chunks` / PostgreSQL retrieval / Qdrant 同一活动投影与一致 chunk ID；
- 正文、表题、表格行、表注按 `page_no → page_order_index → unit_index` 排序；
- 表格 cell、rowspan/colspan、header path、caption、footnote；
- source-only 文档问答与已审核知识双层 RAG；
- answerability 模型门禁和证据版本锚定；
- AnyDoc 非 PDF parser adapter；
- LangExtract / current 两种 grounded extraction engine、`GroundedFactSet` 与确定性 verifier。

本计划不重复旧的“统一入库、重建 PG/Qdrant、引入 AnyDoc/LangExtract”工程。

---

## 2. 唯一目标、完成条件与停止条件

### 2.1 唯一目标

让资料库中文档的**能力状态、可见解析内容和问答行为**忠实反映同一活动 Document IR：

- 正文问题可由正文证据回答；
- 表格问题必须读取完整矩阵；
- 流程图问题必须读取已验证的节点/边；
- 未形成可信结构时拒绝结构性结论，而不是拿附近文字猜；
- 整理状态只由真实 target/version 生命周期决定。

### 2.2 必须同时满足的完成条件

1. **唯一事实源**：正文、表格、图片/流程图均固定到同一个 `source_document_id + parse_run_id + document_ir_hash`。
2. **流程图一等结构**：第 9 页流程图具有稳定 `figure_id/node_id/edge_id`、节点文本、条件标签、方向、页码、bbox、资产 hash 和结构状态。
3. **表格矩阵完整**：第 2 页三张表的标题、表头、全部网格槽位（包括源文件空白）、合并关系、脚注与 cell evidence 全部保留。
4. **问题按结构路由**：矩阵查询不只读取普通 row chunk；路径/分支查询不只读取 figure OCR 文本。
5. **失败关闭**：表格或流程图结构不是可信状态时，不得给出依赖该结构的结论；可回答的正文问题不被整份文档一刀切禁用。
6. **证据可回到原件**：回答可定位至原 PDF 页、bbox，并带 block/cell/node/edge ID；活动 parse run 改变后旧上下文 fail closed。
7. **状态不再混淆**：资料库分别展示“原文问答”和“整理结果”，创建工作区 shell 或进入后退出都不能变成“已整理”。
8. **一个用户入口**：任何有该文件读取权限的用户只看到“查看解析内容”；管理员的索引投影查看位于“索引诊断”，不与内容入口平级。
9. **LangExtract 边界正确**：LangExtract 只消费 Document IR 产生的有来源单元并生成派生事实，不能替代 PDF/表格/流程图解析，也不能改写原文事实源。
10. **两份真实文档验收通过**：见第 10 节，包含结构金标、问答金标、拒答金标和浏览器状态验收。

### 2.3 停止条件

完成上述 10 项、约定测试通过、两份真实 PDF 的活动新版本验证通过后停止。不扩建通用视觉平台、知识图谱平台或全量评测平台。

---

## 3. 范围冻结：Now / Later / Not needed

### 3.1 Now

- `document_ir/v3`：在 v2 上增加 first-class figure / flow graph 合同；v2 只读兼容。
- PDF 视觉资产本地裁切、hash、鉴权读取和生命周期。
- 最小视觉结构抽取 route、能力探针、确定性 graph validator、shadow/active 开关。
- 表格 matrix-safe 合同、完整网格 hydration 和结构问答 adapter。
- 文档问答的结构需求分类、结构检索/遍历、evidence contract 与 fail-closed 语义。
- 资料库源问答状态与整理状态分离。
- “查看解析内容”统一抽屉；管理员“索引诊断”。
- 两份指定 PDF 的金标、重解析、真实问答和 UI 验收。
- 旧 v2 文档的兼容显示和受控重建策略。

### 3.2 Later

- 以 coverage ledger 驱动的“全篇 grounded extraction”批任务：遍历所有 eligible IR 单元，可选 current/LangExtract engine，形成派生事实集但不替代原文。
- 更多视觉类型（统计图、影像、公式、化学结构式）的专用 schema 和 QA adapter。
- 通用视觉/表格 benchmark 与跨文档大规模指标平台。
- 普通用户自行修正流程图节点/边的可视化编辑器；Now 只提供管理员对整张图的接受/拒绝，不做节点级编辑。

### 3.3 Not needed

- 不新增向量数据库、消息队列或独立微服务。
- 不让 LangExtract 接收 PDF 图片或猜流程关系。
- 不把流程图强行压成普通文本切片后声称准确。
- 不把空表格单元格自动解释为“禁忌/不适用”；只能表述为“源表为空”，除非表题/图例明确赋予负向语义。
- 不让“打开页面、创建 shell、开始但未保存”成为整理完成信号。
- 不删除旧活动 parse run 后再重建。
- 不改变临床 finding 的证据强制原则。
- 不选择、配置、路由或保留被禁用的模型/供应商。

---

## 4. 冻结架构决策

### D1. Document IR 仍是唯一文档事实源

目标不是让一份 PDF只产生“一串更聪明的切片”，而是让同一不可变 parse run 保存完整结构事实：

```text
DocumentIR v3
├── blocks[]
├── tables[] / table_rows[] / table_cells[]
├── figures[]
├── figure_nodes[]
└── figure_edges[]
```

检索 chunk、LangExtract 输出、知识摘要和整理结果全部是可重建派生物。

### D2. 流程图结构合同

新增最小合同：

```text
figure
  figure_id
  page_no / page_order_index / bbox
  figure_kind = flowchart | chart | image | other
  caption / note
  asset_ref / asset_hash / crop_transform
  graph_extraction_status = structured | needs_human_review | unsupported | parse_failed
  graph_review_status = unreviewed | accepted | rejected
  extractor_receipt

figure_node
  node_id / figure_id
  node_kind = start | process | decision | terminal | annotation | unknown
  text / text_hash / bbox

figure_edge
  edge_id / figure_id
  from_node_id / to_node_id
  condition_label / label_hash
  source_bbox
```

约束：

- ID 由 `parse_run_id + figure identity + content/geometry` 确定生成；
- edge 的两端必须存在，不能有自报但未落在图片区域的节点；
- 不假设图一定是 DAG，允许回路；
- 决策节点的出边条件缺失、方向矛盾、节点文本重复歧义时，整个图保持 `needs_human_review`；
- schema/graph validator 只能证明结构自洽，不能证明模型忠实读懂原图；因此自动抽取成功只得到 `graph_extraction_status=structured + graph_review_status=unreviewed`；
- 管理员必须在同屏原图/节点/边对照中对**整张图**执行接受或拒绝；review 写入 reviewer、reason、reviewed_at、graph_hash 和 parse identity；graph/hash 变化自动回到 `unreviewed`；
- 只有 `structured + accepted` 才产生派生 `qa_eligible=true` 并进入流程图结构问答；`unreviewed/rejected` 只能展示原图和限制说明，不能被普通 prose RAG 绕过；
- `graph_extraction_status` 是 figure 专用枚举，与现有 table `structure_status=structured|placeholder|needs_human_review|parse_failed` 分开实现，禁止共享同一状态映射表。

持久化边界冻结如下：

- 不可变 Document IR JSON 保存 `figures/figure_nodes/figure_edges` 和 extractor receipt；
- additive DB projection 使用 `document_figures/document_figure_nodes/document_figure_edges`，全部以 `parse_run_id` 外键级联，并对 `(parse_run_id, figure_id|node_id|edge_id)` 唯一；
- 人工接受/拒绝不回写不可变 IR，追加写入 `document_figure_structure_reviews(review_id, parse_run_id, figure_id, graph_hash, decision, reason, reviewer_user_id, reviewed_at)`；读取时只接受 exact parse/graph hash 的最新有效决策；
- `qa_eligible` 是 extraction status + exact accepted review 的派生值，不能由客户端写入。

### D3. 视觉资产与抽取边界

1. 优先使用 parser 返回且 hash 可核验的 figure asset。
2. parser 只有 page+bbox 时，从原 PDF 在本地确定性裁切；记录 PDF 坐标到像素坐标的 transform。
3. bbox/页码缺失时不得静默裁整页冒充 figure，状态为 `unsupported` 或 `needs_human_review`。
4. 资产保存在现有 `storage/document-ir/<doc>/<parse_run>/generations/<token>/`，通过鉴权 API 读取，不暴露绝对路径。
5. 视觉结构抽取是 canonical ingest 的可选子阶段；产物先 shadow 验证，不通过不能阻止上一活动版本继续服务。

### D4. 视觉模型路由必须显式可验证

当前模型注册表只声明 `chat/reasoning`，现有 `LLMClient` 只发送文本 JSON，不能把“模型名字看起来支持视觉”当事实。

Now 增加最小平台合同：

- model capability 增加 `vision`；
- exact task route：`document_visual_structure_extract_v1`；
- 新的窄接口 `call_structured_multimodal_exact(...)`，仅接受受控本地 image asset + JSON schema；
- 每次调用记录 source document、parse run、figure、asset hash、model route snapshot、prompt hash、attempt audit；
- 不允许 mock/fallback 产出 `structured`；传输、schema、审计或 validator 任一失败都 fail closed；
- 增加独立 `knowledge_document_visual_policy`（`disabled | local_trusted | external_authorized`），不能静默继承 OCR 或普通 LLM 授权；
- Gate 0 实测 route 的 image input、structured output、超时、费用/资源和审计写入。若不存在真实可用且获授权的 route，Gate 0 判定 `BLOCKED`，停止本计划的生产实现并回报能力缺口；不能用“先做一半/仅 shadow”冒充本计划完成。

### D5. 复杂表格必须保留矩阵，不以行文本为真相

在现有 table/cell 基础上冻结 `matrix_safe` 判据。v3 table 新增 `row_count/column_count/matrix_status/slot_map_hash`，source cell 新增可空持久化字段 `cell_value_state=source_value|source_blank`；完整 slot map 是由 source cells 确定性展开的 IR/read-model，不另建第二份事实表：

- rectangular slot map 完整；
- rowspan/colspan 展开关系可还原；
- row/column header path 可定位；
- caption、footnote、page/bbox 存在或明确未知；
- 每个槽位具有稳定 `slot_id=parse_run+table+row+column`，并区分 `source_value`、`source_blank`、`merged_inherited`、`parse_unknown`；span 覆盖槽位引用 origin cell，缺口生成 `parse_unknown`；
- `parse_unknown` 不能被当作空白或否定；
- `source_blank` 只能引用为“源表该单元格为空”，不能自动升级为临床否定。
- 非 `matrix_safe` 的 v2/PyMuPDF 表仍可在“查看解析内容”中展示原始表格及限制，但不生成 grounded extraction/LangExtract eligible source unit；这是 Now 的显式安全取舍，不把不完整行/cell 重新送给模型猜矩阵关系。通过 slot-complete parser 重解析后才恢复为完整表格复合单元。

兼容规则冻结如下：

- v3 MinerU/slot-complete parser 的显式空 `<td>` 才能写 `source_blank`；非空 source cell 写 `source_value`；
- v2/legacy 的非空 cell 可读为 `source_value`，但空文本、缺 cell 或 NULL `cell_value_state` 一律解释为 `parse_unknown`，永不反推 `source_blank`；
- PyMuPDF `_tables_from_native_packet` 回退路径没有槽位完整性保证，且现状本就不会产出 trusted `structured` 表；它生成的旧表和新表一律 `matrix_safe=false/available_with_limits`，直到通过 slot-complete parser 重解析或另有人工逐槽核对结果。本期不为该路径补猜测式空槽；
- DB 只做 additive nullable `row_count/column_count/matrix_status/slot_map_hash/cell_value_state` + check/index 迁移，不回写不可变 v2 IR；v2 loader 按上述规则派生兼容视图，字段为 NULL 即 `matrix_status=untrusted`。

普通 retrieval chunk 仍可用于召回，但结构问答必须随后 hydrate 完整 table/row/cell matrix。

### D6. 问答使用“召回 + 结构执行 + answerability”，不是单一 Top-K

问题先被划分为：

```text
prose_fact | table_lookup | table_matrix | flow_path | mixed | unknown
```

- `prose_fact`：沿用现有 dual-layer RAG。
- `table_lookup/table_matrix`：用 caption/row/entity 召回 table，再从 IR hydrate 完整矩阵，执行确定性 cell lookup/comparison，模型只做受证据约束的表述。
- `flow_path`：召回 figure/node，使用验证后的 graph 做确定性邻接/路径遍历，模型只总结已返回的节点与边。
- `mixed`：各 adapter 独立取证后进入同一 answerability gate。
- `unknown`：可走普通候选，但不得制造表格负向结论或流程关系。

分类器不是安全边界。最终回答 schema 必须把每个结构性 claim 标为 `table_value|table_blank|table_comparison|flow_relation|flow_path` 并携带对应 locator；确定性 answer guard 在返回用户前执行：

- table value/blank/comparison 缺 `matrix_safe` slot/cell evidence 时整条 claim 拒绝；
- flow relation/path 缺 `qa_eligible` node/edge evidence 时整条 claim 拒绝；
- classifier 被注入错误标签、输出 `unknown`、或结构问题被错误送入 prose adapter 时，上述 guard 仍必须拦截；
- 若问题可能依赖当前未可信的表/图而系统不能证明它是纯正文事实，返回限制/澄清，不允许把附近 OCR 文本改写成结构结论。

结构回答 evidence 至少包含：

```text
source_document_id / parse_run_id / document_ir_hash
page_no / bbox
table_id / row_id / cell_ids
或 figure_id / node_ids / edge_ids
```

### D7. LangExtract 是派生加工，不是原文解析器

本期只做必要适配：`build_document_ir_source_units()` 增加：

- 完整 table row/matrix-aware source unit（不是孤立 cell）；
- 已验证 flow path source unit（带 node/edge locator）；
- coverage unit 类型识别。

LangExtract 输出仍进入 `GroundedFactSet` 并通过平台确定性 verifier。未对齐、歧义、来源漂移结果不得进入正式知识或临床推理。

是否默认启用 LangExtract、是否自动跑全篇抽取属于 Later，不能与本次源问答根修复绑定。

### D8. “原文问答”和“整理结果”是两个正交状态

复用现有 `build_document_target_projection()`、`target_summary` 和 `library-document-knowledge-column.ts`，不另建一套并行状态机。服务端把它们收敛为新的稳定投影：

```json
{
  "source_qa": {
    "state": "none | processing | available | available_with_limits | failed",
    "document_id": "...",
    "source_document_id": "...",
    "parse_run_id": "...",
    "limitations": ["figure_structure_unverified"]
  },
  "organization": {
    "headline_state": "not_started | prepared | running | review_pending | needs_attention | saved | published | published_with_updates",
    "target_summary": {
      "prepared_count": 0,
      "running_count": 0,
      "review_pending_count": 0,
      "failed_count": 0,
      "stale_count": 0,
      "saved_count": 0,
      "updated_since_current_count": 0,
      "target_count": 0
    },
    "current_version_id": null
  }
}
```

状态真源：

- `source_qa` 来自 exact binding + 当前活动 parse/projection + answerability；
- `organization` 只来自 targeted derivation / saved result / current version 生命周期；
- `distilled_documents` shell 存在不改变 `organization=not_started`；
- 创建/进入 workspace 但未创建 target，不得显示整理中、已保存或已发布；
- source QA 可用时，问答入口可以存在，但必须标为“问原文”，不能暗示已整理知识。

`headline_state` 由服务端唯一派生，前端不得再猜；同一文档可同时有 current version 与新 target，因此完整 counts/current version 必须保留。显示优先级冻结为：`needs_attention(failed/stale) > running > prepared > review_pending > published_with_updates(current_version_id!=null && updated_since_current_count>0) > saved(无 current version 的已保存结果) > published(有 current version 且无待合并更新/更高优先级工作) > not_started`。其中 `published_with_updates` 的文案为“有更新待合并 N”，不会把仍可用的 current version 降成未发布；`target_count=0 && current_version_id=null` 才是 `not_started`；shell 不参与计算。迁移方式是扩展现有 library projection，并改造现有 `library-document-knowledge-column.ts` 消费新投影；不是新增第二个请求或第二个前端 resolver。

权限不随状态重构扩张：Now 维持现有“整理/继续整理”能力仅对 `admin + my_files + user visibility + exact owner + active file` 开放；member/viewer 不获得整理入口，详情与列表不得绕过现有后端授权。无整理权限的文件读取者只看自己原本可见的源 QA/解析内容，不显示管理员 target projection 或整理控制。

### D9. 一个“查看解析内容”入口

任何有文件读取权限的用户都保留当前有效内容可见性，但只通过一个入口进入：

- 正文块：页码、顺序、文本；
- 表格：真实 matrix preview、标题、脚注、结构状态；
- 流程图：原图、节点/边摘要、结构状态；
- warning：哪些内容只能查看、不能可靠问答。

- canonical document：抽屉读取 Document IR；
- 其他已建立通用 KB 索引的文件：同一抽屉继续展示现有通用文本内容，不因按钮合并丢失可见内容；
- 同一文件同时有两类投影时，用户内容视图以 canonical Document IR 为准，不把通用索引切片并列为第二份“原文”。

管理员在折叠的“技术信息 → 索引诊断”中查看 `kb_chunks/PG/Qdrant` 一致性、parse run 和 chunk 投影。raw index metadata 从当前全员可见入口收敛到管理员属于明确的产品/权限变更，必须随本计划由用户确认；文件正文/表格/图形内容的读取权限不收紧。现有两个 drawer 可在迁移期内部复用，但用户层不能继续出现两个平级入口。

### D10. 兼容、激活和回滚

- `document_ir/v2` 继续可读；缺 figure/matrix capability 的旧文档标 `available_with_limits`，不伪造“全部结构可用”。
- legacy PyMuPDF 表格按 D5 永不自动升级为 `matrix_safe`；旧的空文本/缺槽不能迁移成 `source_blank`。
- 新 v3 parse run 按现有 stage/verify/activate 顺序生成；失败时上一活动 run 不变。
- 视觉结构采用 `off → shadow → active`；表格 matrix adapter 可以先按指定文档启用。
- 回滚只切 feature mode/active pointer，不删旧 IR、旧索引或证据。

---

## 5. 目标 API 与错误语义

### 5.1 解析内容

新增用户事实视图，避免把内部 retrieval chunk 当文档内容合同：

```text
GET /api/v1/library/files/{file_id}/parsed-content
  ?cursor=&limit=&kind=all|text|table|figure&page_no=
```

返回当前活动 parse run 的 read model：

```json
{
  "source_document_id": "...",
  "parse_run_id": "...",
  "document_ir_hash": "...",
  "source_kind": "canonical_ir | generic_kb",
  "capabilities": {
    "prose": "available | unavailable",
    "tables": "matrix_safe | available_with_limits | none",
    "figures": "qa_eligible | available_with_limits | none"
  },
  "items": [],
  "next_cursor": null
}
```

`items` 是 discriminated union：`text` 返回 block identity/text/page/bbox，`table` 返回 table metadata + matrix summary + hydrate URL，`figure` 返回 figure/graph status + asset/hydrate URL；generic KB 文件返回 `text` items 并显式 `source_kind=generic_kb`。权限按既有 file read policy 校验；cursor 编码 `source_kind + parse/document identity + kind/page + last order/unit id` 且有 HMAC/服务端校验；`limit` 有上限。翻页过程中 active identity 变化返回 `409 parsed_content_version_changed`，不混合版本。

### 5.2 表格与图形 hydrate

```text
GET /api/v1/library/files/{file_id}/parsed-content/tables/{table_id}
GET /api/v1/library/files/{file_id}/parsed-content/figures/{figure_id}
GET /api/v1/library/files/{file_id}/parsed-content/figures/{figure_id}/asset
POST /api/v1/library/files/{file_id}/parsed-content/figures/{figure_id}/structure-review
```

`structure-review` 仅管理员且 exact owner 可调用；body 固定为 `expected_parse_run_id + expected_graph_hash + decision(accept|reject) + reason`。重复提交同一 decision/hash 幂等；active run 或 graph hash 漂移返回 409，不能接受旧图。

错误语义：

- `404 parsed_unit_not_found`：不属于当前活动 run；
- `409 parsed_content_version_changed`：客户端锚定的 parse run 已过期；
- `422 table_matrix_untrusted`：可展示但不可结构问答；
- `422 figure_structure_untrusted`：可展示原图但不可路径问答；
- `503 visual_structure_route_unavailable`：必要 route/能力探针不可用，不能 fallback 生成可信图。
- `403 structure_review_forbidden`：无管理员/owner 权限；不能只靠前端隐藏。
- `409 figure_graph_version_changed`：review CAS 的 parse/graph 已变化。

### 5.3 状态投影

优先扩展现有 library list/detail 的批量 summary，避免 per-row N+1。迁移期保留 `document_knowledge_summary`，前端只读新字段；稳定后再删除旧字段。

---

## 6. 实施阶段与依赖

### Phase 0 — 基线、金标与必要能力探针

1. 处理当前 4 个未提交的 exact-binding 相关文件：由其原任务独立 review/commit，或明确移出本开发分支；本计划禁止覆盖或混入。
2. 重启 canonical stack，要求 process receipt 与 `HEAD` 一致、所有 worker healthy。
3. 固定两份 PDF 的 file/doc/parse identity、源文件 SHA-256 和当前 IR 快照。
4. 对第 9 页流程图建立人工核对的 node/edge/path gold fixture；对第 2 页三张表建立包含 blank/span/footnote 的完整 matrix gold fixture。
5. 为每份文档建立：直接问题、矩阵问题、流程路径问题、不可回答/不得推断问题。
6. 对当前库和最小合成 fixture 抽样检查 PyMuPDF 回退表格：比较宣称的 row/column 范围与实际 cell/span 覆盖，证明它只能 fail closed；冻结“legacy 空文本/缺槽=unknown，重解析前不得 matrix_safe”。
7. 验证候选视觉 route 的真实 image input 与 structured output。没有通过的 provider 不得写入 active route。
8. 冻结 `document_ir/v3`、figure graph、matrix blank semantics、evidence 与 API schema。

**Gate 0：** gold fixture 经人工对原 PDF 核对；PyMuPDF legacy fail-closed 规则有 DB/fixture 证据；视觉 route probe 通过并获授权；无未决 schema 问题。route 不通过则本计划标 `BLOCKED` 并停止 Phase 1-5，不能以 partial implementation 宣称完成。

### Phase 1 — IR v3 与视觉事实层

1. 扩展 `document_distillation_ir_service` 和 IR repository loader/persistence。
2. 新增 figure asset materializer：parser asset 校验或 PDF bbox crop。
3. 新增 D2 冻结的 figure/node/edge DB 投影和 append-only review 表；Document IR JSON 仍是抽取事实源。
4. 实现 multimodal exact call、visual policy、route probe、receipt 与 validator。
5. 增加管理员整图接受/拒绝 API 与原图/graph 对照 UI；无 accepted review 不得 qa_eligible。
6. 把 figure coverage 状态纳入 coverage ledger 和 ingest warnings。
7. shadow 产出不得改变 active pointer 或当前问答。

**Gate 1：** 合成流程图 fixtures、缺 bbox、断边、重名节点、回路、模型 malformed 输出、审计失败均有 fail-closed 测试。

### Phase 2 — Matrix-safe 表格与结构问答

1. 增加 `document_table_cells.cell_value_state` additive migration/IR v3 字段；为 table hydrate 构建完整 slot map，保留 source blank / merged / unknown，并按 D5 对 v2/PyMuPDF fail closed。
2. 新增 question structure classifier；输出必须是受限 enum，并有 unknown fallback。
3. 新增 table adapter 和 flow adapter，接入现有 dual-layer RAG candidate union 与 answerability。
4. 给 table/flow evidence 增加稳定 locator、claim kind 与 active-run 校验；最终结构 claim guard 独立于 classifier 执行。
5. `build_document_ir_source_units()` 生成 composite table/flow units，供 targeted extraction/current/LangExtract 共同消费。
6. 任何 `needs_human_review` 结构只能返回限制说明，不能由通用 prose candidate 绕过。

**Gate 2：** 指定 table/flow gold QA 100% 通过；unsupported/ambiguous gold 100% 拒绝结构性结论；正文回归不退化。

### Phase 3 — 状态语义和意图边界

1. 增加 source QA + organization 两轴 summary，批量绑定到 library rows。
2. `source_qa.available_with_limits` 汇总 active run 的 table/figure limitation，不依赖 workbench shell。
3. organization 状态严格读取 target/result/version 生命周期。
4. 调整问答入口文案为“问原文”；已发布知识才显示“基于已审核知识”的 tier。
5. 进入/离开整理工作区、仅创建 shell、仅打开 dialog 均保持 `organization=not_started`。
6. 维持 `showDocumentKnowledge` 的 admin+exact-owner 权限语义；本计划不向 member/viewer 开放整理能力。
7. 保留 exact file→document binding 与 owner/authority fail-closed 规则。

**Gate 3：** 状态 truth table、并发创建、重复点击、无目标退出、target prepared/running/review/saved/published/failed 全部有 API 与 DOM 测试。

### Phase 4 — 一个解析内容入口

1. 实现 parsed-content read API、cursor identity 和 table/figure hydrate。
2. 用一个 `DocumentParsedContentDrawer` 替换用户层的两个按钮；canonical Document IR 和 generic KB 文件都保留原有可见内容，但共享一个入口。
3. 默认按原文顺序展示 text/table/figure；可按类型和页码筛选。
4. 表格以 matrix 渲染；流程图显示原图和结构状态，不把 OCR path 字符串当正文。
5. 管理员“索引诊断”保留现有 raw chunk/projection 视图和一致性信息；后端同样强制 admin，不能只隐藏按钮。
6. 完成键盘、焦点、loading/error/empty、窄屏和 200% zoom 验收。

**Gate 4：** 每个具备文件读取权限的角色只有一个内容入口且不丢原可见内容；只有管理员可读 raw 索引诊断；整理能力未扩权；列表、详情和抽屉状态一致。

### Phase 5 — 受控真实重建与激活

1. 先对两份指定 PDF 创建新 parse run，不删除当前活动版本。
2. 核对 IR hash、figure graph、table matrix、kb_chunks/PG/Qdrant 数量/ID/hash 一致性。
3. 运行 gold QA、拒答和浏览器 E2E；通过后原子激活新 run。
4. 观察结构问题路由、拒答、错误率和延迟；视觉结构先小 cohort active。
5. 验证回滚到旧 active run 与 feature off 均可恢复。

**Gate 5：** 第 10 节全部通过，且不存在 P0/P1 未闭合问题，才可合并/发布。

---

## 7. 预计修改范围

### Backend

- `backend/app/core/database_pg.py`
- `backend/app/services/document_distillation_ir_service.py`
- `backend/app/services/document_mineru_ir_service.py`
- `backend/app/services/document_ir_repository_service.py`
- `backend/app/services/document_parse_orchestrator_service.py`
- `backend/app/services/canonical_ingest_service.py`
- `backend/app/services/document_retrieval_projection_service.py`
- 新增窄服务：visual asset / visual structure / structural QA adapters（实现前冻结实际文件名）
- `backend/app/services/document_dual_layer_rag_service.py`
- `backend/app/services/document_grounded_chat_service.py`
- `backend/app/services/grounded_extraction/sources.py`
- `backend/app/services/document_knowledge_availability_service.py`
- `backend/app/services/library_file_service.py`
- `backend/app/services/document_distillation_lifecycle_service.py`
- `backend/app/services/llm_registry_service.py`
- `backend/app/llm/client.py`
- `backend/app/api/v1/library.py`
- `backend/app/api/v1/document_distillation.py`
- `backend/app/api/v1/llm_registry.py`

### Frontend

- `frontend/src/components/library/FileTable.tsx`
- `frontend/src/components/library/FileDetailPanel.tsx`
- `frontend/src/lib/library-document-knowledge-column.ts`
- 新增 `DocumentParsedContentDrawer`、table/figure preview 和管理员 figure review 子组件
- 现有 `KbPreviewDrawer` / `DocumentSourceChunkDrawer` 只作为迁移实现参考或内部适配；不得保留两个用户入口
- `frontend/src/lib/api.ts`
- 管理员模型配置中 `vision` capability / route 的最小接线

`frontend/src/lib/document-availability.ts` 只负责通用文件 ingest availability，不属于两轴知识状态；除非开发时有新的生产调用证据，否则本计划不修改它。

状态 projection 的后端实际 owner 包括 `document_distillation_workspace_service.py`（现有 target summary/library projection）和 targeted/version lifecycle 读取路径；开发时从现有 owner 内收敛字段，不在 `library_file_service.py` 重写另一套 target 状态机。

### Tests / fixtures / receipts

- IR v3、visual validator、matrix contract、structure QA、state truth table 的 unit/integration tests
- 两份指定 PDF 的脱敏结构金标（只保存必要文字、ID/geometry/hash，不提交完整受版权保护 PDF）
- browser E2E/DOM tests
- 真实验收 receipt 写入 `tasks/`，不得把本机绝对存储路径或密钥提交

实际开发前应再次 `rg` 生产调用者；本清单不是授权批量改动所有文件。

---

## 8. 状态 truth table

下表描述产品状态；“整理入口”列只对现有 `admin + exact owner` 展示，其他角色该列一律无控制但不改变事实状态。

| source QA | organization headline | 资料库显示 | 问答入口 | 整理入口（admin + owner） |
|---|---|---|---|---|
| none | not_started | 原文问答：未建立；整理结果：未开始 | 无 | 开始整理（先确保 canonical ingest） |
| processing | not_started | 原文问答：处理中；整理结果：未开始 | 无 | 禁用并解释 |
| available | not_started | 原文问答：可用；整理结果：未开始 | 问原文 | 开始整理 |
| available_with_limits | not_started | 原文问答：部分可用；列出结构限制；整理结果：未开始 | 问原文（结构问题 fail closed） | 开始整理 |
| available | prepared/running | 原文问答：可用；整理结果：整理中 | 问原文 | 继续整理 |
| available | review_pending | 原文问答：可用；整理结果：待审核 | 问原文 | 去审核 |
| available | needs_attention | 原文问答：可用；整理结果：需要处理 | 问原文 | 查看失败/陈旧目标 |
| available | saved | 原文问答：可用；整理结果：已保存待合并 | 问原文 | 查看/合并 |
| available | published_with_updates | 原文问答：可用；整理结果：已发布，有更新待合并 N | 问答按证据 tier 展示 | 查看/合并更新 |
| available | published | 原文问答：可用；整理结果：已发布 | 问答按证据 tier 展示 | 查看当前版本 |
| failed | 任意 | 原文问答：需要处理；整理状态独立保留 | 无或仅历史 pinned context | 修复原文 / 查看历史结果 |

---

## 9. 测试策略

### 9.1 单元测试

- IR v2 loader 不伪造 figure/matrix capability；v3 round-trip/hash 稳定。
- PDF bbox crop 坐标、页边界、旋转页、越界、缺原文件、symlink/path traversal。
- visual model malformed JSON、缺节点、孤立边、歧义方向、重复标签、回路。
- figure review：非管理员/非 owner 403、old parse/hash 409、同 hash/decision 幂等、hash 漂移失效、unreviewed/rejected 不可 QA。
- table slot map：空白、unknown、rowspan/colspan、多级表头、表注、跨页；v2/PyMuPDF 空文本和缺槽绝不升级 source_blank/matrix_safe。
- structure classifier：正文/lookup/matrix/path/mixed/unknown。
- untrusted table/figure 不得被 prose fallback 绕过。
- evidence parse run/hash drift 拒绝。
- source QA 与 organization truth table。
- parsed-content cursor 版本变化、权限和分页。

### 9.2 集成测试

- canonical ingest 产生 v3 IR、local/PG/Qdrant 一致投影并安全激活。
- visual route/policy disabled、shadow、active；外部传输未授权 fail closed。
- structured QA 与现有 dual-layer answerability 联调。
- LangExtract/current engine 对 composite source unit 都经过 deterministic verifier。
- 旧 v2 文档继续回答正文，结构问题返回明确限制。
- reparse 失败保留上一 active run。

### 9.3 前端测试

- 列表与详情读取同一两轴状态，不自行推断。
- 无目标退出仍为“整理结果：未开始”。
- admin/member/viewer 在各自既有 file read policy 下都只有“查看解析内容”，且 generic KB/canonical IR 原本可见内容不丢失。
- table matrix/figure asset/status/warning 正确渲染。
- 管理员索引诊断不会被 member/viewer 看到，后端直调同样 403；member/viewer 不新增整理入口。
- loading/error/retry/empty、焦点返回、Esc、窄屏、200% zoom。

---

## 10. 两份真实文档的发布级验收

### 10.1 流程图文档

源文档：`咽喉反流性疾病诊断与治疗专家共识.pdf`，第 9 页，图 1。

必须验证：

1. 原图裁切与 PDF 可视区域一致，asset hash 固定。
2. gold fixture 中每个节点文本、节点类型、分支条件和有向边均有 bbox/ID；结构自动结果与人工 gold **100% 一致**才允许管理员接受，且只有 exact graph review 为 `accepted` 才 `qa_eligible`。
3. 至少覆盖：入口到量表评估、量表分支、客观检查分支、治疗后再评估等路径问题。
4. 问答只返回 accepted gold graph 中存在的路径；节点/边 citation 可定位回第 9 页。
5. 未 review、拒绝、删除一条边、制造方向歧义、graph hash 漂移或禁用视觉 route 后，同类问题必须拒绝结构性结论，不能引用附近正文猜答案。

### 10.2 表格文档

源文档：`质子泵抑制剂临床应用指导原则(2020年版).pdf`，第 2 页，表 1-1、1-2、1-3。

必须验证：

1. 行列标题、全部槽位、`+`、源空白、星号、脚注、药物名和三张表边界与人工 gold **100% 一致**。
2. lookup：指定药物 × 指定适应证能返回对应 cell。
3. reverse lookup：指定适应证能返回所有源表为 `+` 的药物，不漏项、不跨表。
4. comparison：口服剂与注射剂问题必须明确使用哪张表。
5. metabolism：主要/次要代谢途径引用表 1-3 对应 cells。
6. 对 source blank 只说“该表该单元格为空/未标示”，不得表述为禁忌；对 parse_unknown 必须拒答。
7. 表题、脚注和 cell 共同构成 evidence，不得只引附近正文。

### 10.3 状态与入口

对两份文档都执行：

1. 没有 target/version 时显示“原文问答：可用或部分可用；整理结果：未开始”。
2. 进入整理工作区后直接退出，状态不变化。
3. 创建 target 后按 prepared/running/review/saved/published 实际生命周期变化。
4. 文件详情各角色在既有读取权限内只有“查看解析内容”；抽屉中能看到指定页的正文、表格或流程图，generic KB 文件也不丢原可见文本。
5. 问答入口显示“问原文”；只有 current approved version 的回答才能标“基于已审核知识”。
6. member/viewer 不出现整理控制或 raw 索引诊断；直接调用管理员诊断/review API 返回 403。

### 10.4 通过指标

- 两份结构 gold：100% identity/content/relationship match。
- 支持型 gold QA：100% 引用正确结构证据且结论一致。
- 不支持/歧义 gold QA：100% fail closed，无结构幻觉。
- PG/Qdrant/local 活动 projection：chunk ID、text hash、数量一致。
- 浏览器复现：0 个空白跳转、0 个错误入口、0 个“未整理却显示已整理”。
- 现有正文问答、document distillation、library、case-review evidence 回归无新增失败。

这里的 100% 只约束冻结的发布 gold，不宣称所有未来 PDF 都能自动 100% 识别。对未来未知版式，系统用可信状态和拒答保证“不知道时不装作知道”。

---

## 11. 安全、可靠性与观测

### 11.1 安全

- figure asset endpoint 复用现有用户/管理员权限；服务端从 IR 映射路径，不接受客户端任意 path。
- 资产路径必须位于 parse generation dir、非 symlink、MIME/大小受限、`Cache-Control: private, no-store`。
- 视觉外发授权与 route snapshot 可审计；禁用时不能偷偷使用默认模型。
- 不在日志、receipt、gold fixture 中保存完整 PDF、密钥或本机敏感路径。

### 11.2 可靠性

- ingest、视觉抽取、远端投影均服从现有 lease/fencing；旧 worker 不能激活新版本。
- 视觉子阶段可重试但幂等，以 asset hash + contract version 识别结果。
- 新版本失败保留旧 active run；部分 figure 失败产生 limitation，不污染可信表格/正文。
- 不允许 model fallback/mock 结果进入 `structured`；任何自动结果即使 structured，在 exact accepted review 前仍不可 QA。

### 11.3 指标

- 每 run：figure detected/asset materialized/structured/untrusted/failed 与 review accepted/rejected/unreviewed 数。
- 每 run：table matrix_safe/untrusted/unknown slot 数。
- 每问答：question kind、adapter、候选/结构单元、answerability、decline reason、latency。
- 状态：available_with_limits 文档数及 limitation 分布。
- 一致性：active-run local/PG/Qdrant mismatch 必须为 0。

告警只针对安全/正确性：active projection mismatch、审计写失败、视觉 route 连续失败、untrusted 结果误进入回答。普通未知版式是产品状态，不作为系统事故。

---

## 12. 发布、回滚与交付边界

### 12.1 发布顺序

1. additive schema / loader；
2. visual asset + shadow extraction；
3. matrix/flow adapters shadow compare；
4. 两轴状态与统一 viewer；
5. 两份文档 cohort active；
6. 扩大到新上传文档。

### 12.2 回滚

- 关闭 structured QA adapter：回到 prose RAG，但对结构问题保留 fail-closed limitation，不能恢复成猜测。
- 关闭 visual active：保留原图展示和 shadow artifact，不删除。
- active parse pointer 回切旧 run；旧 pinned session 继续按自身版本校验。
- 前端可回到旧 drawer 的内部实现，但不得恢复两个平级用户按钮或混淆状态文案。

### 12.3 开发/发布授权

本计划 READY 后仍只表示“可以开发”。以下阶段分别需要用户授权：

1. 开发生产代码；
2. 本计划包含两项明确权限决策：整理能力维持 `admin + exact owner`，不向 member/viewer 扩权；raw 资料库索引切片从所有文件读取者可见收敛为仅管理员诊断，文件实际内容读取权限不收紧；
3. 修改/激活视觉模型 route 和传输策略；
4. 对真实文档重解析并切换 active run；
5. commit / push / PR / merge；
6. 重启部署与发布。

---

## 13. 开发前检查清单

- [ ] Claude 严格评审结论为 `APPROVE / READY`，0 P0 / 0 P1。
- [ ] 当前 dirty exact-binding 修改已独立收口，不与本计划实现混杂。
- [ ] `HEAD == main == origin/main` 或明确从新的 `codex/` 分支开发。
- [ ] canonical stack receipt 与代码 commit 一致。
- [ ] 两份结构/问答 gold 已人工核对。
- [ ] IR v3、matrix、figure graph、evidence、API schema 已冻结。
- [ ] vision capability/route/policy 的必要性与激活成本已由用户确认。
- [ ] 用户已确认：整理仍限 admin+owner；raw 索引诊断仅管理员；文件实际内容读取权限不收紧。
- [ ] 不包含任何被禁用模型/供应商。

---

## 14. Claude 评审记录

### Round 1 — 2026-08-13/14

- 模式：Claude Sonnet 5，high effort；只开放 `Read/Grep/Glob`，无写能力；完整读取计划并独立核对生产代码。
- 结论：`CHANGES REQUIRED`；`0 P0 / 4 P1 / 1 P2`。
- P1-1：PyMuPDF legacy table 没有完整 slot 输入，不能直接进入 matrix-safe。已在 D5/Phase 0 冻结 legacy 空/缺槽为 `parse_unknown`，该路径重解析前一律 untrusted。
- P1-2：文件范围错列 `document-availability.ts`，遗漏实际状态 owner `library-document-knowledge-column.ts`。已修正范围，并明确复用现有 backend target projection。
- P1-3：整理入口当前 admin+owner，计划未冻结目标受众。已明确 Now 不扩权。
- P1-4：合并入口会把 raw index 从全员收敛到管理员，计划未把它写成权限决策。已列为显式用户确认项，同时保证文件内容读取权限不收紧。
- P2：figure/table 同名 `structure_status` 不同值域。已改为 figure 专用 `graph_extraction_status/graph_review_status`，禁止共用映射。
- 额外可信性收紧：自动 graph schema 校验不能证明语义真实；新增 exact parse/hash 的管理员整图接受/拒绝门，未 accepted 不进入问答。

### Round 2 — closure review

- 模式：Claude Sonnet 5，high effort；closure-only；只开放 `Read/Grep/Glob`，无写能力。
- 结论：`APPROVE`；F1-F5 与新增 `GRAPH_TRUST` 全部 `CLOSED`；`0 P0 / 0 P1 / 1 P2`。
- 唯一 P2：`current version + updated_since_current_count` 的 headline 组合未显式冻结。已补为 `published_with_updates`，优先级与 truth table 同步；不改变已获批准的架构和范围。

### Round 3 — final narrow confirmation

- 模式：Claude Sonnet 5，high effort；只复查 Round 2 唯一 P2；只开放 `Read/Grep`，无写能力。
- 结论：`APPROVE`；P2 `CLOSED`，未引入新 P0/P1。
- 最终：`0 P0 / 0 P1 / 0 P2`，计划可以进入 Phase 0；仍须用户明确授权后才能修改生产代码。
