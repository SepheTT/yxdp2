# 文档蒸馏 Source Coverage / Table IR Phase B：发布与检索最短闭环

日期：2026-07-16
状态：待实现（2026-07-16 减法复审后修订）
父计划：`tasks/document-distillation-source-coverage-table-ir-plan-2026-07-15.md`
实现基线：`origin/main@daa82d97`（PR #389 已合并）
Phase A 提交：`73a9c7a3`

## 0. 结论

Phase B 做父计划的 T9/T10，并补一个完成真实用户流程所必需的最小 T8 入口：

1. 发布时真正消费 Phase A 的 DB coverage/Table IR；
2. 把审核通过的段落和表格知识投影成 current KB；
3. 防止内容明显更少的新版本无理由顶掉旧 current；
4. Default Agent 和文档会话只检索 exact current version，并返回可回指证据。
5. 用户能在现有文档页处理 DB coverage 阻断后继续发布。

不建设完整 T8 工作台，也不做真实 MinerU/T11 验收。最小审核入口复用现有路由和页面，Phase B 仍可作为一个目标模式任务一次开发、一次 review、一次合并。

## 1. 为什么必须做

Phase A 已解决“解析与蒸馏阶段静默丢正文/表格”，但当前发布链仍有五个直接导致已知故障的缺口：

- `publish_reviewed_distillation_version()` 尚未用 `document_parse_runs/document_coverage_units` 做发布门；
- version 激活与 KB 投影分两步，可能出现新 current 没有 KB、旧 current 已下线；
- 投影仍以普通 `claim + quote` chunk 为主，没有 Table IR 投影和 chunk evidence mapping；
- document context 没有 exact `kb_doc_id`，distilled lexical retrieval 也没有核验 exact current mapping。
- Phase A DB coverage 能阻断发布，但现有页面不能读取和更新这些 units。

另外，现有蒸馏投影写成 personal KB，普通成员无法通过 Default Agent 读取管理员正式发布的蒸馏结果。

这些都是当前目标的直接阻断，不是未来治理需求。

## 2. 范围

### 2.1 本阶段包含

- 发布门读取 Phase A DB coverage/Table IR；
- version 写入 `parse_run_id/coverage_hash/table_asset_hash`；
- 复用现有确定性 `projected_kb_doc_id(version_id)` 建立 exact version -> KB identity；
- 段落 chunk、表格 caption/index chunk、表格 row chunk；
- 已审核表格对应的 structured table asset mapping；
- 先准备不可检索投影，再原子激活 current；
- 一个小型跨版本覆盖回归比较；
- 新正式蒸馏 KB 使用 system 可见性；
- exact document context；
- distilled lexical/semantic 的 current PG 核验；
- search result 的 `ref_id` 回指；
- 扩展现有 coverage GET/PUT，读取和更新 Phase A DB coverage；
- 在现有文档概览页处理 blocking units，并按需查看一个结构化表格。

### 2.2 本阶段明确不做

以下全部留给 Phase C/T8：

- 独立 coverage/table 管理页面和完整 API 族；
- table image/spot-check API；
- publish-readiness 独立 GET API；
- same-source rerun API；
- `DocTableViewer`、大表高级交互和独立发布面板。

以下留给 T11：

- 真实外部 MinerU 调用；
- 当前抗癫痫 PDF 的真实蒸馏与七问验收；
- 云端结果向院内 selfhost 的能力外推。

本阶段还不做：

- 新 prompt/model 调优；
- LinearRAG 或通用 KB 重构；
- 盲测集、多角色评测、额外告警/指标平台；
- 新的审计表、coverage snapshot 表或 projection history 平台；
- 自动把旧 personal KB 批量提升为 system。

## 3. 已核实基线

Phase A 已提供：

- `document_parse_runs`
- `document_blocks`
- `document_tables`
- `document_table_cells`
- `document_coverage_units`
- `document_projection_assets`
- `coverage_state_hash()`
- `persist_coverage_ledger()`
- `distilled_document_versions.parse_run_id/coverage_hash/table_asset_hash`

当前相关实现：

