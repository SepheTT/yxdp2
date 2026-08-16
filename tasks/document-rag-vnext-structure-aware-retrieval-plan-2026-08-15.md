# Document RAG vNext：结构感知切片、检索与完整性执行开发计划

> 状态：`READY — 上下文无关 Codex closure review 0 P0 / 0 P1 / 0 P2`
> 日期：2026-08-15
> 当前代码基线：`main @ 4472a1aba5fc1df8d5820cd08f66029e868797e0`，且 `main == origin/main`
> 计划性质：基于当前代码、当前本地数据库、当前运行栈和真实失败会话的增量开发计划
> 授权边界：本文件只授权编写和评审计划；不授权修改生产代码、删除数据、提交、发布或部署

## 0. 结论先行

本次不是针对一个表格问题打补丁，而是把所有源文档的默认 RAG 主链升级为：

```text
不可变 Document IR v3
→ 版本化 Structure Annotation（章节/列表派生结构）
→ Retrieval Projection v3
   ├─ evidence child：检索、引用和审计单位
   └─ semantic parent：命中后的上下文扩展关系，不独立建索引
→ PG 词法 + Qdrant 向量 + 可选 rerank
→ child 命中、parent 去重扩展、token budget 截断
→ semantic / section-list exhaustive / table-matrix / flow-path 执行
→ answerability、引用校验和可重放完整性回执
```

所有交互式文档问答、Default Agent 知识检索、Skill KB 工具、case-review 证据检索、MCP KB 查询和定向整理都必须消费同一投影与统一检索网关；不得继续由调用者直接拼接 PG/Qdrant 查询。

用户已明确：**中间机历史文档不需要迁移或保留。**因此本计划不实现旧源文档到新投影的数据迁移，不做双写，不维持长期双路由。中间机发布采用文档域清洁切换：精确清理旧源文档及其派生索引后，只用新链路重新上传验收文档。用户、系统配置、模型配置、Skill/Method 等非文档域资产不在清理范围。

代码合同中的现版本已经是 `document_retrieval_projection/v2`，所以本次新投影的代码版本定为 **`document_retrieval_projection/v3`**；“RAG vNext”是产品/项目名称，避免与现有 v2 常量冲突。

---

## 1. 唯一目标、完成条件与停止条件

### 1.1 唯一目标

让新上传源文档在所有 RAG 消费场景中同时具备：

1. 不破坏原始证据边界的结构感知切片；
2. 更高的普通事实与跨段召回能力；
3. 对章节、列表、表格和已验证流程图的结构化执行能力；
4. 对“全部/所有/有哪些”类问题可证明或明确拒绝完整性；
5. 一套可版本化、可重建、可审计、可回滚的索引与运行合同。

### 1.2 必须同时满足的完成条件

1. 新上传的每份源文档只从 exact active `parse_run_id` 的 Document IR 构建结构注释和检索投影。
2. Structure Annotation 与 Document IR 分离；改标题规则不触发重新解析原文件。
3. 普通正文、标题、列表和表格检索单位使用 IR 语义边界；只有单个 IR unit 超预算时才窗口切分，并保存源字符范围。
4. 每个检索 child 同时具备 `search_text` 与 `evidence_text`；索引/embedding 使用前者，回答引用只能使用后者。
5. 每个 eligible child 有稳定 `semantic_parent_id`；检索命中 child 后按 parent 去重、按 token budget 扩展，parent 不单独建立 FTS/向量索引。
6. 未能可靠归属章节的 unit 按 unit/section 局部降级为 flat child，不猜 nearest ancestor，不阻断同文档其他可信章节。
7. 所有生产检索调用者进入统一网关；从 low-level retrieval package 的 import/call graph 生成清单，静态扫描不存在未列入 exact-symbol allowlist 的直调或 wrapper 旁路。
8. 通用语义、章节/列表穷举、表格矩阵和流程图路径四种执行范式均使用 exact document/parse/projection identity；分类器不是安全边界。
9. 普通 Top-K 或被截断上下文不得声称完整；只有封闭结构遍历可生成机器可重放的完整性回执。
10. 新 projection 在 local `kb_chunks`、PG `retrieval_chunks` 和 Qdrant 中的 chunk ID、projection ID、双文本 hash 与 parent relation 完全一致。
11. 中间机历史源文档和旧 `document_source` 投影不迁移；清理后所有重新上传文档均由新主链生成且全部 `active/searchable`。
12. 冻结失败会话“《质子泵抑制剂临床应用指导原则(2020年版)》— 奥美拉唑的适应症是什么”从“未检索到足够依据”变为有正确 evidence 的回答，或在原文确实不足时给出与结构状态一致的限制，不得继续因切片/召回缺陷失败。
13. clean reset 在 disposable clone 完成失败注入/restore drill；中间机 `unclassified/dangling reference=0`，保留的历史业务证据可从 active source 或 immutable audit escrow 解析，且存在已验证的灾难恢复资产。

### 1.3 停止条件

完成第 1.2 节、全部 Gate 通过、上下文无关 Codex 最终复审 `READY` 后停止。本期不顺手建设新的向量数据库、知识图谱、摘要树、通用评测平台或学习型路由器。

---

## 2. 当前代码与运行事实（只以本轮实测为准）

以下事实来自当前 `main @ 4472a1a`，不把任何历史计划当作实施证明。

### 2.1 已经存在且必须复用的能力

1. Document IR 已为 `document_ir/v3`，包含 blocks、tables/rows/cells、figures/nodes/edges：
   - `backend/app/services/document_ingest_contract.py:23-25`
   - `backend/app/services/document_distillation_ir_service.py:78-252`
2. canonical ingest 已有 local/PG/Qdrant staging、三方校验、lease/fencing 和 active parse 原子激活：
   - `backend/app/services/canonical_ingest_service.py:_stage_local_chunks`
   - `backend/app/services/canonical_ingest_service.py:_stage_remote_projection`
   - `backend/app/services/canonical_ingest_service.py:_verify_three_way`
   - `backend/app/services/canonical_ingest_service.py:activate_parse_run`
3. 现有投影已经统一正文、标题、列表、表格标题、表格行和表注，并保持页内顺序：
   - `backend/app/services/document_retrieval_projection_service.py:20-47`
   - `backend/app/services/document_retrieval_projection_service.py:184-482`
4. 当前 table matrix 与 accepted flow graph 已有确定性结构执行和 fail-closed guard：
   - `backend/app/services/document_structural_qa_adapter.py:731-1280`
   - `backend/app/services/document_structural_qa_guard.py:1-24`
5. 当前检索栈为 PG FTS + Qdrant，Default Agent grounding v2、统一 ingest、reranker 配置均为 active/enabled；本地完整栈和所有 worker 健康。

### 2.2 当前真实缺口

1. 正文仍按 `MAX_CHUNK_CHARS=1100` 做 sentence/字符窗口，没有章节 parent：
   - `backend/app/services/document_retrieval_projection_service.py:20`
   - `backend/app/services/document_retrieval_projection_service.py:96-127`
2. chunk 只有一个 `text/text_hash`；同一文本同时承担召回、模型上下文和引用：
   - `backend/app/services/document_retrieval_projection_service.py:208-248`
   - `backend/app/services/document_retrieval_projection_service.py:517-537`
3. 当前 IR 没有可消费的 `section_path/section_annotation/semantic_parent_id` 合同；全仓搜索没有这些生产字段。
4. 当前早期结构分类只识别 table/flow 关键词，不识别 section/list/exhaustive：
   - `backend/app/services/document_structural_qa_guard.py:12-24`
5. 当前版本 scope 只固定 `(doc_id, run_id)`，没有独立 projection identity：
   - `backend/app/retrieval/pg_qdrant_stack.py:372-466`
6. `parse_input_identity_hash` 把 projection schema 绑进 parse identity；只升级投影也会被视为需要重新解析：
   - `backend/app/services/document_ingest_contract.py:19-25`
   - `backend/app/services/document_ingest_contract.py:151-174`
7. 检索入口仍有多处直接调用低层 `search_kb_hybrid()`：
   - `backend/app/llm/chat_tools.py:305,311`
   - `backend/app/mcp/tools.py:462`
   - `backend/app/services/tool_runtime/search_skill_kb_tool.py:1058`
   - `backend/app/graph/nodes/pre_retrieve_kb.py:130`
   - `backend/app/graph/nodes/retrieve_evidence.py:1135`
   - `backend/app/services/document_targeted_derivation_service.py:235`
   - `backend/app/services/content_deployment_service.py:1561`
8. PG `chunk_tsv` 当前直接从 `chunk_text` 生成；查询虽拆 CJK 单字/双字，但被索引的中文正文没有对应分词文档，必须离线验证词法实际贡献：
   - `backend/app/retrieval/pg_fts.py:50-111`
   - `backend/app/retrieval/pg_fts.py:131-161`
   - `backend/app/retrieval/pg_fts.py:184-214`
9. 当前结构 adapter 可以隐式 table lookup，但统一路由与普通问答仍可能在候选阶段失败；本轮通过已登录浏览器观察到中间机会话“奥美拉唑的适应症是什么”返回无依据，但浏览器页面不是可重放的后端证据，Gate 0 必须补齐 session API、persisted message、run trace/events 和 exact document identity 后才能纳入冻结 failure fixture。

### 2.3 本地数据与测试快照

2026-08-15 只读快照：

| 项目 | 数量/结果 |
|---|---:|
| `kb_documents` | 156 |
| searchable documents | 150 |
| 带源文件文档 | 144 |
| active canonical documents | 16 |
| source-backed 但未 canonical | 128 |
| `document_parse_runs` | 478 |
| `document_blocks` | 6,316 |
| `document_tables` | 96 |
| `document_table_cells` | 2,811 |
| `kb_chunks` | 12,311 |
| `retrieval_chunks(source_scope='kb')` | 12,491 |
| `retrieval_chunks(source_scope='document_source')` | 871 |
| active canonical local/PG 数量不一致文档 | 0 |