- `backend/app/services/document_distillation_publish_service.py`
- `backend/app/services/document_distillation_lifecycle_service.py`
- `backend/app/services/document_distillation_skill_projection_service.py`
- `backend/app/retrieval/pg_qdrant_stack.py`
- `backend/app/retrieval/vector_qdrant.py`
- `backend/app/services/default_agent_kb_scope_service.py`
- `backend/app/services/tool_runtime/search_skill_kb_tool.py`
- `backend/app/services/tool_runtime/evidence_tokens.py`
- 现有 `GET /api/v1/document-distillation/runs/{run_id}/coverage`
- `backend/app/services/document_source_coverage_service.py::apply_coverage_updates`
- `backend/app/services/document_parse_orchestrator_service.py::persist_coverage_ledger`
- `frontend/src/components/document-distillation/DocumentDistillationOverview.tsx`

## 4. 最小设计

### 4.1 不新增 mapping schema

现有 ID 与字段已足够完成 exact binding：

- KB doc ID：继续使用现有 `projected_kb_doc_id(version_id)`；
- KB chunk ID：继续使用现有 `projected_chunk_id(...)`；
- evidence ref ID：新增纯函数 `projection_asset_id(kb_chunk_id)`；
- `document_projection_assets` 继续使用现有 `projection_asset_id/parse_run_id/version_id/table_id/asset_hash/metadata_json`；
- 其中 `parse_run_id/asset_kind/asset_hash` 均为 NOT NULL，因此 projection asset 只属于 `parse_run_id IS NOT NULL` 的 V2 version；
- `metadata_json` 保存 `kb_chunk_id/projection_kind/item_id/source_refs`；
- `asset_hash` 对这份 mapping payload 做 canonical hash。

发布、document context 和 strict retrieval 都通过同一确定性函数从 `version_id` 得到 exact KB doc；检索通过 hit 的 `chunk_id` 得到 exact `ref_id`。不新增列、不做 migration/backfill，也不按标题建立映射。

### 4.2 发布门直接读 DB

扩展现有 `publish_reviewed_distillation_version()`，不新增独立 readiness 服务或 GET API。

发布前必须满足：

1. distillation run、document、parse run、source file 是同一条绑定链；
2. manifest/source file/parse run 的 source hash 一致；
3. `document_parse_runs.parse_status='success'`；
4. `document_coverage_units` 中没有 `pending/needs_human_review/parse_failed`；
5. coverage 至少有一条 unit；
6. `extracted` unit 的 workbench item ID 都出现在本次 accepted decisions 中；
7. 导入 DB 后，通过 `normalized_payload_json._workbench.workbench_item_id` 验证它们都映射到 approved item；
8. content review 已完成且至少一个 accepted item；
9. parse run 的 `coverage_state_hash/table_asset_hash` 与请求期望值一致。

`coverage_hash` 使用一个简单、固定的发布值：

```text
canonical_hash({
  parse_run_id,
  coverage_state_hash,
  coverage_complete: true
})
```

它写入 version；live `coverage_state_hash` 仍留在 parse run。无需另存整份 snapshot JSON。

现有 publish dry-run 继续复用：返回 blockers、回归 diff 和预计投影数量；不新增 `readiness_hash`。

Publish request 只在现有字段上增加：

- `expected_parse_run_id`
- `expected_coverage_state_hash`
- `expected_table_asset_hash`
- `allow_coverage_regression=false`

### 4.3 覆盖回归门只比较四项

该门只为防止已经发生过的“广泛旧知识被 3 条窄知识顶掉”，不建设通用评测系统。

从 old current 和 new candidate 各计算：

- approved item count；
- `subject_json.drug_ids` 集合；
- `subject_json.population_ids` 集合；
- structured table count（只有两代都有 parse run 时才比较）。

以下任一情况视为回归：

- item count 下降；
- old drug IDs 不是 new 的子集；
- old population IDs 不是 new 的子集；
- 可比时 structured table count 下降。

无 old current 时直接通过。legacy current 没有 parse run 时只比较前三项。

确需发布合法缩窄的版本时，admin 显式传 `allow_coverage_regression=true`；不为此新增 reason、审计表或 JSON 字段。

该门防止事故再次发生，但不声称能自动修复已经错误成为 current 的历史版本。

### 4.4 最小 Table IR 投影

重构 `document_distillation_skill_projection_service.py`，在现有 approved items/source refs 基础上生成：

1. paragraph chunk
   - 现有 claim + approved quote；
   - 对应 paragraph/block source ref。
2. table row chunk
   - claim；
   - table caption；
   - header path；
   - 被引用 row/cell 文本；
   - footnote（存在且被该 item 引用时）；
   - page number。
3. table index chunk
   - 每个被 approved table item 引用的 table 一条；
   - caption + headers + 可检索实体；
   - 不复制整张表。