同一只读快照还确认 source-backed 文档被非文档资产实际引用：`skill_kb_bindings=124`、`rule_asset_sources=85`、`evidence_capsules=269`、`knowledge_items=95`、`evidence_links(source_id)=1,509`、`qc_evidence(source_id)=712`。这些计数会漂移，只用于证明 reset dependency 不是理论问题；执行时必须重新生成 manifest，不能把本表当删除清单。

测试基线：

- ingest lease + structural QA + retrieval gates：82 tests，全部通过。
- `test_document_grounded_dual_layer_rag`：68 tests 中 5 个失败，集中在 bounded deep answerability 路径。它们是本次开发前必须先归因并关闭的 baseline blocker，不能把后来仍然失败冒充成 vNext 回归。

### 2.4 Dify 只提供设计参照，不是本系统事实源

本轮本地只读 checkout 显示 Dify commit `72c20daa`；Gate 0 要再次记录 remote URL/commit/diff receipt。其 parent-child 模式将 child 建索引、命中后映射回 parent segment；这里只作为“检索小单元、返回大上下文”的设计参照，不作为 yxdp2 当前实现或验收事实。yxdp2 不照搬 Dify 的长度型 parent，因为本系统已有 Document IR、matrix-safe table、flow graph、parse version 和医疗证据校验，parent 必须由可信结构和 source unit 边界生成。

---

## 3. 根因链

```text
IR 已保留结构事实
→ 当前 projection 把结构压成平铺 chunk
→ 标题语义、列表集合、跨段关系与 child 的上下文分离
→ PG/Qdrant 只检索同一份平铺 text
→ Top-K 可能命中局部、不命中答案，或命中答案但缺少解释它的标题/邻接内容
→ 普通 answerability 只能基于不完整候选拒答或产生局部答案
→ “全部/所有”类问题没有闭合集合，无法证明完整性
```

所以根因不是“top_k 太小”或“prompt 不够聪明”，而是：

1. 事实结构与检索投影之间缺少版本化结构注释；
2. 检索单位、引用单位和上下文单位没有分工；
3. 语义检索与结构遍历没有统一运行合同；
4. 消费者绕过统一网关，无法一次升级和验证。

---

## 4. 范围冻结：Now / Later / Not needed

### 4.1 Now

- Structure Annotation v1：章节树、列表组、来源类型、冲突与 unresolved 局部降级。
- Retrieval Projection v3：evidence child、semantic parent relation、dual text、双 hash、projection identity。
- parse fact identity 与 structure/projection identity 解耦。
- PG/Qdrant v3 索引字段、active projection scope 和三方一致性校验。
- 统一 Document Retrieval Gateway。
- 通用 semantic child→parent 检索。
- section/list exhaustive traversal + completeness receipt。
- 现有 table matrix / flow path adapter 接入统一 receipt、trace 和 source validation。
- CJK lexical analyzer 与 rerank 的离线 ablation；只有达到 Gate 才进入 active。
- 全生产消费者迁移和防绕行测试。
- 新文档 clean cutover、中间机文档域精确清理和重新上传验收。
- 冻结真实失败集、通过集、日常采样集和结构 gold。

### 4.2 Later

- parent 自身单独建向量/FTS 索引。
- 多文档 corpus-wide exhaustive 声明。
- 更多视觉结构类型、公式、统计图和影像专用执行器。
- 学习型 intent router。
- 根据真实长文档指标再决定 summary index。

### 4.3 Not needed

- RAPTOR / summary tree。
- query rewrite / multi-query。
- 新向量库、新消息队列、新微服务。
- adjacency 物化表；顺序和 parent membership 已足够运行时派生邻接窗口。
- 持久化 `context_text`。
- 第三种通用 structural chunk 层。
- 旧源文档内容迁移、旧 `document_source` 活动索引保留、长期双写或双路由。
- 修改现有 table/flow 的事实可信边界或放宽 fail-closed。

---

## 5. 冻结架构决策

### D1. Document IR v3 继续作为不可变事实源

Document IR 只保存解析器输出和确定性归一化后的事实：block/table/cell/figure、页码、顺序、bbox、原文和 parser provenance。

- 当前 Document IR v3 不持久化 PDF outline/bookmark，因此本期 annotation 不得重新打开源文件读取 outline，也不得生成 `native_outline`。
- MinerU/OCR 输出的标题级别属于 `parser_inferred:<backend>`，不能伪装成 `trusted_native`。
- 本期不为章节推断升级 `document_ir/v3`；章节结构放入独立派生层。
- table matrix 和 flow graph 仍以现有 exact parse/hash/review 合同为准。

### D2. Structure Annotation 是独立、版本化、可重建派生层

新增合同：

```text
document_structure_annotation/v1
  annotation_id
  source_document_id
  parse_run_id
  document_ir_hash
  ruleset_version
  annotation_identity_hash
  annotation_hash
  status = staged | verified | failed
  artifact_path
  metrics_json
  failure_code / failure_detail
  created_at / verified_at / failed_at

document_structure_node
  structure_node_id
  annotation_id
  node_kind = section | list_group
  parent_node_id
  label / level / path_json
  source_kind
  eligibility = parent_expandable | exhaustive_eligible | unresolved
  heading_block_id
  start/end page_order + unit identity
```

`source_kind` 不是锁死的三枚举，而是受合同约束的开放族：

- `parser_inferred:<backend>`
- `deterministic_numbered`
- `deterministic_chinese_numbering`
- `deterministic_bracket_heading`
- 后续新增的 `deterministic_*`
- `unresolved`

仲裁规则：

1. 多来源结论一致时记录全部 provenance，选择经过该 parser/stratum gold 验证的最高等级来源。
2. parser-inferred 与 deterministic 发生层级或范围冲突时，该冲突 branch 标记 unresolved；不得静默择一。
3. unresolved 是 per-section/per-span，不扩大成整篇文档不可用。
4. 只有通过对应 stratum gold 的 source kind 才能 `parent_expandable`；只有边界闭合且无 unknown unit 才能 `exhaustive_eligible`。

`native_outline` 放入 Later：只有未来把 outline 作为 parse fact 写入新的 IR schema、纳入 IR/hash/parse identity 并通过 artifact replay 后，才允许 annotation 使用；本期不升级 IR v3 来换取这一来源。

### D3. 三种 identity 解耦

当前 `parse_input_identity_hash` 包含 projection 版本，必须改为三层：

```text
parse_fact_identity
  = source file hash + parse policy + parser contract + IR schema

annotation_identity
  = document_ir_hash + annotation schema + ruleset version

projection_identity
  = document_ir_hash + annotation_hash + projection schema
    + chunk policy + lexical analyzer version + embedding identity
```

实施方式：

- 新增 `document_parse_runs.parse_fact_identity_hash`；旧 `parse_input_identity_hash` 只读兼容，不原地改变历史语义。
- 新增 `document_retrieval_projections` 记录 `projection_id/status/schema/identity/hash/counts/write_token`。
- `kb_documents` 新增 `active_retrieval_projection_id`，保留 `active_parse_run_id`。
- 新投影重建不重新解析 PDF；只有 parse fact identity 变化才新建 parse run。

### D4. Evidence child 是唯一索引和引用单位

child 边界：

1. body/heading/list 优先一 IR block/list item 一 source unit；
2. table 继续使用 caption/row/footnote 检索单位，结构答案必须 hydrate matrix slot；
3. figure/flow 不作为未经验证的 prose child；仍走 accepted graph adapter；
4. 单个 source unit 超 token cap 时按句子边界窗口化；单句仍超限才做带 overlap 的 token window；
5. 每个 window 保存 `source_unit_id/char_start/char_end/window_index/window_count`，可从 exact IR 重新校验。

Phase 0 用冻结集比较 oversized child cap `{256, 384, 512}` tokens；按 recall、关系保留、索引大小和延迟冻结一个全局默认。普通未超限 unit 不为了凑长度再次拆分。

### D5. Semantic parent 是关系，不是第三份索引

- parent 由同一 eligible section/list group 内连续 child 按有序边界组装。
- parent 不跨 section、table、list-group 或 parse run。
- parent 上限在 Phase 0 比较 `{1200, 1800, 2400}` tokens 后冻结。
- parent 不写独立 FTS/vector point；每个 child 持有 `semantic_parent_id` 和 `child_order_in_parent`。
- 运行时通过 `projection_id + semantic_parent_id` 读取有序 siblings 并组装 context。
- unresolved child 的 `semantic_parent_id=NULL`，只返回自身。

### D6. `search_text`、`evidence_text` 和运行时 context 分责

```text
search_text
  = 可信 section path / table caption / header context + evidence text
  用于 PG FTS、向量 embedding、rerank

evidence_text
  = 从 exact IR source unit 可重建的证据文本
  用于模型引用、quote validator、source preview

context_text
  = 运行时 section label + 有序 siblings + truncation marker
  不持久化，不允许作为 quote source
```

新增 `search_text_hash/evidence_text_hash`。兼容期 `chunk_text/text` 对外返回 `evidence_text`；任何调用者不得把 `search_text` 当引用原文。

表格 `evidence_text` 可以是从可信 caption/header/cell 组成的确定性序列化，但每段必须携带 exact source refs；“结构状态”等系统标签只能放 metadata/search context，不能伪装成原文证据。

### D7. Projection v3 独立激活

`document_retrieval_projections` 完整业务字段合同（SQL type、FK/check/unique/partial index 在 Gate 0 形成可执行 DDL）：

```text
projection_id PK
source_document_id
parse_run_id
structure_annotation_id
schema_version
projection_identity_hash
projection_hash
status = staged | verified | active | superseded | failed
write_token
chunk_count / parent_count / stats_json
failure_code / failure_detail
created_at / updated_at / verified_at / activated_at / superseded_at / failed_at
```

`kb_chunks` additive 字段：

```text
projection_id
structure_annotation_id
source_unit_id
semantic_parent_id
child_order_in_parent
window_index / window_count
evidence_text / search_text
evidence_text_hash / search_text_hash
section_path_json / structure_source_kind
```

PG `retrieval_chunks` 和 Qdrant payload 至少增加 `projection_id`、parent identity、双 hash；PG `chunk_tsv` 从 lexical-analyzed `search_text` 生成，Qdrant embedding 输入使用 `search_text`，返回给上层的 `text` 仍是 `evidence_text`。

active scope 从 `(doc_id, parse_run_id)` 升级为 `(doc_id, parse_run_id, projection_id)`。Qdrant 必须按这个三元组过滤，不能依赖旧 point 是否有 `is_searchable` 字段。

### D8. 统一 Document Retrieval Gateway

新增窄网关（实现时文件名可按现有 service 约定调整）：

```python
search(
    query,
    authorization_context,
    requested_scope,
    intent,
    candidate_budget,
    context_token_budget,
) -> RetrievedContextBundle

traverse_structure(
    selector,
    exact_document_scope,
) -> StructuralTraversalResult

fetch_evidence(
    exact_chunk_ids,
    exact_evidence_scope,
) -> EvidenceRecord[]
```

网关职责：

- 从可信调用上下文解析 actor/run/skill identity；`authorization_context` 不接受调用者自报的 `is_admin` 或裸 readable doc IDs；
- 在网关内部调用现有 ACL resolver，把 `requested_scope` 与用户可读文档、Skill binding、review run pinned scope 做交集，生成不可由普通调用者直接构造的 `ResolvedRetrievalScope`；
- 固定 exact active parse/projection；
- 调用 PG/Qdrant 低层 reader；
- child 级合并、rerank 和 parent 去重扩展；
- hydrate source refs；
- 返回统一 trace/receipt；
- deadline 到达时 fail soft，但不得绕过 evidence validation。

低层 index reader 保留，但只允许 gateway、index builder、diagnostic/repair 和 tests 调用。新增 AST/静态 allowlist 测试阻止新的生产旁路。

授权合同冻结为：

```text
AuthorizationContext
  kind = user_chat | mcp_user | skill_run | review_run | admin_diagnostic
  actor_user_id
  persisted_run_id / skill_version_id（适用时，由 DB 反查，不信任请求体）

RequestedScope
  requested_doc_ids / folder_ids / all_readable

ResolvedRetrievalScope
  authorization_scope_hash
  canonical_scopes[]
  approved_derived_scopes[]
  seed_scopes[]
  denied_requested_ids[]
```

`exact_evidence_scope` 是 D16 的同一 typed union：`CanonicalDocumentScope | ApprovedDerivedScope | SeedScope`。Canonical 必须携带 exact projection；approved-derived/seed 禁止携带 projection，必须携带各自 lifecycle identity/hash。每个 hit/chunk 在 gateway 边界映射到且只能映射到一个 tier；`tier_scope_mismatch`、`lifecycle_identity_mismatch`、`unexpected_projection_for_noncanonical`、`unclassified_evidence_tier` 均 fail closed。

空交集统一返回 `no_readable_scope`；请求中混入不可读 doc 不能扩大范围。每个消费者在第 7 节冻结它提供的可信 identity、附加 binding/pinned 限制和空 scope 行为。

### D9. Parent expansion 使用双预算

1. child retrieval 先完成全局排序；
2. 按 `semantic_parent_id` 去重；
3. 同时限制 parent 数量和 `context_token_budget`；
4. parent 内按 `child_order_in_parent` 读取；
5. parent 超剩余预算时，只返回围绕命中 child 的结构窗口；
6. 输出 `context_truncated=true`、included/omitted child ids；
7. 被截断 context 不能生成 completeness receipt。

模型可以看到 parent context，但 resolved claim 的 support 必须回指 evidence child，并通过 `evidence_text` exact span 校验；多 child 的答案按 D16 拆为多个原子 claim。

### D10. 四种执行范式

```text
semantic
  explicit clause anchor（若有）→ child hybrid recall → rerank → parent expansion → answerability

section_list_exhaustive
  anchor section/list → exact annotation traversal → all eligible units

table_matrix
  existing table resolver → exact matrix slots/caption/footnote

flow_path
  existing accepted graph resolver → exact nodes/edges/path
```

intent router 输出受限 enum：

```text
semantic | section_enumeration | list_enumeration |
table_lookup | table_matrix | flow_path | mixed | unknown
```

router 只做候选执行选择，不是安全边界：

- 用户明确引用带上下文的点号条款号（如“共识意见 6.3”“第 6.3.6 条”）时，gateway 在 exact active projection 内先读取编号边界完全匹配的 evidence child；`6.3` 不得匹配 `6.3.6` 或 `6.30`。该锚点只提高已授权 exact child 的候选优先级，混合检索仍作为补充，且锚点身份必须进入 trace；普通小数不得被猜测为条款号；
- section/list 的“全部”结论必须有完整性回执；
- table claim 仍必须通过 matrix guard；
- flow claim 仍必须通过 accepted graph guard；
- semantic/unknown 路径不得把局部 Top-K 表述成“全部”；
- mixed 各 adapter 独立取证，最后进入同一个 answerability/evidence gate。

### D11. 完整性回执必须可重放

本期只对 **exact single-document scope** 中可封闭证明的结构执行生成：

```json
{
  "contract_version": "document_structural_completeness/v1",
  "source_document_id": "...",
  "parse_run_id": "...",
  "document_ir_hash": "...",
  "structure_annotation_id": "...",
  "annotation_hash": "...",
  "projection_id": "...",
  "traversal_kind": "section|list|table|flow",
  "predicate": {},
  "expected_unit_ids": [],
  "returned_unit_ids": [],
  "missing_unit_ids": [],
  "empty_observed_unit_ids": [],
  "unknown_unparsed_unit_ids": [],
  "partial_unit_ids": [],
  "complete": true,
  "receipt_hash": "..."
}
```

- `empty_observed` 与 `unknown_unparsed` 必须分开；医疗表格中前者是源表空白，后者是解析未知。
- structural unit ID 必须能一一映射到 evidence child 或 exact IR unit；不能形成两套审计 ID 空间。
- 普通 semantic、fallback、deadline exceeded、unresolved、truncated 均不发 complete receipt。
- 独立 replay 脚本只读取 exact IR + annotation + projection contract，重新计算并逐 unit 比较。
- 当 readable/requested scope 含多于一个文档时，`section/list/table/flow` 可以分别返回带文档身份的局部证据，但本期必须返回稳定限制码 `multi_document_exhaustive_unsupported` 或请求用户缩小到单文档；不得签发 `complete=true`，不得使用“全部/完整/仅有这些”。
- 多文档 corpus-wide exhaustive 与 receipt envelope 明确属于 Later；没有逐文档 receipt、ordered scope hash 和 aggregate fail-closed 规则前不得提前开放。

### D12. CJK 词法和 rerank 由离线 ablation 决定，不默认塞入上线

CJK 方案不改旧 v2 生产链。v3 offline 比较：

- A：现有 `simple` tsvector 行为；
- B：从 `search_text` 确定性生成分隔的 CJK unigram/bigram lexical document；
- 向量输入在 A/B 中保持相同，避免混淆归因。

查询集必须包含药名、剂量、缩写、中文章节名、英文/数字混合等 lexical-hard 子集。只有 recall@36、最终 evidence recall@12 达到第 10 节机器阈值，且 PG 索引大小与写入耗时未超预算，B 才进入 active。

rerank 同样比较 off/on；它只重排 child candidate，不处理 parent context。超时或不可用时退化为 hybrid order，并记录 degradation；不得导致 exact lexical evidence 被丢弃。

### D13. 复用现有 ingest request/lease，不新建第二套任务系统

当前 `document_ingest_requests` 已经是 document 级单一非终态请求、lease epoch、stage receipt 和 fencing 的所有者；vNext 必须扩展它，不能再造 annotation/projection queue。

操作语义冻结为：

- `ensure`：按 `parse_fact_identity` 复用 exact verified parse run，再按 `annotation_identity`、`projection_identity` 逐层复用；只重建失效的派生层。
- `reparse`：无条件创建新的 `parse_run_id`，随后创建/复用与新 IR 匹配的 annotation 和 projection。
- `projection_repair`：必须指定 existing verified `target_parse_run_id`；不调用 parser，只重建 annotation（若失效）和 projection。
- `migration`：本次中间机 clean reset 不使用；只保留现有枚举兼容，不作为旧文档迁移入口。

新增 request 字段而不重载旧字段语义：

```text
requested_parse_fact_identity_hash
requested_annotation_identity_hash
requested_projection_identity_hash
target_structure_annotation_id
target_projection_id
```

`requested_identity_hash` 继续只读兼容旧请求；新请求和 worker 判断不得再把它作为 vNext 的跨层 identity。

现有线性 stage ledger 扩展为：

```text
request_created
parser_completed
ir_persisted
structure_annotated
retrieval_projection_built
local_projected
pg_staged
qdrant_staged
graph_staged
verified
activated
```

复用 parse/annotation 的 operation 也必须写该阶段 receipt，明确 `outcome=reused|built`、exact object ID 和输入/输出 hash；不得靠跳过阶段制造无法重放的 ledger。每个 durable write 沿用现有 `(lease_owner_token, lease_epoch)` fence 和 `projection_write_token`，stage receipt 的输入必须包含 exact parse/annotation/projection identity。

### D14. Version ID、稳定 source identity 与激活权威

- `parse_run_id`、`annotation_id`、`projection_id` 都是随机 version ID；identity hash 用于复用判定，version ID 用于隔离一次实际构建。
- `source_unit_id` 从 exact IR unit identity 确定性派生，在同一 parse run 内稳定。
- `kb_chunk_id` 包含 `projection_id + source_unit_id + window_index`，保证 staged/rebuild projection 不主键冲突。
- `semantic_parent_id` 包含 `projection_id + structure_node_id + parent_window_index`，只在同一 projection 内稳定；跨 projection 比较使用 source unit/structure identity，不比较 parent ID 字符串。
- `projection_hash` 覆盖有序 child IDs、双 hash、source refs、parent membership 和 annotation hash；不包含随机 write token。