4. structured table asset mapping
   - 只发布被 approved item 引用的 table；
   - `document_projection_assets` 记录 version/parse/table/hash 和 verified Document IR locator；
   - table source ref 必须能通过 Phase A 的结构化字段 exact 定位 `table_id`，不得用 caption/title 猜测；
   - 不注入 MinerU HTML，不复制未经审核的整表内容到普通 KB chunk。

每个 text chunk 对应一条 `document_projection_assets`：

- `projection_asset_id(kb_chunk_id)` 作为检索结果 `ref_id`；
- `metadata_json.kb_chunk_id` 指向 chunk；
- `metadata_json.source_refs` 保存完整证据定位，`asset_hash` 校验整份 mapping payload。

上述 asset 发射只适用于 `version.parse_run_id IS NOT NULL`。legacy current（`parse_run_id=NULL`）继续允许 chunk-only repair/rebuild，不插入 `document_projection_assets`，检索结果 `ref_id=NULL`；不得因现有表的 NOT NULL 约束破坏 legacy repair。

不做 matrix 专用检索引擎，不做额外 table ranking。caption、headers、row 语义进入现有 lexical/semantic hybrid 即可。

### 4.5 先投影，后激活

现有“发布 version”和“publish-skill-kb”两步改为一个发布事务的 PG 主链：

1. lock document + old current；
2. 执行 §4.2 发布门和 §4.3 回归比较；
3. import/approve collection；
4. register in-review version，写 `parse_run_id/coverage_hash/table_asset_hash`；
5. 创建新 KB doc、chunks、retrieval rows；V2 同时创建 projection assets，全部 `is_searchable=false`；
6. 核对 KB doc ID、chunk 数量以及 V2 asset 数量均符合确定性 identity；
7. 调用既有 `activate_version()` supersede old/current new；
8. 在同一 PG 事务中关闭 old projection、打开 new projection；
9. commit。

任何 PG 步骤失败都 rollback，old current 和 old projection 保持可用。

Qdrant 不放进该事务：PG commit 后 best-effort 写 semantic vectors。失败时明确返回 `lexical_only`，不影响已经完整的 PG lexical projection。

公开的旧 `publish-skill-kb` 端点只保留为 current projection repair/idempotent rebuild；不得创建或激活新 version，也不得绕过 coverage gate。

### 4.6 正式蒸馏 KB 可见性

Phase B 新成功发布的 distillation KB 固定写：

- `source_channel='distillation'`
- `kb_tier='system'`
- `visibility_scope='system'`
- `owner_user_id='system'`

理由很直接：文档蒸馏和发布接口均为 admin 流程，产物是正式 KB；若仍写 personal，普通成员的 Default Agent 永远读不到。

draft run、原文件和旧 personal projection 不改变权限，也不做批量迁移。

### 4.7 Exact document context

`resolve_chat_context()` 只新增：

- `kb_doc_id`

现有 context 已有 `document_id/version_id/run_id/collection_id/content_hash`，无需再复制 parse/coverage/table/projection hashes。

新 V2 document chat 必须验证：

- version 是 current；
- `projected_kb_doc_id(version_id)` 对应的 KB doc 存在；
- KB doc searchable；
- 调用者可读该 KB doc。

Default Agent 优先使用 explicit `kb_doc_id`。标题桥只保留 legacy 兼容；只要 context 已含 explicit `kb_doc_id`，查询就不得再用 `OR title` 扩大结果。superseded context fail-closed，不回落全库。

### 4.8 Strict distilled retrieval 与一个证据回指

修改 `search_kb_hybrid()` 的顺序：

1. 先从 PG 区分 ordinary docs 和 distilled docs；
2. 一次查询 current distilled version IDs，通过 `projected_kb_doc_id(version_id)` 计算 allowed doc set：
   - `kb_documents.source_channel='distillation'`
   - KB doc searchable/index success；
   - version lifecycle current；
3. lexical 只对 ordinary + allowed distilled IDs 查询；
4. distilled semantic Qdrant hits 继续回 PG hydrate，并增加同一 current mapping 条件；
5. distilled hit 由 `chunk_id` 计算 `projection_asset_id`，批量读取 `document_projection_assets`，返回 `ref_id` 和 `version_id`：
   - 新 V2 version（`parse_run_id` 非空）缺 asset 时 fail-closed；
   - legacy current 可继续返回但 `ref_id` 为空，避免本阶段反向破坏旧 KB；
   - 全程批量查询，不做逐 hit N+1。