唯一服务权威是 `kb_documents.(active_parse_run_id, active_retrieval_projection_id)`。激活继续沿用当前模式：在一个 PostgreSQL transaction 内锁 document row、重验 lease/receipt/三方一致性，标记 local/PG projection verified/searchable，再一次性切换两个 pointer 并关闭 request。Qdrant 不做第二次 visibility flip；所有 reader 先从 PostgreSQL 解析 exact active triple，再用 triple 过滤 Qdrant，所以 transaction 提交前 staged points 永远不可见。

rollback 同样只接受 exact verified `(parse_run_id, projection_id)`，在 document row lock 下切 pointer；若任一 local/PG/Qdrant identity/hash 不一致则拒绝。中间机 clean reset 后没有旧文档 projection 可回滚，这是已接受的数据边界，不得伪造 fallback。

### D15. Annotation/projection 状态机与 transaction write-set

状态转换冻结为：

| 对象 | 允许转换 | 禁止/失败语义 |
|---|---|---|
| annotation | `staged → verified`；`staged → failed` | verified immutable；failed 不可复活，只能新建 `annotation_id` |
| projection | `staged → verified → active → superseded`；`staged/verified → failed` | failed 不可 active；superseded 只有 rollback 校验通过才可重新 active |
| request | 沿用 `queued → running → success/partial/failed` | terminal request 不可再次写；retry 必须新 lease epoch 或新 request |

约束：

- annotation 的 verified identity 在 `(parse_run_id, annotation_identity_hash)` 上唯一，`annotation_hash` immutable；同 identity 重建出不同 hash 直接报 `annotation_nondeterministic`，复用只接受 `verified`。
- projection 以 `projection_id` 隔离版本，并为 `(source_document_id, parse_run_id, projection_identity_hash, status)` 建查询索引；普通 `ensure` 复用最新 exact verified，显式 repair 可创建同 identity/hash 的新 version ID/write token。若同 identity 在相同输入上生成不同 `projection_hash`，报 `projection_nondeterministic`，不得激活。
- `active_retrieval_projection_id` 必须 FK 到同一 `doc_id + active_parse_run_id` 的 verified/active projection；用 partial unique index 保证每文档至多一个 `status='active'`。
- annotation/projection 的 hash、counts、artifact path、verified timestamp 一旦 verified 不可更新。

activation transaction 的固定 write-set：

1. `SELECT kb_documents ... FOR UPDATE`，验证 current request、lease epoch、expected old pointers；
2. 重放 `verified` receipt，验证 local/PG/Qdrant exact counts/hash/parent relations；
3. 当前 active projection `active → superseded`（若存在）；
4. 目标 local/PG rows `staged → verified/searchable`，目标 projection `verified → active`；
5. 一次性更新 `kb_documents.active_parse_run_id + active_retrieval_projection_id + availability/index state`；
6. 写 activated receipt、关闭 request；
7. transaction commit 后 reader 才能解析出新 triple。

rollback 在同一 row lock/transaction 内执行相反 pointer/status 写入，但不会从 Qdrant/local 猜测缺失对象。稳定错误码至少包括：`annotation_identity_mismatch`、`projection_identity_mismatch`、`projection_not_verified`、`projection_scope_mismatch`、`projection_receipt_mismatch`、`stale_projection_writer`、`rollback_target_unavailable`。

stale writer/partial external write：lease loss 后不得删除其他 epoch 数据；以 write token 标记为 orphan，只有 repair/GC 在确认不被 active pointer、非终态 request、receipt 或 audit escrow 引用后才能清理。GC 规则和最短保留期在 Gate 0 冻结并用 clock-controlled tests 验证。

### D16. Canonical document 与非 canonical evidence tier 使用 typed scope union

所有检索 scope 不是一个“允许 NULL projection 的三元组”，而是显式 union：

```text
CanonicalDocumentScope
  doc_id + active_parse_run_id + active_projection_id
  eligible: semantic + parent + single-doc structural completeness

ApprovedDerivedScope
  doc_id + active collection/version identity + content_hash
  eligible: semantic only；无 parent、无 structural completeness

SeedScope
  doc_id + seed revision/content_hash
  eligible: semantic only；无 parent、无 structural completeness
```

给 no-source `kb_chunks`、PG 和 Qdrant payload additive 增加 `retrieval_tier` 与 `lifecycle_identity/hash`。clean reset 前对保留的 approved/seed 资产做确定性 backfill；来源或 active lifecycle 无法证明的行不得以 `legacy_doc_id + parse_run_id IS NULL` 继续 active，必须进入 manifest 的 `unclassified_dependency` 并阻断发布。

`fetch_evidence()` 按 union 分派 exact validator；任何 derived/seed hit 不得伪造 `parse_run_id/projection_id/section_path`。case/review 运行时继续把 evidence tier 写入审计合同。

### D17. Answerability v3 保持一条原子 claim 一个 exact support

本期不把 parent context 变成新的证据或放宽为未经验证的 multi-support synthesis。输出合同冻结为：

```text
AnswerUnit
  question_unit_id
  atomic_claims[]

AtomicClaim
  claim_text（本期继续采用 exact evidence quote 或现有允许的确定性投影）
  exactly_one support_chunk_id
  quote/span + exact projection scope
```

需要多个 sibling 的答案拆成多个 `AtomicClaim`；模型可用 parent context 决定选哪些 child，但每条 claim 仍只能由一个 evidence child 验证。只在两个事实之间需要新增医学桥接推理、且没有单一 exact support 时，返回两个受支持事实和 limitation，或 `insufficient_info`，不得把桥接句伪装成原文。真正的 composite-claim validator 放入 Later。

Gate 0 必须冻结 current v2 one-support contract 到 v3 schema 的映射；正例和失败测试覆盖：两个 sibling 均存在、缺任一 child、伪造 bridge、引用 search prefix、引用 context-only sibling、跨 projection support。

### D18. 开工审计后的实现冻结（Revision 3）

当前代码审计补齐以下可执行约束；这些约束覆盖前文中尚依赖 Phase 0 选择、含糊列定义或错误现状假设的部分：

1. IR v3 没有可靠 heading level。只有确定性编号规则可以推导层级；parser 仅给出无编号 heading 时只形成平级 boundary，无法闭合的 span 标记 `unresolved`，不得声称恢复 parser hierarchy。本期不升级 IR v3。
2. v3 使用项目内纯函数 `unicode_tokenizer/v1`：CJK code point、连续字母数字词、其他非空白符均生成带 exact char offset 的 token。child 默认 cap 为 384 tokens，单句仍超限时 overlap 为 48 tokens；parent cap 为 1800 tokens。tokenizer 名称、版本和参数进入 chunk policy identity，后续 ablation 只能用新 evidence 修改它们，不能由环境配置静默改变。
3. v3 `embedding identity` 必须同时包含 model、revision、dimension；缺任一字段以 `embedding_identity_incomplete` fail closed。词法写入和查询统一使用纯函数 `analyze_search_text()` 与固定 `cjk_lexical_analyzer/v1` identity。
4. `projection_repair` 只接受当前 `active_parse_run_id`：创建新 projection 后在 expected-old pair 校验下只切 projection pointer；非 active parse 返回 `projection_repair_target_not_active`，不得借 repair 隐式切 parse。
5. `document_structure_node` 必须有 exact `start/end page_number`、`start/end page_order`、`start/end source_unit_id` 和 `source_provenance_json`。`document_retrieval_projections` 必须有 immutable `artifact_path`。request 必须有 `expected_old_active_retrieval_projection_id`。
6. Gate 1 只做 additive schema 和 typed-tier backfill report；`unclassified=0` 前不启用 fail-closed v3 reader，避免 schema 阶段提前改变 v2 行为。
7. LinearRAG tri-graph 是 projection 派生物：entities、edges、builder、reader、cleanup、verify 全部携带 `projection_id`。一次 gateway request 只解析一次 active pointer，并把冻结 exact scope 传给 entity activation、passage retrieval 和 hybrid rescue。
8. Gateway 只拥有 scope、retrieval、parent expansion、trace/receipt；LLM answerability 与 exact-one support validator 继续由 dual-layer/runtime所有。`context_text` 永远不能绑定 evidence。
9. `pre_retrieve_kb` 当前无 query bulk-scan fallback 不可达，直接删除；不为死路径新增 `scan_units()`。case-only `index_case_chunks/search_case_hybrid` 保持精确 allowlist，不进入 document typed scope。
10. document-set 请求 IDs 必须与 `resolve_readable_kb_doc_ids(user_id)` 取交集；Skill KB 推荐入口必须认证、校验 authoring 权限并使用 readable scope。后台 content validation 用持久化可信上下文 `deployment_id + generation + owner_token/created_by`，执行时重验 deployment row，不伪造 admin。
11. 防绕行门禁除 import/call 外还扫描生产查询 symbol 内的 `FROM/JOIN retrieval_chunks`、用户查询型 `kb_chunks` table access 和本地 wrapper，按 `(file, enclosing symbol, called/table symbol)` 精确 allowlist。
12. MCP 迁移必须验收 typed result 的 `evidence_text`、score、child identity、source identity 和 receipt，不保留当前错误的 `chunk_text/score` 映射。

---

## 6. 数据清洁切换边界

### 6.1 不迁移什么

- 中间机历史 source-backed `kb_documents/files`；
- 其 dependent parse runs、IR DB rows/artifacts、`kb_chunks`；
- PG `retrieval_chunks` 中相应 `source_scope='kb'/'document_source'` rows；
- Qdrant 相应 doc/run/projection points；
- 依赖这些旧文档的 document-chat session、targeted derivation、distillation shell/result，可随文档域一起清理。

### 6.2 必须保留什么

- users、roles、permissions；
- system/model settings 与允许的模型注册；
- Skill/Method 定义、版本、运行时包；
- 无 source file 的 seed/approved derived KB，除非 dry-run 证明它属于待清理文档的派生资产；
- review/case 业务数据和 `source_scope='case'` 检索投影；
- 数据库、Redis、Qdrant 服务本身。

### 6.3 删除前硬门