搜索工具结果在现有字段上只增加：

- `source_chunk_id`
- `ref_id`
- `version_id`
- `source_type`（paragraph/table）

`EvidenceToken` 只需补传 `ref_id` 和现有 `source_chunk_id`。完整 table/row/cell refs 通过 `ref_id` 回查 `document_projection_assets.metadata_json`，不把所有结构字段复制进 token、trace 和每层 API。

ordinary KB 和 normal skill 继续走原路径。

`manual_distillation` 没有 distilled version 绑定，继续作为 ordinary KB 检索；不得为了统一 channel 而并入 `source_channel='distillation'` 的 version-gated strict 分支。

### 4.9 最小可用审核入口

不新建页面和服务，扩展现有 `/runs/{run_id}/coverage`：

1. `GET` 保留现有文件型 `coverage` 响应，并追加 `source_coverage`：
   - server 从 run 绑定关系确定 `parse_run_id`，不接受客户端指定；
   - 从 `document_parse_runs/document_coverage_units` 重建当前 DB ledger；
   - 重建时按 `MUTABLE_COVERAGE_FIELDS` 恢复应用层形态：`coverage_status` 原值、`reason NULL -> ""`、`reviewed_by/reviewed_at` 保持 string 或 NULL、`candidate_item_ids_json` 解码为 list、`spot_check_decision_json` 解码并改回键名 `spot_check_decision`、`value_tier_override` 保持 string 或 NULL；
   - 重建出的 `coverage_state_hash` 必须等于 `document_parse_runs.coverage_state_hash`，不一致直接报 drift，不能把错误 hash 发给前端；
   - 文件型 coverage 与 DB source coverage 独立读取：只要 DB coverage 存在，旧 `coverage_ledger.json` 缺失不能导致整个 GET 404；两者都不存在时才返回 not found；
   - 返回 `coverage_state_hash/coverage_complete/blocking_unit_count/units/table_summaries`；
   - 可选 `table_id` query 只返回该 run 下一个表的 caption/page/headers/cells，不一次返回所有表格 cells。
2. `PUT` 接收：
   - `expected_coverage_state_hash`；
   - `updates[{coverage_unit_id,coverage_status,reason}]`；
   - request model 使用字段白名单并拒绝 extra，server 保留 unit 现有 candidate item IDs，不允许客户端透传 `candidate_item_ids_json/spot_check_decision/value_tier_override`；
   - 复用 `apply_coverage_updates()`，随后在同一 PG 事务调用 `persist_coverage_ledger()`；
   - `CoverageStateConflict/document coverage_state_conflict` 显式映射 HTTP 409，不落入通用 400 `bad_request`。
3. 可选操作保持最少：
   - 有 candidate item IDs 时可“确认已覆盖” -> `extracted`；
   - 可标记 `no_eligible_knowledge`；
   - 可标记 `excluded_with_reason`，必须填写原因；
   - `parse_failed` 不允许人工伪装成功，只展示现有 retry 动作；不得承诺确定性 parse failure 一次 retry 必然解除。
4. 扩展现有 `DocumentDistillationOverview`：
   - 只在 `source_coverage.blocking_unit_count > 0` 时显示“待处理内容”；
   - 显示 unit 类型、页码、状态、原因和 candidate item 数；
   - table unit 可展开一个简单结构化 `<table>`，使用横向滚动，不渲染 MinerU HTML；
   - 保存后刷新 hash；阻断归零后提示用户切到同页“内容审核”继续发布。
5. 扩展现有 `DocumentContentReview`：
   - load 时读取同一 `source_coverage.blocking_unit_count`；
   - DB coverage 未归零时发布按钮禁用，`blockReason` 明确引导到“概览”处理；
   - publish API 的 coverage blocker/drift/conflict 保留具体错误码和可执行提示，不统一显示 `bad_request`。

不新增 readiness endpoint、图片端点、rerun endpoint、独立路由、复杂表格组件或额外审计。这个入口只负责消除“发布被 DB coverage 阻断但页面无法处理”的断点。

## 5. 实现任务

### B0. 基线

- 从最新 `origin/main` 建 `codex/document-distillation-table-ir-phase-b`；
- 记录 base SHA；
- 跑现有 lifecycle/projection/retrieval/default-agent 测试；
- 用现有 Phase A fixture 确认 approved table item 的 source ref 能 exact 取得 `table_id`；若契约缺失则先在 Phase A->item 映射补结构化 ID，不得用 caption/title 猜测；
- 不调用真实 MinerU，不改 Phase A parser/adapter/prompt。

### B1. 统一确定性 identity

- 继续复用 `projected_kb_doc_id(version_id)` 和 `projected_chunk_id(...)`；
- 增加 `projection_asset_id(kb_chunk_id)`；
- 所有发布、context、retrieval 路径只调用这些 helper，不各自拼 ID；
- 测试同一 version/chunk 始终得到同一 ID，title collision 不参与 identity。

### B2. 发布门与小型回归门

修改：

- `document_distillation_publish_service.py`
- `document_distillation_lifecycle_service.py`
- publish request/API error mapping

实现 §4.2/4.3。保持一个 helper 计算 old/new 四项摘要，不新增 readiness/snapshot 子系统。

关键测试：

- incomplete coverage 被阻断；
- coverage/item mapping 漂移被阻断；
- broad current -> narrow candidate 被阻断；
- admin explicit override 可通过；
- first version 可通过。

### B3. Table-aware projection 与原子激活

修改：

- `document_distillation_skill_projection_service.py`
- `document_distillation_publish_service.py`
- `document_distillation_lifecycle_service.py`

实现 §4.4/4.5/4.6。

关键测试：

- paragraph/table row/table index chunks deterministic；
- structured asset 只对应 approved referenced tables；
- chunk -> `ref_id` -> source refs 可回查；
- legacy current repair 只重建 chunks、不插入 NULL `parse_run_id` asset，且仍可检索；
- stage 失败 old current 仍可用；
- success 后恰好一个 current/searchable projection；
- Qdrant 失败仍 lexical-only；
- member 可读新 system distillation KB。

### B4. Exact context 与 strict retrieval

修改：

- `document_distillation_lifecycle_service.py`
- `default_agent_kb_scope_service.py`
- `pg_qdrant_stack.py`
- `vector_qdrant.py`
- `search_skill_kb_tool.py`
- `evidence_tokens.py`

实现 §4.7/4.8。

关键测试：

- title collision 不影响 V2 context；
- superseded KB 的 lexical row/Qdrant payload 均不可见；
- ordinary KB/normal skill 行为无 diff；
- search result/evidence token 带 `ref_id`；
- legacy current 无 asset 时仍可检索，新 V2 无 asset 时不可检索；
- 低权限 explicit context 不能越权。

### B5. 最小 coverage 审核入口

修改：

- `backend/app/api/v1/document_distillation.py`
- `backend/app/services/document_parse_orchestrator_service.py`
- `frontend/src/lib/api.ts`
- `frontend/src/components/document-distillation/DocumentDistillationOverview.tsx`
- `frontend/src/components/document-distillation/DocumentContentReview.tsx`
- 新增一个真实交互测试 `frontend/src/components/document-distillation/DocumentDistillationCoverageFlow.dom.test.tsx`

实现 §4.9，不创建新页面或完整 T8 组件族。

关键测试：

- GET 保持旧 `coverage` 合同并追加 DB `source_coverage`；
- DB `reason=NULL` 重建为 `""` 后，GET hash 必须等于 parse run 持久化 hash；
- 旧 coverage 文件缺失但 DB coverage 存在时 GET 仍成功；
- GET `table_id` 不能跨 run，且只返回一个结构化表格；
- fresh hash 更新成功并返回新 hash，stale hash 返回 409；
- publish 的 DB coverage blocker/drift/conflict 返回稳定错误码和处理指引；
- PUT 请求出现未声明字段时被拒绝，不能改 candidate IDs；
- 无 candidate item IDs 时不能人工标记 `extracted`；
- jsdom + Testing Library 真实渲染覆盖“查看阻断 -> 选择处理 -> PUT 保存 -> blocking 归零 -> ContentReview 发布按钮可用”，不得用 `readFileSync/assert.match` 替代；
- parse_failed 只显示现有 retry 动作，不提供伪通过或成功承诺。

### B6. 回归与 closeout

新增一个聚合测试文件即可：

- `backend/tests/unit/test_document_distillation_phase_b_publish.py`

其余优先扩展现有测试，不为每个 helper 新建测试模块。

closeout 只写一份：

- `tasks/document-distillation-source-coverage-table-ir-phase-b-closeout-2026-07-16.md`

只记录 IDs/counts/hashes/test commands，不提交原文或 raw MinerU 产物。

## 6. 测试门