实现一个只读 `--dry-run` reset manifest，列出：

- 精确 doc/file/run/projection/chunk/Qdrant point 数；
- FK dependent rows；
- 被 Skill/Method、published version、case/report 或 audit 引用的文档；
- 将保留的 no-source derived/seed docs；
- 将删除的对象存储/本地 artifact 路径；
- 所有 PostgreSQL FK 依赖，以及当前代码登记的 JSON/text semantic references；
- 每个依赖对象的唯一处置动作、处置后 resolver 和 rollback/restore 来源；
- `unclassified_dependency_count`；
- manifest hash。

依赖按动作分类，不能只报告一个总数：

| 依赖类型 | clean reset 动作 | 切换后硬条件 |
|---|---|---|
| `skill_kb_bindings` 等可重建引用 | 记录并删除指向旧 doc 的 binding；Skill/Method 定义和版本本身保留 | 必须依赖知识文档的验收 Skill 在重新上传后显式 rebind；零 dangling binding |
| `distilled_documents`、target result、document chat 等 source-derived 资产 | 随 source doc 精确删除 | 零 source_document/parse/projection dangling reference |
| `skill_versions` source IDs/JSON、`rule_asset_sources`、已发布规则/能力中固化的 source evidence | 先生成 audit escrow；运行时引用要么 rebind/re-publish，要么 fail closed，不自动改写已发布内容 | 必须验收能力从新文档重新派生、复核并发布；其余显式 blocked/degraded；旧审计仍可解析 |
| `evidence_capsules`、knowledge item source refs、finding evidence links、QC evidence 等历史证据 | 保留业务记录，并在删除 source/chunk 前冻结 immutable audit escrow | reset 后 evidence preview/validator 从 active source 或 escrow 二选一解析；不得 `chunk_not_found` |
| case/review 业务数据及 `source_scope='case'` | 保留 | reset 前后业务 count/hash receipt 一致，历史证据抽样与全量 identity resolver 通过 |
| no-source approved/seed KB | 保留，除非 provenance 证明是旧 doc 派生 | 保留清单与检索 smoke 通过 |

用户“历史文档可以不要”已授权放弃旧 source doc 及其派生内容，但不等于允许留下断引用，也不等于允许静默改变已发布 Skill/Method 的证据语义。reset 脚本必须按 manifest 顺序执行显式 delete/update，并在 transaction/外部索引补偿边界内可重放；本计划本身不授权实际删除。

dependency registry 至少覆盖当前实际 schema 中：Skill version 的 source 文档字段/JSON、`skill_kb_bindings`、`rule_collections.asset_doc_id`、`rule_asset_sources.kb_doc_id`、distillation/version/projection assets、document target/result、document chat/session/message source refs、evidence capsules、knowledge items、finding/evidence links、QC evidence、files、parse/IR/coverage/graph rows、local/PG/Qdrant projection。注册表生成后再用 PostgreSQL catalog 扫描所有指向 `kb_documents/files/document_parse_runs/kb_chunks` 的 FK；代码中未登记的 FK 或 semantic reference 一律计入 `unclassified_dependency`，数量非 0 即硬停。

### 6.4 Audit evidence escrow

历史 RAG 文档可以从 active document domain 删除，但保留的 case/review/rule/audit 不能依赖已删除 chunk 才能预览。删除前为仍被保留业务对象引用的 evidence 生成不可检索、不可参与新回答的 immutable snapshot：

```text
audit_evidence_snapshot/v1
  original doc/run/projection/chunk/source-unit identities
  evidence_text + text hash
  source locator/page/bbox（存在时）
  referencing object type/id
  snapshot hash + created_at + reset_operation_id
```

snapshot 只服务历史审计/preview/validator，不写 PG FTS/Qdrant，不获得 active/searchable 状态。preview 先解析 active exact evidence，找不到时只能按 referencing object + exact original identity 读取 escrow；hash 不符则 fail closed。对不需要保留的 document chat/target/distillation 派生对象直接删除，不为其制造 escrow。

### 6.5 Reset saga、维护窗口与恢复资产

clean reset 不是调用现有单文档 delete 的循环。新增带 `reset_operation_id` 的可重放 saga：

1. 在 disposable database/Qdrant/artifact clone 上生成并执行 manifest，完成 activation、Qdrant 删除、重新上传三类失败注入和 restore drill；
2. 中间机进入 **全应用写冻结维护窗**：入口返回维护状态，停止 backend/frontend 所有会产生业务写入的服务、全部 workers/schedulers，冻结 Redis queue；不是只暂停 document-RAG。共享 PostgreSQL/Qdrant 上的 user/permission/Skill/case/review/case-vector 等写入一律不可发生；本期不设计 WAL/delta replay。
3. 排空或冻结现有 job 后，用两次稳定性探针证明：无应用 writer connection/transaction、Redis queue 无消费变化、PostgreSQL 业务表 revision/count 与 Qdrant 各 `source_scope` point IDs 不再变化；不满足则硬停。
4. 在写冻结成立后生成数据库一致性快照、Qdrant snapshot/point manifest、artifact manifest 和代码/config digest，并实际验证 restore；snapshot 之前和恢复完成之前不恢复任何业务写入。
5. 用 offline maintenance runner 生成 audit escrow 并全量验证 resolver；
6. PostgreSQL transaction 内把 reset cohort 设为不可检索、清空 active pointers、处理 FK/binding/semantic refs，并写 reset ledger；
7. 按 ledger 幂等删除 PG/Qdrant projection 和 artifacts；外部删除失败则保持全应用维护，不提交“完成”，重试时按 receipt 继续；
8. 部署/激活 vNext，重新上传验收 corpus，重建必要 binding/derived capability，通过 Gate 7；
9. 完成 DB/Qdrant/非文档资产前后 hash、queue 和所有 smoke 后才恢复应用写入并关闭维护；进入观察窗后再销毁恢复快照。

删除前的真实 rollback 是在全应用写冻结下恢复已演练的 DB/Qdrant/artifact snapshot 并回到原代码/config；因为 snapshot 后业务写入数被强制为 0，整体 restore 不会回退新的非文档业务。不能只切 v2 flag。重新上传成功且旧数据物理删除后，代码回退必须仍能读取 v3，或连同已验证 snapshot 整体恢复；否则只能称 forward recovery，不能称 rollback。

---

## 7. 消费者迁移清单

### 7.1 交互式、工具和 MCP

- `document_grounded_chat_service.py`：使用 gateway 的 semantic/structural bundle；保留现有 answer projection 和 source preview。
- `document_dual_layer_rag_service.py`：迁移当前 `search_kb_hybrid` 与 `search_document_source_hybrid` 所有普通/approved/source/rescue 分支，成为 answerability/orchestration 消费者，不再拥有底层查询分叉。
- `tool_runtime/search_skill_kb_tool.py`：V2 和 fallback 都进入 gateway；不得 fallback 直调 hybrid。
- `llm/chat_tools.py`：Chat KB search 进入 gateway。
- `mcp/tools.py`：MCP search 进入 gateway，继续使用现有 ACL resolver。
- `kb_service.py`：bound-document lexical lookup 和 Skill 推荐不得直调 FTS；分别进入 gateway 的 bounded search/typed scan，或作为明确的 admin diagnostic allowlist（必须逐 symbol 冻结，不能整文件放行）。

### 7.2 医疗 Skill / case review

- `graph/nodes/pre_retrieve_kb.py`：查询型预检索进入 gateway；无 query 的 bulk source loading 使用 gateway 的 `scan_units()`，不伪装成 Top-K search。
- `graph/nodes/retrieve_evidence.py`：使用 child evidence candidates；parent 只作为推理 context，最终 evidence 仍绑定 child。
- 当前 live/shadow LinearRAG 不下线：它作为 gateway 内部可选 candidate provider 接入 exact typed scope，只返回 child candidate IDs/score/meta；其 hybrid fallback 也留在 gateway 内，消费者不能直接调用 `search_kb_linearrag_with_meta()`。
- 保持 `insufficient_info` / evidence-blocked 核心不变量，不因 parent context 放宽证据门。

### 7.3 派生知识与发布校验

- `document_targeted_derivation_service.py`：普通定位用 gateway search；“全篇/全部”任务改用 Document IR/structure scan + coverage，不依赖 Top-K。
- `content_deployment_service.py`：只读验证查询使用 gateway，但不需要 parent expansion 时显式配置最小 budget。
- approved derived KB 仍是独立 evidence tier；它可以通过 gateway 参与 hybrid，但没有 Document IR 时不伪造 section parent 或 completeness。

### 7.4 不属于生产检索旁路的 allowlist

- index builder / repair / integrity checker；
- admin raw index diagnostics；
- source preview 通过 exact chunk ID 读取；
- tests 和离线 acceptance scripts。

### 7.5 全量消费者清单和防绕行生成方式

Gate 0 不以这份手写清单为最终真相，而是从以下低层模块的 import/call graph 生成机器清单：

```text
app.retrieval.pg_qdrant_stack
app.retrieval.pg_fts
app.retrieval.vector_qdrant
app.retrieval.linearrag.*
```

当前已知 production call sites 至少包括：`llm/chat_tools.py`、`mcp/tools.py`、`graph/nodes/pre_retrieve_kb.py`、`graph/nodes/retrieve_evidence.py`、`services/document_dual_layer_rag_service.py`、`document_targeted_derivation_service.py`、`tool_runtime/search_skill_kb_tool.py`、`content_deployment_service.py`、`kb_service.py`，以及它们调用的 `search_document_source_hybrid`/LinearRAG wrapper 与 lexical rescue。

静态 Gate 禁止 gateway/builder/repair/diagnostic/test allowlist 之外的生产模块 import 上述低层 package 或调用其 exported search symbol，而不是只匹配三个函数名。allowlist 每项必须写 exact file + symbol + 用途 + 为什么不承载用户检索；整目录、通配文件和“legacy compatibility”不能成为理由。运行 trace 再反向校验每个真实入口的 `retrieval_contract_version=v3` 和 `authorization_scope_hash`。