### 6.1 Phase B focused

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_distillation_phase_b_publish \
  backend.tests.unit.test_document_distillation_lifecycle_service \
  backend.tests.unit.test_document_distillation_skill_projection_service \
  backend.tests.unit.test_distilled_skill_hybrid_retrieval \
  backend.tests.unit.test_default_agent_kb_scope_service \
  backend.tests.unit.test_tool_runtime_default_agent_kb_scope \
  backend.tests.unit.test_search_skill_kb_tool_builder -v
```

### 6.2 API、前端与 Phase A contract guard

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_distillation_api \
  backend.tests.unit.test_document_distillation_ir_service \
  backend.tests.unit.test_document_parse_orchestrator_service -v

cd frontend && npx tsx src/lib/document-distillation-workbench.test.ts
npx tsx src/components/document-distillation/DocumentDistillationCoverageFlow.dom.test.tsx
```

不要求 OCR adapter 全套回归，因为 Phase B 不修改 adapter/parser；CI 全量回归继续作为合并门。

### 6.3 PostgreSQL rollback probe

用合成 fixture 在测试事务内验证五件事：

1. incomplete coverage 发布失败且零新 version/KB/chunk 残留；
2. broad -> narrow 被阻断，old current 仍 searchable；
3. staged projection 异常 rollback，old current 仍 searchable；
4. 成功发布后 KB doc 使用 canonical identity，old off/new on；
5. member 只看到 system distillation，不越权看到 personal KB。

### 6.4 最小检索验收

只用四个合成查询，不做临床质量评测：

- 一个段落 query 命中 paragraph chunk；
- 一个表格 query 命中 table row chunk，并返回 `ref_id`；
- 一个 superseded query 返回 0 个旧版本 hit。
- 一个 ordinary KB query 行为与 Phase B 前一致。

真实抗癫痫七问属于 T11，不在 Phase B 重复模拟。

## 7. Hard Stops

出现任一情况不能合并：

- publish 不核 Phase A DB coverage；
- pending/needs_human_review/parse_failed 可发布；
- 新 version 在 PG projection 完成前成为 current；
- publish 失败使 old current 下线；
- DB coverage 重建后 hash 与持久化 hash 不一致仍继续返回；
- legacy current repair 尝试写入 `parse_run_id=NULL` 的 projection asset；
- 新 version 的 KB doc ID 不是 `projected_kb_doc_id(version_id)`；
- table knowledge 仍只有普通 claim chunk，没有 table row/index 和 structured asset mapping；
- V2 document context 仍靠 title 匹配；
- distilled lexical/semantic 不核 current mapping；
- Qdrant payload 可绕过 PG；
- 新正式 distillation KB 仍写 personal；
- ordinary KB/normal skill 行为发生无关变化；
- DB coverage 阻断只能报错、不能在现有文档页处理；
- DB coverage 阻断时 ContentReview 仍允许点击发布且只返回通用 `bad_request`；
- 最小 coverage 流程只有源码正则测试，没有真实 DOM 交互测试；
- Phase B 开始实现完整 T8 工作台、真实 MinerU 或额外评测治理。

## 8. 最小完成定义

Phase B 完成必须证明：

1. DB coverage 不完整时发布失败；
2. broad -> narrow 回归默认被阻断；
3. version 正确写入 parse/coverage/table hashes，KB doc 使用确定性 exact identity；
4. approved 段落与表格均成为可检索 chunk，表格有 structured asset mapping；
5. old/new current 与 searchable 状态在一个 PG 事务中切换；
6. 发布失败不影响 old current；
7. 新正式 distillation KB 对 member 可读；
8. document context 使用 exact `kb_doc_id`；
9. distilled lexical/semantic 只返回 exact current version；
10. 检索结果通过 `ref_id` 回到 source refs；
11. 用户能在现有文档页查看和处理 DB coverage，阻断归零后继续发布；
12. legacy current 的 chunk-only repair 不因 projection asset NOT NULL 约束失败；
13. 真实 DOM 测试证明 coverage 处理和发布按钮状态闭环；
14. focused tests、API/前端/Phase A guard、CI 全绿；
15. closeout 明确完整 T8 UI 和 T11 真实验收尚未完成。

## 9. 下一阶段

Phase C 按 `tasks/document-distillation-t8-ui-design-2026-07-15.md` 补完整 table image/spot-check、独立审核工作台和高级表格交互。Phase B 的 publish dry-run 继续作为唯一 readiness 判断，Phase C 再判断是否有必要包装独立 GET API。