调用者授权输入冻结如下：

| 入口 | 可信 identity 来源 | 额外 scope 限制 | 空 scope |
|---|---|---|---|
| Chat / document chat | 已认证 `actor_user_id` | requested/referenced docs ∩ readable docs | `no_readable_scope` |
| MCP | MCP auth user | requested docs ∩ readable docs | 空结果 + 稳定 limitation |
| Skill/Default Agent tool | persisted run + actor + published skill version | readable docs ∩ enabled skill bindings ∩ run pinned scope | fail closed，不退到全库 |
| case review graph | persisted review run/case owner + skill version | run 的 frozen KB scope | finding `insufficient_info/blocked` |
| targeted derivation | actor + exact source document | readable exact source，exhaustive 仅单文档 | stop/needs clarification |
| content deployment / KB admin | 已认证 publisher/admin action | exact validation cohort；不继承 admin 到普通调用 | validation failed |

retry/resume 必须从 persisted run 重新解析同一 actor/scope，而不是信任旧请求体中的 doc IDs；权限已收窄时以新权限 fail closed，并记录 scope hash 变化。

---

## 8. 实施阶段、依赖与退出 Gate

### Phase 0 — 冻结事实、gold、baseline 与参数决策

1. 保存当前 commit、配置、数据库 aggregate 和完整进程 receipt。
2. 先归因并关闭当前 `test_document_grounded_dual_layer_rag` 的 5 个 baseline failures；修复必须单独提交/评审，不混入 vNext 行为。
3. 构建冻结评测 manifest：
   - 已知失败：补齐中间机会话 `2bf1e9e1-91d5-4224-b083-91395143070d` 的 session API、persisted message、run trace/events、exact document/parse identity 后，冻结 question/expected evidence/answer；无法取齐则标 `observed_unverified`，不计入机器 Gate；
   - v2 通过集：当前 document chat/KB search 的既有通过 fixtures；
   - 日常查询采样；
   - lexical-hard 子集；
   - structure gold：编号章节、中文编号、`【适应症】`、列表、复杂表格、accepted flow、无结构长 prose、冲突标题。
4. 评测 manifest 固定至少 120 个 query：ordinary fact 30、lexical-hard 20、cross-paragraph 20、section/list 15、table 15、flow 10、negative/unresolved 10；同一 query 可有多个标签但只占一个主 stratum。样本不足时 Gate 0 不得降低数量，必须补 fixture 或缩小宣称支持的 stratum。
5. 结构样本按 parser backend、文件类型、版式、语言和结构体例分层；每个 supported stratum 至少 3 份，少于 3 份则全量纳入并标记 `insufficient_stratum`，该 stratum 不能 active。gold 记录 exact source unit IDs、expected evidence children、expected structural set 和 negative limitations。
6. 运行 child/parent 参数 grid、CJK ablation 和 rerank ablation；使用第 10 节固定协议和机器选择规则，冻结 raw result、aggregate、config digest 与选择理由 JSON。
7. 冻结 D2-D17 的完整 DDL/constraint、状态转换、API、error code、trace、answerability 和 receipt JSON schema；不得只冻结 D2-D12。
8. 生成实际 retrieval import/call graph、reset dependency registry 和当前 Dify/session evidence receipt。

**Gate 0：** baseline 0 failure；gold 经过人工对原文件核对；D2-D17 无核心 TBD；consumer/dependency `unclassified=0`；ablation 脚本给出确定选择或明确排除 n-gram/rerank。未满足则不进入生产代码主体。

### Phase 1 — Identity 解耦与 additive schema

1. 增加 parse fact identity，不改写旧字段语义。
2. 新增 structure annotation/projection tables 和 `kb_documents.active_retrieval_projection_id`。
3. 给 ingest request 增加三层 requested identity、target annotation/projection，扩展线性 stage ledger；不改变旧字段语义。
4. 给 `kb_chunks`、PG `retrieval_chunks` 增加 projection/parent/dual-text 字段与索引。
5. 给 approved-derived/seed 增加 typed lifecycle identity/hash；无法分类的旧 NULL-parse 行保持 inactive。
6. Qdrant payload/filter 支持 projection ID、typed tier/lifecycle 和双 hash。
7. 更新 SQLAlchemy table、`init_pg_tables()` migration 和新库/旧库两条路径，落实 D15 全部 FK/check/unique/partial index。
8. 新 schema 默认不改变现有 v2 reader/writer。

**Gate 1：** 新旧库 migration 测试、FK/check/index、重复执行幂等、旧 reader 回归全部通过；`ensure/reparse/projection_repair` 的 identity/reuse/ledger 状态机测试通过；schema 上线但行为不变。

### Phase 2 — Structure Annotation v1

1. 实现从 exact IR 构建 annotation artifact/DB projection 的纯函数。
2. 实现 parser-inferred/deterministic_* provenance 和冲突仲裁；本期没有 `native_outline`。
3. 实现 section、list-group 边界与 per-span unresolved。
4. 实现 hash、ruleset version、loader/replay validator。
5. 对 gold corpus shadow 构建，不写 active projection。

**Gate 2：** 冻结 gold 中所有 `resolved` unit 错 parent 数为 0；每个 supported structure-bearing stratum 的 resolved unit coverage ≥90%，两个已知验收文档为 100%；不支持 stratum 保持 unresolved/flat，不得靠降级刷准确率。

### Phase 3 — Projection v3 child/parent/dual text

1. 重构 `document_retrieval_projection_service.py`，保持唯一 canonical builder。
2. 语义边界 child、oversized window source offsets、parent membership。
3. dual text、双 hash、projection identity/hash。
4. local/PG/Qdrant staging 使用 projection ID，不覆盖 v2 rows/points。
5. 三方验证扩展为 ID、双 hash、parent relation、source refs 一致。
6. evidence reload 从 exact IR 重建并校验。

**Gate 3：** 所有 gold 文档的 eligible IR unit 均为 returned/excluded-with-reason；无静默丢失；三方 mismatch=0；search prefix 不进入 evidence quote。

### Phase 4 — Unified Gateway 与 general semantic retrieval

1. 实现 gateway、candidate/bundle contracts 和 ACL/exact scope。
2. PG/Qdrant child recall、RRF/score、可选 rerank。
3. parent 去重扩展、token budget、structural window、truncation trace。
4. 实现 `AuthorizationContext + RequestedScope → ResolvedRetrievalScope` 和 typed evidence-tier union。
5. answerability 按 D17 输出多个原子 claim，每条 support 必须绑定一个 child evidence。
6. 加入 deadline、embedding/rerank degradation 和 no-result semantics。
7. 对显式条款号加入 exact active-projection child anchor，并验证编号边界、普通小数负例、trace 和 semantic fallback。

**Gate 4：** known failure 修复；v2 pass set 0 回归；gold evidence candidate recall@36=100%、model evidence recall@12=100%；错误 cross-doc/cross-projection expansion=0；p95/size 满足第 10 节预算。

### Phase 5 — Section/list exhaustive 与统一 structural receipt

1. 扩展 intent router 的 section/list/exhaustive enum。
2. 实现 exact section/list anchor 和遍历；多 anchor 歧义时澄清。
3. 把现有 table/flow result 包装为共同 structural result/receipt，不重写可信执行核心。
4. 实现四分/partial completeness receipt 和独立 replay script。
5. answer guard 禁止无 receipt 的“全部/完整/仅有这些”表述。
6. 多文档 exhaustive 固定返回 `multi_document_exhaustive_unsupported/needs_clarification`，不得签发 complete receipt。

**Gate 5：** section/list/table exhaustive gold 的集合相等 100%；empty/unknown/partial 语义 100% 正确；随机抽样 receipt replay 逐 unit 一致；semantic fallback 不产生 complete receipt。

### Phase 6 — 所有消费者迁移与防绕行

1. 按第 7 节逐一迁移，保持每个消费者原有 ACL、evidence tier 和失败语义。
2. `pre_retrieve_kb` 的 bulk scan 与 query search 分开，不把 800 chunk list 继续伪装成检索。
3. `search_skill_kb_tool` fallback 不再绕过 gateway。
4. 从低层 retrieval package 的 import/call graph 生成消费者清单，迁移 `kb_service`、`document_source` wrapper、lexical rescue 和 LinearRAG live/shadow；增加 exact-symbol allowlist 和 runtime trace `retrieval_contract_version/authorization_scope_hash`。
5. 更新 API/frontend type 仅限需要展示 limitation/receipt/trace 的字段；不做 UI 重设计。

**Gate 6：** 静态扫描零未授权旁路；各入口 trace 抽样 100% 为 vNext；权限、case evidence、approved knowledge、文档问答回归通过。

### Phase 7 — Clean cutover、真实重建与中间机发布准备

1. 本地用新上传的验收文档跑完整 ingest→annotation→projection→QA，不删除本地历史数据。
2. 在 disposable DB/Qdrant/artifact clone 执行 reset saga、三类失败注入、全应用写冻结验证和 restore drill；不通过不得碰中间机。
3. 生成中间机 reset dry-run manifest/dependency registry，要求 `unclassified=0`；单独取得精确 delete/deploy 授权。
4. 发布 additive schema/code，保持 vNext inactive；运行环境探针。
5. 进入全应用写冻结维护窗，停止所有 app writers/workers/schedulers，冻结 queue；用稳定性探针证明 snapshot 后共享 PostgreSQL/Qdrant 写入数为 0。
6. 在冻结后创建并验证 DB/Qdrant/artifact/代码配置恢复资产；生成/验证 audit escrow。
7. 执行 reset saga，将旧 document cohort 先 tombstone 再按 ledger 清理，不动 case points 与非文档域数据。
8. 激活 vNext gateway/builder，重新上传至少：PPI 指导原则、咽喉反流专家共识、药品说明书 bracket-heading 样本、编号指南、DOCX/MD、结构失败样本。
9. 按 manifest 对必须验收的 Skill/Method 重建或 rebind 新 source evidence；不需要的旧 source-derived 能力保持显式 blocked/degraded，不伪装 active。
10. 逐文档验证 active parse/projection、PG/Qdrant/local、一致性、四种执行范式、历史 evidence preview、非文档资产 hash 和浏览器 UI；Gate 7 全过后才恢复全部应用服务/写入。
11. 观察窗内保留可恢复 snapshot；销毁 snapshot 属于单独 destructive 授权。

**Gate 7：** disposable restore drill 和全应用 write-quiesce drill 已通过；snapshot 后到恢复写入前共享 PostgreSQL/Qdrant 业务写入数=0；中间机不存在旧 source-backed/document_source 活动数据、dangling reference 或 unclassified dependency；audit escrow 全量 resolver 和历史 preview 抽样通过；所有重新上传文档 active/searchable；必须验收的 Skill/Method binding 已重建且实际运行成功；known failure 正确；非文档资产前后 hash/point IDs 一致、全功能 smoke 通过；Codex closure review 0 P0/P1。

---

## 9. 测试矩阵

### 9.1 单元测试

- annotation：各 deterministic_*、parser provenance、冲突、局部 unresolved、hash/ruleset。
- child：block/list/table 边界、oversized sentence/token window、char offsets、稳定 ID。
- parent：同 section grouping、边界禁止、排序、去重、token budget、truncation。
- dual text：section prefix 只在 search，quote 只能落 evidence。
- identity：parse/annotation/projection 任一版本变化只失效正确层。
- lexical analyzer：中英数字、药名、剂量、缩写、空查询、超长查询。
- router：semantic/section/list/table/flow/mixed/unknown 与注入错误标签。
- receipt：returned/missing/empty/unknown/partial、hash、replay。
- evidence validator：wrong parse/projection/hash/source unit 全部拒绝。
- state machine：每个 D15 合法/非法转换、resume/reuse、nondeterministic hash、stale writer/GC。
- answerability v3：多 atomic claim、每 claim exactly-one support、缺 child、伪造 bridge、context/search prefix 不可作 support。
- multi-document exhaustive：任一多文档 scope 都不产生 complete receipt，answer guard 禁止完整性措辞。

### 9.2 PostgreSQL/Qdrant 集成测试

- v2 与 staged v3 共存时只返回 active projection。
- projection activation/rollback 不产生 cross-match。
- local/PG/Qdrant chunk ID、dual hash、parent identity 一致。
- Qdrant 必须按 doc/run/projection triple filter。
- PG FTS 使用 lexical document，但返回 evidence text。
- embedding/rerank 超时后 lexical fallback 仍受 exact active scope。
- 并发 projection build、lease loss、retry、partial write 和 stale token。
- canonical/approved-derived/seed/staged/superseded/deleted 混合 scope union；derived/seed 永不生成 parent/receipt。
- activation/rollback transaction write-set 和 pointer/status/partial unique consistency。

### 9.3 消费者回归

- document chat 单文档/多文档。
- Default Agent `search_skill_kb`。
- MCP/chat tool KB search。
- case `pre_retrieve_kb/retrieve_evidence`。
- targeted derivation 普通定位与 exhaustive scan。
- approved derived knowledge tier。
- source preview/citation locate。
- Chat/MCP/Skill/review/target/admin 的 forged doc ID、disabled binding、folder scope、权限收窄后的 retry；全部按第 7.5 节 fail closed。
- `kb_service`、`document_source` wrapper、lexical rescue、LinearRAG live/shadow 都产生 v3 trace，AST/import scan 零旁路。

### 9.4 真实端到端

每个支持型问题同时验证：

- 正确答案；
- exact child source；
- parent context 是否正确且未污染 quote；
- exact active parse/projection；
- trace/route/latency；
- completeness receipt（仅适用时）。

失败型问题验证：

- unresolved heading；
- ambiguous section；
- non-matrix-safe table；
- unreviewed/rejected flow；
- oversized truncated parent；
- embedding/reranker failure；
- stale projection；
- deleted/missing source artifact。

### 9.5 Reset/restore 专项

- 用当前 schema 的 FK catalog + semantic registry 生成 manifest，注入一个未登记 reference 时 `unclassified_dependency>0` 并硬停。
- audit escrow snapshot/hash/ACL/preview；删除 active chunk 后历史 case/review/QC 仍能按 exact identity 解析，篡改 snapshot 必须失败。
- reset saga 在 PostgreSQL tombstone、PG delete、Qdrant delete、artifact delete、vNext activation、reupload 各阶段 crash 后幂等 resume。
- disposable clone 在 maintenance 前创建/更新 user、permission、Skill、case/review 和 `source_scope='case'` point 作为 marker；进入 write freeze 并取 snapshot 后，所有共享 PG/Qdrant 写入口/worker/scheduler 的写请求必须被拒绝或不再消费，连续稳定性探针证明业务 row revision/hash 和 point IDs 变化数=0。
- 在 activation、Qdrant delete、reupload 三个规定故障点整体 restore；恢复旧代码/config 后，maintenance 前 marker 与 document retrieval 都实际可用，DB/Qdrant 一致；不存在“snapshot 后成功写入又被 restore 回退”的样本。
- maintenance 期间全应用写入拒绝；必要的只读探针只用 read-only 连接。关闭 maintenance 前运行 Gate 7 和非文档全功能 smoke。

---

## 10. 量化验收预算

### 10.1 正确性

- 冻结 gold resolved parent 归属错误：0。
- known failure evidence candidate recall@36：100%；rerank/model evidence recall@12：100%。
- v2 通过集新增失败：0。
- section/list/table exhaustive 集合相等：100%。
- accepted flow path gold：100%；untrusted flow 结构结论：0。
- quote 不属于 evidence_text：0。
- cross-doc/cross-parse/cross-projection evidence：0。
- 三方 identity/hash mismatch：0。

### 10.2 覆盖

- supported structure-bearing stratum resolved unit coverage ≥90%。
- known failure documents resolved unit coverage=100%。
- 每个 excluded/unresolved unit 均有 reason code；静默丢失=0。

### 10.3 性能与容量

- interactive semantic 默认 `candidate_budget=36`、rerank/model child budget=12、`max_expanded_parents=4`、`context_token_budget=3200`；消费者不得自行放大，改变预算需重新跑 Gate 0。
- interactive retrieval 必须保持现有 3.5s hard deadline。
- 同一冻结查询集 p95 retrieval latency 不高于 v2 baseline 的 1.25 倍，且绝对值不超过 3.5s。
- parent context 不超过调用者显式 token budget；无 budget 的调用拒绝启用 expansion。
- 同 corpus 的 v3 PG+Qdrant 总索引占用不超过 v2 的 2 倍；若超过，停止并重新检查 child/window/analyzer，而不是扩大预算。
- CJK analyzer 只有 lexical-hard recall@36 相对 A 至少提升 5 个百分点、全体 recall@36 退化不超过 1 个百分点、PG index 增量≤50%、同 corpus build time≤A 的 1.5 倍才 active。
- rerank 只有 precision@12 至少提升 3 个百分点、recall@12 退化不超过 1 个百分点，且 p95 仍满足 hard deadline才 active；否则保持 off。

这些预算只针对冻结同 corpus 对照；不拿文档数量变化伪装索引膨胀或性能退化。

### 10.4 固定实验协议和机器判定

- 使用 Phase 0 的 ≥120-query frozen manifest；每个 query 保存 gold evidence IDs/set、route、negative limitation 和主 stratum。
- 记录 commit、dirty-worktree digest、数据库 corpus manifest、parser/annotation/projection/embedding/rerank/model/config digest、硬件/OS 和进程清单。
- 每个配置先 5 次不计分 warmup，再对每个 query 做 5 次 measured retrieval；正确性/recall 以确定性候选集合计一次，latency 以全部 measured run 计算。
- retrieval 计时从 gateway 接收请求到 child recall、rerank、parent hydration、source validation 完成；不含最终 LLM answer generation。另记录 embedding、PG、Qdrant、rerank、hydrate 分段 timing。
- warm-cache p95 是主比较；另做服务重启后的单轮 cold pass，任何 interactive 请求仍不得突破 3.5s hard deadline。
- child cap `{256,384,512}` 选择满足所有 correctness Gate 后索引最小且 p95 最低者；parent cap `{1200,1800,2400}` 选择能覆盖全部 multi-child gold、且在 3200 runtime budget 内截断最少的最小值。若无候选满足，Gate 0 失败，不临时扩大搜索空间。
- ablation 和 Gate script 输出 `raw.jsonl`、`aggregate.json`、`config-digest.json`、`verdict.json`，并以 exit code `0=pass, 2=metric_fail, 3=invalid_manifest, 4=environment_drift` 收口；连续两次完整运行的指标差异必须在 latency ±10%、recall/precision ±1 个百分点内，否则标环境不稳定并停止决策。

---

## 11. 可观测性与审计

每个 projection：

- IR/annotation/projection schema、identity/hash；
- child/parent 数、oversized windows、unresolved/excluded 数；
- per source_kind/stratum coverage；
- PG/Qdrant counts、双 hash mismatch；
- build/embedding/index duration 和 size。

每次检索：

- `retrieval_contract_version`；
- readable doc scope 和 exact active triples（日志中只记录内部 ID，不记录全文）；
- intent/route；
- lexical/semantic/rerank candidate IDs/scores；
- parent expanded/truncated/omitted IDs 与 token 数；
- answerability、degradation、deadline；
- completeness receipt hash（若有）。

告警：

- active projection 三方 mismatch；
- wrong projection point 命中；
- quote validation failure；
- completeness replay mismatch；
- vNext consumer bypass；
- unresolved coverage 超 Gate；
- retrieval deadline/embedding/rerank 连续退化。

release-critical 阈值和动作冻结为：

| 信号 | 阈值/窗口 | 自动或发布动作 | owner/解除条件 |
|---|---|---|---|
| 三方 mismatch、wrong projection、quote failure、receipt replay mismatch | 任意 1 次 | 阻止 projection activation；已上线则关闭对应 structural route/进入 maintenance | release operator；修复后全量 integrity/replay 0 mismatch |
| 未授权 low-level bypass | build/部署扫描任意 1 个 | CI/发布失败 | code owner；AST/import scan=0 |
| interactive deadline exceeded | ≥20 样本时 5 分钟窗口 >1%，或连续 3 次 | 停止 rollout；超过 10% 进入 rollback/maintenance | release operator；连续 30 分钟 <1% |
| embedding/rerank degradation | 15 分钟 >5% 告警，>10% 停止 rollout | 保持 lexical/hybrid fail-soft，但禁止扩大 timeout | runtime owner；连续 30 分钟 <5% |
| supported stratum unresolved coverage | 低于 Gate 2 阈值 | 不激活该 source kind | ingest owner；重新跑 gold 达标 |

Gate 0 必须核对中间机现有 telemetry/alert sink。若没有可配置告警平台，本期至少落结构化 audit counter，并由发布验证脚本在 canary/观察窗轮询同一阈值；缺少任何 release-critical signal 的可查询来源即部署阻断，不假设平台能力。

---

## 12. 安全、权限与证据约束

- ACL/readable scope 必须在任何 PG/Qdrant 查询和 parent expansion 之前确定。
- parent expansion 不能跨 doc/run/projection，也不能读取不可见 sibling。
- `search_text` 中的 section metadata 只来自当前可见文档；不返回给 citation preview。
- 所有医疗 finding 继续遵守现有 evidence binding/blocked invariant。
- 结构回执只证明“指定 exact scope/selector 的单位覆盖”，不证明医学结论正确。
- reset manifest 不写入文件正文、密钥或用户敏感内容；只记录 ID、hash、counts 和依赖类型。
- audit escrow 含历史 evidence text，访问权限继承 referencing case/review/rule 对象并记录审计；不得被 gateway 检索、不得出现在普通日志/manifest，保留期随业务审计记录而不是随 active 文档。
- 不配置、路由或保留项目禁止的模型/供应商。

---

## 13. 回滚

开发/本地回滚：

- vNext schema additive；关闭 gateway flag 返回 v2 reader。
- staged v3 projection 不删除 v2 数据。
- active projection pointer 可切回已验证的旧 projection；不回退 Document IR。

中间机 clean cutover 后：

- 物理删除前必须已经通过 disposable restore drill，并持有已验证的 DB/Qdrant/artifact/代码/config snapshot；观察窗结束前不销毁。
- reset/重传任一步失败：保持全应用 write-freeze maintenance，按 reset ledger 幂等重试；若无法 forward recover，则在确认 snapshot 后业务写入数=0 后整体恢复 snapshot 和旧代码/config，不能只切 reader flag。
- 若旧文档已删除但 v3 新 corpus 已完整：代码回退只有在目标代码经验证能读 v3 时才允许；否则恢复完整 snapshot，或继续 forward fix。
- audit escrow 和非文档域数据必须在 forward recovery/restore 两条路径都可解析；reset 前后生成计数/hash/resolvability receipt。
- 用户授权放弃历史 active 文档，不等于放弃观察窗内的灾难恢复资产；观察窗结束后的 snapshot 销毁另行授权。
- 任何稳定性探针发现 snapshot 后共享 PG/Qdrant 有非 reset-ledger 写入，禁止整体 restore 和继续删除，先停下重新建立恢复点；本期没有选择性 WAL/delta replay fallback。

不可接受的回滚：

- broad 删除整个数据库/Qdrant collection；
- 删除 case points；
- 从旧 chunk 反推 IR/annotation；
- 开启长期双写掩盖问题；
- 将 `search_text` 当作证据文本恢复服务。
- 把“旧数据已删后切回 v2 flag”描述成可用回滚。

---

## 14. 预计生产修改范围

Backend core/schema：

- `backend/app/core/database_pg.py`
- `backend/app/services/document_ingest_contract.py`
- `backend/app/services/document_version_scope_service.py`
- `backend/app/services/canonical_ingest_service.py`

Structure/projection：

- 新增 structure annotation service/contract/repository（实现前冻结最终文件名）
- `backend/app/services/document_retrieval_projection_service.py`
- `backend/app/services/document_ir_repository_service.py`
- `backend/app/services/document_structural_qa_guard.py`
- `backend/app/services/document_structural_qa_adapter.py`

Retrieval/runtime：

- 新增 unified retrieval gateway（实现前冻结最终文件名）
- `backend/app/retrieval/pg_fts.py`
- `backend/app/retrieval/vector_qdrant.py`
- `backend/app/retrieval/pg_qdrant_stack.py`
- `backend/app/services/document_dual_layer_rag_service.py`
- `backend/app/services/document_grounded_chat_service.py`

Consumers：

- `backend/app/services/tool_runtime/search_skill_kb_tool.py`
- `backend/app/llm/chat_tools.py`
- `backend/app/mcp/tools.py`
- `backend/app/graph/nodes/pre_retrieve_kb.py`
- `backend/app/graph/nodes/retrieve_evidence.py`
- `backend/app/services/document_targeted_derivation_service.py`
- `backend/app/services/content_deployment_service.py`

API/frontend：

- 仅在现有 answer/source contract 上 additive 增加 limitation、truncation、receipt summary；不做页面重设计。
- 具体文件必须在实现前根据实际生产调用再次 `rg`，不得按计划清单盲改。

Scripts/tests：

- projection integrity/replay/reset dry-run/ablation/acceptance scripts；
- unit、PG/Qdrant integration、browser E2E 和冻结 fixtures。

---

## 15. 主要风险与硬停

1. **错误章节传播：**任何 resolved 错 parent 都会把错误上下文扩散到多个问题；Gate 2 发现 1 个即停止对应 source kind active。
2. **消费者漏迁移：**静默走旧路径会让同一文档在不同入口表现不同；Gate 6 未清零旁路不得切换。
3. **双文本混用：**模型引用 search prefix 会制造伪证据；任何 quote validator 漏洞为 P0。
4. **projection identity 不完整：**Qdrant 若仍只按 doc/run 过滤可能命中 staged point；三元 scope 未完成不得上线。
5. **完整性过度声明：**普通 Top-K、truncated、unknown 发 complete receipt 为 P0。
6. **clean reset 误删：**manifest 出现非文档域表、case point、未决 Skill/Method source dependency 时立即停止。
7. **baseline 不干净：**现有 5 个 dual-layer test failure 未关闭前不得把 vNext test 结果用于发布判定。
8. **三次动作不改善指标：**同一 recall/latency/coverage 指标连续三次调整无改善时停止调参，回查 root cause。

---

## 16. 交付与评审 Gate

| Gate | 交付物 | 通过条件 |
|---|---|---|
| G0 | baseline、gold、参数/ablation、冻结合同 | 0 baseline failure，D2-D17/consumer/dependency 无未决项 |
| G1 | additive schema/identity | 新旧库 migration + 行为不变 |
| G2 | Structure Annotation | resolved 零错，coverage 达标 |
| G3 | Projection v3 | unit coverage + 三方一致 |
| G4 | semantic gateway | known failure 修复、0 回归、性能达标 |
| G5 | structural exhaustive/receipt | set equality + replay 100% |
| G6 | consumer migration | 零旁路、权限/evidence 回归 |
| G7 | middle clean cutover | restore drill、零 dangling/unclassified、escrow 可解析、新文档全 active、全入口 smoke、0 P0/P1 |

每个 Gate 单独 review。前一 Gate 未通过，后一 Gate 不开工；评审通过只授权进入下一开发阶段，不自动授权 commit/push/deploy/delete。

---

## 17. 计划本身的验收与用户确认项

计划达到 `READY` 之前必须：

- 上下文无关 Codex 首轮严格评审完整文件，按 1-7 rubric 输出全部 P0/P1/P2；
- 主代理逐项用当前代码证据修订；
- 同一上下文无关 Codex closure review 只核对命名 finding；
- 最终 `0 P0 / 0 P1`，且无“实现时再决定”的核心合同；
- Codex 独立复查计划引用的当前文件、测试和 Git 状态。

需要用户最终确认的不是技术细节，而是：

1. 同意本次 Now 是完整 RAG 主链升级，不是单点表格修复；
2. 同意中间机历史文档域 clean reset，不迁移旧文档；
3. 同意先完成 G0 baseline/gold，再开始生产实现；
4. 明确本轮确认只授权开发，还是同时授权后续 commit/PR/merge/中间机发布；默认只授权开发。

---

## 18. 上下文无关 Codex 评审记录

首轮（2026-08-15）：`NOT READY`，P0=2、P1=7、P2=1。

- P0：clean reset 的历史 evidence/非文档依赖/真实 rollback 未闭合；multi-document completeness receipt 与单文档合同矛盾。
- P1：状态机与 transaction、gateway ACL、非 canonical tier、consumer inventory、native outline 来源、multi-child answerability、评测协议未冻结。
- P2：告警阈值、owner 和 rollout action 未冻结。

Revision 1 已分别在 D8、D11、D13-D17、§6、§7、Phase 0-7、§10-13 中修订。closure review 待执行；只有命名 findings 全部关闭且无新增 P0/P1 才改为 `READY`。

第二轮 closure（2026-08-15）：原 findings 中 2 P0、6 P1、1 P2 已关闭；P1-3 仍 open，并发现新 P0-N1。

- P1-3：D8 scope 漏 `SeedScope`，`fetch_evidence` 错把非 canonical tier 要求为 projection scope。
- P0-N1：snapshot 后若非文档业务继续写，共享 PostgreSQL/Qdrant 整体 restore 会回退新数据。

Revision 2 已把 D8 与 D16 统一为完整 typed evidence scope union，并选择“全应用写冻结后再取 snapshot”的单一恢复策略；不引入未验证的 WAL/delta replay，随后进入第三轮 closure。

第三轮 closure（2026-08-15）：P1-3 `CLOSED`，P0-N1 `CLOSED`，未引入新 P0/P1；Remaining P0=0、P1=0、P2=0，结论 `READY`。此结论只表示计划可按 Gate 0 开始执行，不表示实现、删除或发布已获授权或已经通过。
