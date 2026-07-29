# 统一文档上传、Document IR、表格切片与索引路径实施计划

> 状态：`READY` — Claude 第七轮最终一致性复审 0 P0 / 0 P1；仅代表计划可开发，不代表已授权开发
> 日期：2026-07-29
> 分支：`codex/document-ir-index-convergence-plan`
> 基线：`b4950dab`（`main == origin/main`，已包含 PR #460 的 KB 表格结构接线）
> 目标类型：事实源与检索链路收敛；不是文档蒸馏 UI 改版

## 0. 一句话结论

把现有“资料库自动入库”和“文档知识 source ingest”两条原文处理链路收敛为：

```text
一个 source file
→ 一个 canonical document（kb_documents.doc_id）
→ 一个不可变 Document IR parse run
→ 一套按 parse_run_id 版本化的原文检索切片
→ PG / Qdrant / kb_chunks 使用相同 chunk_id
→ 文档问答与所有医疗 Skills 读取同一活动投影并引用同一原文锚点
```

Document IR 是事实源；`kb_chunks`、PostgreSQL FTS、Qdrant 都是可重建投影。定向整理、Method 蒸馏和派生知识继续作为可选消费者，不再拥有第二套原文解析与索引。

---

## 1. 原始目标与完成条件

### 1.1 用户目标

用户上传可作为知识依据的文档后，系统自动完成解析、Document IR、表格结构化切片和索引。审方、点评、病历质控及其他医疗 Skills 检索这些内容作为文献依据，最终结论必须能够稳定回到原文件、页码、表格行和原文片段。

用户不需要再执行“建立文档知识”，也不需要为原文切片做人工审核。只有把文献转换为可执行 Method/Skill 规则时，才进入另一个可选的蒸馏与人工审核流程。

### 1.2 可验证完成条件

以下条件必须同时成立：

1. **上传自动开始且解析与 Skill scope 分离**：
   - `library` / `kb` 上传创建一个 canonical document，并自动入队 canonical ingest；
   - 普通 `chat` attachment 也继续走 canonical ingest，以维持现有持久解析文本能力；canonical 化不自动创建 `skill_kb_bindings`，且 Default Agent 无上下文默认语料继续排除 chat；
   - 用户显式引用当前 chat 文档的现有能力保留，不把“默认语料排除”扩大成“显式引用也禁止”；
   - case、sandbox 不进入本期 canonical KB/Document IR 路径，继续使用各自 case/runtime 处理。
2. **解析幂等且可重解析**：
   - `parse_run_id` 是每次 canonical parse attempt 的不可变版本 ID；
   - `document_ingest_requests.request_id` 是入口、队列投递、lease 与重放的幂等键；
   - `parse_input_identity_hash` 表示文件、策略、授权快照与 parser/IR/projection 版本；
   - API/repair/retry 在数据库事务中先创建 `document_ingest_requests` 并把 `doc_id + request_id` 入队；worker 成功 claim 后才按 operation/identity 创建或复用 parse run；
   - 同一 `request_id` 的重复投递不新建 request/attempt，且不重复已经持久化完成并通过 hash 核验的 parser/IR 阶段；
   - 普通 ensure 在已有相同 identity 的成功 parse 时复用；
   - 用户明确 reparse 时即使 identity 相同也创建新 parse run，使修复后的 parser/builder 可以产生可回滚的新版本。
3. **Document IR 唯一**：完整正文、表格、表头路径、表注、合并单元格、页码、bbox 和稳定顺序只来自该 parse run 的 Document IR。
4. **一套活动切片**：同一个活动 parse run 在 `kb_chunks`、`retrieval_chunks(source_scope='kb')` 和 Qdrant 中的 chunk ID 集合、文本 hash 集合和数量完全一致。
5. **同源消费**：
   - 文档原文预览与“问文档”读取活动 KB 投影；
   - 审方、点评、病历质控和其他 Skills 也读取相同活动 KB 投影；
   - 不再为原文建立 `source_scope='document_source'` 的第二套活动索引。
   - 无原始 source file 的 seed/API/批准蒸馏派生 KB 保持独立 derived/legacy 合同，不伪造 Document IR parse run，也不计入“canonical 原文同源”的完成范围。
6. **证据可追溯**：新的 KB evidence 至少固定 `source_id=kb_documents.doc_id`、`source_chunk_id`、`source_parse_run_id`、`page_no`、`paragraph_id` 和源文件 hash；预览时可以读回完全相同的原文。
7. **表格顺序正确**：正文块和表格按 `page_no → page_order_index → unit_index` 呈现；不能再出现同页正文全部排完后才显示表格。
8. **失败不破坏旧版本**：重新解析、IR 持久化、PG 或 Qdrant 任一阶段失败时，上一活动 parse run 继续可检索；失败的新版本不得成为活动版本。
9. **重建幂等**：同一 request 重放不会产生重复 parse row、重复 chunk 或混合新旧版本；对终态失败的用户重试/明确 reparse 创建新的 request/run，不改写旧 attempt。
10. **旧路径退出**：新上传不再创建 `run_kind='source_ingest'`；canonical parse run 同时产出 targeted derivation 所需的结构 artifacts；`document_source` 仅作为迁移期只读兼容数据，切换完成后无活动读写者。
11. **真实文档验收**：至少用一份含复杂表格的真实 PDF、一份跨页表格样本和一份非 PDF 文档完成端到端验证。

### 1.3 停止条件

达到上述 11 项、相关回归通过、选定重建数据集完成三方一致性核验后停止。本期不顺手扩建通用蒸馏工作台、检索评测平台或新基础设施。

---

## 2. 当前事实与根因

### 2.1 当前上传路径已经自动入队

`POST /api/v1/library/files/upload` 会：

1. 写入 `files`；
2. 创建 `kb_documents` placeholder；
3. 调用 `enqueue_library_ingest()`；
4. 由 `kb_worker.index_kb_document()` 解析、切片并写入 `kb_chunks`、PG 和 Qdrant。

所以“上传后自动处理”已经是资料库主路径行为，缺口不是是否自动，而是自动链路没有持久化完整 Document IR。

关键代码：

- `backend/app/api/v1/library.py:upload_library_files`
- `backend/app/services/upload_service.py:create_pending_kb_document`
- `backend/app/services/ingest_service.py:enqueue_library_ingest`
- `backend/app/kb_worker.py:index_kb_document`
- `backend/app/services/kb_service.py:_build_document_chunks`

### 2.2 KB 路径只临时借用 IR 生成表格切片

PR #460 已让 KB 表格路径调用：

- `build_document_ir()`
- `build_document_source_chunks()`

但只对表格做临时投影；正文仍由 `semantic_chunk_pages()` / `chunk_pages()` 独立生成，Document IR 不持久化，正文和表格只能按页近似合并。

因此当前仍不是“Document IR → 全部检索切片”的单一路径。

### 2.3 文档知识仍重复解析与重复索引

`POST /document-distillation/library-files/{file_id}/intake` 会为同一文件另外创建：

- `distilled_documents`
- `run_kind='source_ingest'`
- `document_parse_runs`
- Document IR run artifacts
- `retrieval_chunks(source_scope='document_source')`
- Qdrant `document_source` points

`library_file_service.reprocess_file()` 甚至显式拒绝对 `source_channel='document_distillation'` 执行通用 KB reprocess，因为会产生第二套索引。这证明两条原文主链仍然分离。

### 2.4 Document IR 仍被蒸馏身份绑架

当前 `document_parse_runs`：

- `document_id` 外键指向 `distilled_documents`
- `distillation_run_id` 非空且唯一
- `persist_parse_run()` 要求存在 `distilled_documents` 行

这使“解析文档”无法成为资料库上传的独立事实层。

### 2.5 当前检索写入不是安全切换

KB reparse 当前大致为：

```text
删除旧 retrieval_chunks/Qdrant
→ 写入新 PG
→ 写入新 Qdrant
```

若 PG 或 Qdrant 写入失败，旧远端索引已经被删除。`is_searchable=false` 能阻止部分入口，但不能提供版本化、可回滚的原子切换。

### 2.6 当前页内排序不能表达真实文档顺序

Document IR 的正文 `order_index` 与表格 `order_index` 来自不同枚举；source chunk 读取又使用 `kind_rank` 把正文固定放在表格之前。因此即使表格没有丢失，也会看起来被移动到同页末尾。

### 2.7 2026-07-29 本地只读数据快照

该快照只用于计划取证，不代表发布时数据：

| 对象 | 数量 |
|---|---:|
| `files` | 681 |
| `kb_documents` | 133 |
| `kb_chunks` | 7,447 |
| `retrieval_chunks(source_scope='kb')` | 7,627 |
| `distilled_documents` | 5 |
| `document_parse_runs` | 5 |
| `document_blocks` | 1,213 |
| `document_tables` | 31 |
| `document_table_cells` | 1,348 |
| `retrieval_chunks(source_scope='document_source')` | 702 |

其中至少一份 `library_upload` 文件同时拥有 37 条 KB chunk 和 385 条 `document_source` chunk，构成真实的双路径证据。

**数据边界：**用户已确认文档蒸馏测试数据可以删除重建，但这不等于 133 份 KB 文档全部可无条件删除。实施前必须生成精确 cohort 清单；不允许用 broad `DELETE` 或清空全部知识库。

---

## 3. 范围

### 3.1 Now

- canonical document 身份与 parse-run schema
- 共享 parse plan、Document IR 构建与持久化
- IR v2 页内顺序合同
- 正文与表格的统一 chunk projection
- KB worker 使用 canonical ingest
- versioned PG/Qdrant 投影与安全切换
- 文档原文预览、文档问答、targeted scope 定位改读 canonical KB projection
- Skill evidence 增加 parse-run 版本锚点
- 现有测试文档的受控重建
- 旧 `document_source` 原文索引读写退出
- 最小 UI 状态调整：自动处理中、可用、失败/继续使用上一版本；删除“建立文档知识”主操作

### 3.2 Later

- 把指南自动转换成 Method/Skill 规则的专项蒸馏
- 面向正式历史审计数据的长期 chunk 冷存储/GC 策略
- 复杂图表、公式和图片语义理解增强
- 检索召回率专项 benchmark
- 文档详情页视觉重设计

### 3.3 Not needed

- 不新建向量数据库或消息队列
- 不引入新的文档解析供应商
- 不重写全部 KB 检索算法
- 不把定向整理结果混入原文切片
- 不为原文切片增加人工审核
- 不重做三栏蒸馏审核工作台
- 不索引 case/sandbox 病历上传到知识库
- 不修改 Method/Skill 的业务规则
- 不配置、迁移或保留被禁用的模型/供应商

---

## 4. 冻结架构决策

### D1. Canonical document 身份使用 `kb_documents.doc_id`

理由：

- Skill 绑定、KB 检索、证据预览和 library file detail 已经使用该 ID；
- `kb_documents.source_file_id` 目标上保持一 file 一 document；
- 把所有 Skill 改绑 `distilled_documents` 会扩大风险，且把可选蒸馏错误提升为原文前置条件。

产品文案可称“文档”，本期不做物理表重命名。

当前唯一性实现是条件创建的 partial unique index；若历史重复行存在，初始化脚本会跳过创建。因此 Gate A 之前必须查询 `pg_indexes` 确认 `uq_kb_documents_source_file` 真实存在，并先对精确重复 cohort 做合并/重建，不能把代码里的 DDL 片段当作数据库事实。

### D2. Document IR parse run 不再属于 distillation run

新增操作层表，避免把 queue request、parse version 和 projection repair 混成一个 ID：

```text
document_ingest_requests
  request_id                  PK
  source_document_id         FK -> kb_documents.doc_id
  source_file_id / source_file_sha256
  operation_kind             ensure | reparse | projection_repair | migration
  requested_identity_hash
  target_parse_run_id        nullable FK -> document_parse_runs.parse_run_id
  expected_old_active_parse_run_id
  request_status             queued | running | success | partial | failed
  last_completed_stage
  stage_receipts_json
  queue_job_id
  lease_owner_token / lease_epoch / lease_expires_at
  failure_stage / failure_code / failure_detail
  created_by / created_at / updated_at
```

parse fact/version 表：

```text
document_parse_runs
  parse_run_id              PK
  origin_ingest_request_id  UNIQUE nullable for legacy
  parse_input_identity_hash
  source_document_id        FK -> kb_documents.doc_id
  source_file_id            FK -> files.file_id
  source_file_sha256
  parse_strategy
  parse_policy_snapshot_json
  parser_backend
  parse_plan_hash
  parse_status
  graph_status                 not_applicable | pending | verified | failed
  graph_error_code
  document_ir_hash
  raw_artifact_hash
  table_asset_hash
  coverage_state_hash
  artifact_paths_json
  created_by / created_at / updated_at
```

- `parse_run_id` 使用 ULID/UUID，每次明确 reparse 都创建新版本；不再由 distillation run 或内容 identity 直接派生。
- `parse_input_identity_hash` 由以下字段计算：
  - `source_file_sha256`
  - effective parse strategy
  - parse policy snapshot hash
  - parser contract/backend version
  - `document_ir` schema/builder version
  - retrieval projection schema/builder version
- `request_id` 在 API/startup repair/admin repair/retry 发起事务中生成并持久化，再作为 `index_kb_document(doc_id, request_id)` 参数入队。相同 request 不能并发 claim。
- `ensure` 可把 `target_parse_run_id` 指向已有 same-identity verified run 而不创建新 parse；`reparse` 必须创建新的 parse run；`projection_repair` 指向既有 parse run并只重放投影阶段。
- 新 parse 的 `origin_ingest_request_id` 唯一；同一 parse run 可被后续多个 projection repair request 引用，所以 repair request 不反写 origin。
- `parse_status` 扩展为 `queued | running | success | partial | failed`，描述 parse/IR事实状态；`request_status` 描述整个 ingest/projection operation。两者的 `success/partial/failed` 都是终态。
- `last_completed_stage` 取值冻结为：

```text
request_created
parser_completed
ir_persisted
local_projected
pg_staged
qdrant_staged
graph_staged
verified
activated
```

- `document_ingest_requests.stage_receipts_json` 对每个已完成阶段保存输入 hash、产物 path/hash、row/point count 和完成时间；恢复前必须重算并核验 receipt。核验失败将 request 标为 `failed(receipt_mismatch)`；若事实产物本身不可信则新建 request/run，若只缺远端投影则新建 `projection_repair` request 指向原 verified parse，不能盲跳阶段。
- lease/fencing 合同冻结为：
  - claim 使用单条 CAS，把 `queued` 或 lease-expired `running` 更新为新的随机 `lease_owner_token`，并原子 `lease_epoch = lease_epoch + 1`；
  - 默认 `lease_ttl_seconds = KBWorkerSettings.job_timeout + 300 = 2100s`，长于单 job 1800s 上限；worker 每 60s 以及每个 durable stage 前后续租；
  - parser/OCR 的单次调用 deadline 不得超过 worker job timeout；无法设置 deadline 的 backend 不能进入 active 模式；
  - 每个 stage receipt 记录 owner token/epoch；local/PG/Qdrant/graph staging 写入记录 `projection_write_token = hash(request_id, lease_epoch)`；
  - stage 写入前后、receipt commit 和 active pointer transaction 都 CAS 校验 token/epoch；不匹配立即退出，不删除或覆盖新 owner 的数据；
  - 只有本 epoch 的完整 token 集合可以通过 verification/activation，旧 worker 即使晚到也不能激活或把旧 token 数据计入 gate。
- `document_ir_hash`、coverage/table hashes、artifact paths、parser backend/plan hash 在相应阶段完成前允许为空；request 的 `source_document_id/source_file_id/source_file_sha256/request_id` 从创建起必须存在。
- 原文事实层不再以 `distilled_documents.document_id` 和 `distillation_run_id` 为所有权。
- `distilled_document_versions.parse_run_id` 继续作为可选派生资产对源版本的引用。
- `distilled_documents` 如继续存在，增加 `source_document_id`，而不是让 parse run 反向依附它。

迁移期 DDL 必须在 canonical worker 写入前完成：

1. 同时修改 SQLAlchemy `Table(...)` 与 `init_pg_tables()` 的裸 SQL/migration；不能只改其中一个，因为新库先 `metadata.create_all()`、旧库再执行 migrations。
2. 新建 `document_ingest_requests` 并新增 parse canonical 字段，先兼容 nullable；两表建成后用 ALTER 增加 nullable 双向引用：request `target_parse_run_id → document_parse_runs`、parse `origin_ingest_request_id → document_ingest_requests`，避免 create-order 死锁。入口事务只写 request identity/source/status 和 `kb_documents.current_ingest_request_id` 后入队；worker 成功 claim 后，需要新 parse 时才在事务中写 `parse_run_id/origin_ingest_request_id/source identity/queued/timestamps`、回填 request target 与 `latest_parse_run_id`。
3. 旧 `document_id` / `distillation_run_id` 改 nullable；`document_id → distilled_documents` FK 可保留给非空 legacy row，canonical row 写 NULL，不必为解耦而丢失 legacy 引用完整性。
4. 把 `distillation_run_id` UNIQUE 改为仅 legacy 非空行生效的 partial unique index。
5. `DROP` 并重建 `ck_document_parse_runs_status`，允许 `queued/running/success/partial/failed`。
   同时增加 `graph_status` check：`not_applicable/pending/verified/failed`，默认 `not_applicable`。
6. 对 `parser_backend`、`parse_plan_hash`、`document_ir_hash`、`coverage_state_hash`、`artifact_paths_json` 执行 `DROP NOT NULL`；它们在对应 stage receipt 完成时由应用层强制非空。
   `parse_strategy` 不放宽：worker 在创建 parse row 前必须先解析 OCR policy/effective strategy 并写入；`configured=false` 在 shadow 可解析为 fast + degradation receipt，但禁止 active cutover；真正策略解析失败时只终结 request，不创建 parse row。
7. `persist_parse_run()` 仅在 legacy 写入分支校验 distilled document。
8. canonical cohort 回填完成后，对 canonical rows 增加 `source_document_id IS NOT NULL` 的 partial check/验证；`origin_ingest_request_id` 保持 partial unique；`parse_input_identity_hash` 只建普通查询索引，不能唯一，因为明确 reparse 允许相同 identity 产生新版本。

这组放宽是 Phase 1 的前置 DDL，不得推迟到最终 cleanup。

### D3. Document IR 是不可变事实产物

每个 parse run 产生：

- `source_manifest.json`：固定 source identity、parse policy、artifact path/hash 与 `document_ir_hash`
- `source_packet.json`：从 parser result 归一化的完整 source packet
- 完整 `document_ir.json`
- 原始结构化 OCR payload（如有）
- source coverage ledger
- 从 IR 构建的 `structural_packet.json` 与 `structure_map.json`
- DB 中的结构记录：blocks、tables、cells、coverage units
- hash 与 artifact path

`document_ir.json` 是该 parse run 的完整事实产物；DB 结构记录负责查询、覆盖核验和关系约束。`source_packet`、`structural_packet` / `structure_map` 是从 parser result/IR 可重建的兼容消费投影，不是第二事实源。manifest 必须记录 5 个 canonical JSON（manifest 自身除外为其余 4 个记录 path/hash）；raw OCR payload 由 `raw_artifact_hash + artifact_paths_json` 引用，coverage ledger 由 `coverage_state_hash + artifact_paths_json` 引用。loader 同时核对 IR、raw/coverage（如存在）与 DB hash。任一不一致时 fail closed，不能从 retrieval chunks 反推事实源。

canonical source manifest 不承载 targeted distiller 的模型授权；`bind_model_authorization()` 仍由每个 targeted/Method run 自己调用并把 registry snapshot 写入派生 run manifest。旧 source-ingest manifest 只读兼容到对应 source run 完成迁移，不能把旧模型授权复制成新的 canonical 授权。

Artifact 从 `storage/document-distillation-workbench/<distill-run>` 迁到与蒸馏无关的 canonical 路径：

```text
storage/document-ir/<source_document_id>/<parse_run_id>/
  generations/<projection_write_token>/
```

不引入新存储服务，继续使用部署现有持久卷/本地存储约束。

artifact fencing：每个 lease epoch 只写自己的隐藏临时目录，完成 hash/fsync、token CAS 后原子 rename 为 `generations/<projection_write_token>/`；`document_parse_runs.artifact_paths_json` 只在 CAS 成功后指向该 generation。旧 owner 晚到最多留下未引用 generation，不能覆盖新 owner 的路径；loader 永远从 DB 固定 generation 读取并复核 hash。

### D4. IR schema 升级为 `document_ir/v2`

所有可排序源单元增加：

- `page_no`：1-indexed
- `page_order_index`：该页内来自 parser 的稳定顺序
- `unit_kind`
- `source_item_id`
- `bbox/locator`

规则：

1. MinerU 使用 `pages[].items[].order_index`；缺失时使用该页 item 位置。
2. 表格使用页面 item 中的 table anchor，不再使用“所有表格中的第几个”代替页内顺序。
3. 非结构化 parser 使用原始 page block 顺序生成 `page_order_index`。
4. `unmapped_source_text` 保留在 IR，按原始 locator 尽力定位；不能静默丢弃。
5. 表格跨页时，每行使用自身 `page_no`；该页内仍沿用表格 anchor，行内用 `row_index` 排序。
6. header/footer/reference 保留在 IR；是否进入检索由 projection policy 决定，并在 coverage ledger 记录排除理由。

### D5. 只有一个原文 chunk builder

把 `build_document_source_chunks()` 泛化为与业务入口无关的 canonical projection builder：

```python
build_document_retrieval_chunks(
    document_ir,
    *,
    source_document_id,
    parse_run_id,
    file_id,
    visibility_scope,
    owner_user_id,
) -> list[DocumentRetrievalChunk]
```

它同时处理：

- 正文 sentence windows
- 标题/列表
- 表题、表头路径、表格行、表注
- page/order/source refs

禁止 KB 路径再调用 `_build_body_chunks()` 后单独拼接表格。

### D6. Chunk ID 按 parse run 版本化，三处完全一致

合同：

```text
chunk_id = hash(
  source_document_id,
  parse_run_id,
  canonical_source_identity,
  window_or_row_index,
  text_hash
)
```

- 同一 parse run 重建得到相同 ID。
- 新 parse run 即使文本相同也拥有独立版本 ID，历史 evidence 不会静默漂移到新解析版本。
- `kb_chunks.kb_chunk_id`
- `retrieval_chunks.chunk_id`
- Qdrant payload `chunk_id`

三者必须使用同一个 builder 返回值，任何下游不得重新编号或覆盖。

具体替换 `backend/app/services/document_source_retrieval_service.py:_stable_chunk_id` 的现有 `(run_id, source_identity, text)` 合同；目标签名必须显式接收 `source_document_id`、`parse_run_id`、`source_identity`、`unit_index` 和 `text_hash`。builder 禁止产出空文本 chunk，local/PG/Qdrant 不得各自再次过滤出不同集合。

若 IR 没有任何可检索的非空 source unit，则保留 parse/coverage 事实并将 attempt 标记为 `failed(empty_projection)`；不写空 chunk、不切 active。纯表格文档只要 canonical table-row chunks 非空，不属于 empty projection。

### D7. `kb_chunks` 变为 versioned local projection

新增至少：

- `parse_run_id`
- `chunk_kind`
- `page_order_index`
- `unit_index`
- `source_ref_json`
- `text_hash`
- `projection_hash`
- `projection_status = staged | verified`
- `projection_write_token`

索引：

```text
(doc_id, parse_run_id, chunk_order)
(parse_run_id, kb_chunk_id)
```

历史 parse run 的 chunk 可以与新版本并存。普通文档预览按 `kb_documents.active_parse_run_id` 读取；历史 evidence 按精确 `source_chunk_id + source_parse_run_id` 读取。

`parse_run_id` 对 canonical 原文 chunk 必须非空，但数据库列迁移期保持 nullable，因为 `source_channel='distillation'` 的批准派生 KB、seed 和 legacy producer 不是原文 parse projection，仍按各自版本合同运行。应用层按 parent `kb_documents.source_channel` 强制 canonical source rows 带 parse run；本期不把派生 KB 强塞进 Document IR 生命周期。

现有 `_replace_kb_chunk_rows()` 的 doc 级 `DELETE FROM kb_chunks WHERE doc_id = %s` 必须拆分：canonical staging 只对目标 `doc_id + parse_run_id` 做幂等 replace；只有删除整份文档/受控 cleanup 才允许 all-versions delete。禁止把“文件里的 DELETE 都是 all-versions”作为迁移策略。

### D8. `kb_documents` 保存 latest 与 active 两个指针

新增：

- `latest_parse_run_id`
- `active_parse_run_id`
- `active_projection_hash`
- `last_ingest_stage`（仅 UI/cache，事实以 request row 为准）
- `current_ingest_request_id`
- `availability_state = processing | ready | ready_with_warnings | deferred | failed`
- `ingest_warning_codes_json`

三者 `latest_parse_run_id/active_parse_run_id/current_ingest_request_id` 在相关表创建后以 nullable FK + index 加入；migration 前的 legacy rows 保持 NULL。

语义：

- `latest`：最后一次 canonical parse attempt；可以是 queued/running/failed/success。
- `active`：PG/Qdrant/local 三方校验通过、允许检索的 parse run。
- `current_ingest_request_id`：当前非终态 request 的持久 claim；不复用会被现有 worker 清空的 `active_job_id`。`active_job_id` 只表示一次 ARQ transport/job lease。
- 新版本失败只更新错误和 latest attempt 状态，不清除旧 active。
- canonical source document 的 `is_searchable=true` 必须有 active parse run 且投影回执通过；具名 legacy/derived document 在 `active_parse_run_id IS NULL` 时继续沿用现有 readiness，但读侧强制 `run_id IS NULL`。
- UI 可以同时显示“新版本处理失败；当前仍使用上一可用版本”。
- 状态字段落点冻结：
  - base projection ready：`index_status='success'`、`availability_state='ready'`；
  - OCR/graph/latest-reparse 降级但已有可用 active：`index_status='success'`、`availability_state='ready_with_warnings'`，warning code 写 JSON；不得把 `ready_with_warnings` 直接写进 `index_status`；
  - paused 新上传：`index_status='ingest_deferred'`、`availability_state='deferred'`、`last_ingest_stage='ingest_deferred'`、`parse_status='pending'`、`active_job_id=NULL`，不伪造 queued request；恢复时仅由 resume repair 受控建 request；
  - 无 active 的终态失败：`index_status='failed'`、`availability_state='failed'`；
  - 有 active 的新 request 失败：document 仍保持 `index_status='success'`，warning 标记 latest request failed；失败事实保存在 request row。
- 现有所有 `index_status='success'` readiness/召回判据因此继续把 `ready_with_warnings` 当成可用，把 deferred/failed 排除；UI 从 `availability_state + warning codes` 展示细节。

### D9. 投影先写后切换，不再 delete-first

安全切换顺序：

1. 入口事务写 `document_ingest_requests(queued)` 与 `kb_documents.current_ingest_request_id`，提交后入队 `doc_id + request_id`；queue 失败在补偿事务中把 request 标为 `failed(queue_unavailable)` 并仅在 request 仍匹配时清空 current pointer，不制造 parse version；
2. worker claim 后解析 operation/identity：ensure 可绑定既有 verified run；需要新 parse 时创建 `document_parse_runs(queued)`、更新 `latest_parse_run_id`，再按 stage receipt parse/build/persist IR；
3. 续租并校验 token/epoch，按精确 chunk ID upsert versioned `kb_chunks(projection_status='staged', projection_write_token=current)`；只有当前 lease owner 可删除同一 `doc_id + parse_run_id` 下不属于 current token/当前 ID 集合的旧 epoch staging rows，禁止 doc/all-run delete；写后再次校验 lease；
4. 用 `run_id=parse_run_id` 写 PG staging rows，固定 `is_searchable=false`、`lifecycle_status='active'`、完整 chunk `text_hash` 与 current projection token；写后再次校验 lease；
5. 用相同 IDs 写 Qdrant points，payload 必须带 `run_id=parse_run_id`、完整 chunk `text_hash` 与 current projection token；Qdrant staged point 不靠可见性字段隔离，而靠所有活动查询的 exact active-run filter 隔离；写后再次校验 lease；
6. 对启用 LinearRAG 的文档，以 current token 写同一 parse run 的 versioned graph staging；graph 失败不阻断 base projection 激活，记录 warning 并禁用该 run 的 graph path；
7. 通过显式 admin/staging query 校验 current token 下 local/PG/Qdrant 的数量、chunk ID 集合和完整 `text_hash` 集合，并断言该 run 不存在任何 non-current token rows/points；这些校验 API 必须允许指定 exact run + token，不能走普通活动查询。graph 若成功另做同-token 验证，失败按步骤 6 降级；
8. 锁定 `kb_documents`，核对 `current_ingest_request_id`、lease owner token/epoch、source file hash 和期望旧 active；
9. 在一个 PG 事务内：
   - 只将 current projection token 的目标 run `kb_chunks.projection_status` 改为 `verified`；
   - 只将 current projection token 的目标 run `retrieval_chunks.is_searchable` 改为 true；
   - 更新 `active_parse_run_id/active_projection_hash/status`，清空 `current_ingest_request_id`；
   - 将 request 标为 success/partial；
   - 写 `activated` stage receipt；
10. Qdrant 不做“激活翻转”：pointer commit 后，读侧开始使用新 active run filter；旧/失败/staged points 因 run 不匹配始终不可见。verification 只承认 current token，旧 epoch point 即使残留也不能激活。

任一步失败都不切换 active 指针。旧投影不在本期自动删除；只对用户已确认的测试 cohort 做显式清理。

混合迁移期过滤规则冻结为：

- `active_parse_run_id IS NOT NULL` 的 canonical doc：必须使用 `doc_id + run_id=active_parse_run_id` hard filter；
- `active_parse_run_id IS NULL` 的 legacy/derived doc：必须使用 `doc_id + run_id IS NULL`；Qdrant 等价使用 missing/null `run_id` 条件，不能只按 doc 过滤；
- `run_id IS NOT NULL` 但不等于 document active pointer 的 staged/旧版本：普通 query 一律不可见；只能由 exact-version evidence preview、admin verification 或 allowlist cleanup 访问；
- 多文档查询先按上述两组拆分，再合并排序；
- Gate D 通过前不能移除 legacy 分支，否则未重建文档会从召回中消失。

PG 多文档 canonical 查询使用 `(doc_id, run_id)` pair VALUES/CTE join，不能分别 `doc_id=ANY` 与 `run_id=ANY` 形成交叉匹配。

Qdrant 必须扩展现有能力并在 Phase 3 验收：

1. canonical KB upsert payload 写 `run_id=parse_run_id`；
2. `search_semantic_remote()` 支持 KB canonical 的 `(doc_id, active_run_id)` 成对 hard filter，以及 legacy `doc_ids + run_id missing/null` 兼容查询；canonical 使用 bounded `should` pair clauses，超过 filter 上限时分批调用，不能用两个 `ANY` 集合形成无约束笛卡尔组合；两类结果再按现有 rank contract 合并；
3. 放宽现有 `delete_qdrant_by_run()` 的 `document_source` scope guard，补齐 KB 对应的 projection filter；按 `run_id + projection_write_token` 删除失败 epoch，或按 run 删除明确 cleanup 的精确版本，不调用 doc 级 delete；
4. count/scroll/consistency API 支持 exact KB run；
5. 失败 staging points 可以 run-scoped 回收；回收失败只留下不可见孤儿并告警，不得删除旧 active。

并发读保证：读请求先解析 `doc_id → active_parse_run_id` 快照，再按 exact run 查询。切换事务前读到旧 run 的请求仍能读取保留的旧投影；切换后新请求只读新 run。旧 verified PG rows不在激活事务中置为不可搜索，避免旧快照读者在切换瞬间失去 PG 分支；“是否活动”只由 pointer + exact run filter决定。

### D10. 原文检索统一为 `source_scope='kb'`

- canonical 原文投影统一写 `source_scope='kb'`
- `run_id=parse_run_id`
- `doc_id=source_document_id`
- `file_id=source_file_id`
- `text_hash` 使用 builder 的完整 canonical chunk 文本计算，不能对 PG/Qdrant 截断后的展示文本重新计算
- `projection_write_token` 固定本次 request lease epoch

`retrieval_chunks` 增加 `text_hash` 与 `projection_write_token`；Qdrant payload 增加同名字段。PG `chunk_text` 与 Qdrant `text` 即使因现有展示/传输上限截断，三方一致性仍比较 builder 产生的全文 `text_hash`，不比较截断字符串。

文档问答不再调用 `search_document_source_hybrid(run_ids=source_run_ids)`，而是调用能够强制过滤 `doc_id + active_parse_run_id` 的 KB hybrid search。

`source_scope='document_source'` 在兼容窗口只读；完成迁移后停止写入和查询。

### D11. Evidence 必须固定 parse version

为 `evidence_links` 和 `qc_evidence` 都增加 `source_parse_run_id`。`evidence_links.provenance_json` 与 `qc_evidence.evidence_payload` 同步写入：

```json
{
  "source_document_id": "...",
  "source_file_id": "...",
  "source_file_sha256": "...",
  "source_parse_run_id": "...",
  "source_chunk_id": "...",
  "document_ir_hash": "...",
  "page_no": 8,
  "paragraph_id": "table:...:row:..."
}
```

`evidence_links.kb_chunk_id` 在兼容期保留。对新的 canonical KB evidence，必须满足：

```text
evidence_links.kb_chunk_id
= evidence_links.source_chunk_id
= canonical builder 生成的 kb_chunks.kb_chunk_id
```

若两个 ID 同时存在却不相等，写入和预览都 fail closed。legacy evidence 可只有 `kb_chunk_id` 或 `source_chunk_id`，按原值精确读取；不得在 migration 中猜配到新 chunk。

证据预览：

- 现行 finding：按固定 parse run 与 chunk 读取，即使该版本已不 active；
- 新查询：只能检索 active parse run；
- 找不到固定 chunk 时 fail closed，不允许按标题或相似文本猜测替代。

写入/投影清单冻结为：

- `backend/app/graph/workflow.py`
- `backend/app/skill_runtime/artifacts.py`
- `backend/app/skills_runtime/v2_persistence.py`
- `backend/app/qc_report/projection.py`
- `backend/app/qc_report/compiler.py`
- `backend/app/qc_report/inputs.py`
- `backend/app/external/record_findings_projection.py`

读取/预览清单至少覆盖：

- `backend/app/skill_runtime/load_findings.py`
- `backend/app/services/review_service.py`
- `backend/app/services/review_evidence_preview_service.py`
- `backend/app/services/case_processing_inspector_service.py`
- `backend/app/services/finding_evidence_anchor_service.py`
- `backend/app/services/skill_normalizer/dryrun_service.py`
- `backend/app/graph/nodes/aggregate_findings.py`
- `backend/app/skills_runtime/ab_compare.py`（去重键必须包含 parse version，不能把不同版本同 source ID 合并）
- review 与 skill-run evidence preview API

Gate A 必须用静态测试证明：

1. 所有 `evidence_links` / `qc_evidence` INSERT 均处理 `source_parse_run_id`；
2. 所有 KB evidence read/preview 都按 `source_parse_run_id + source_chunk_id/kb_chunk_id` 精确读取，或明确进入 legacy-ID-only 分支；
3. 任何 canonical evidence 缺 parse run、ID 冲突或找不到固定版本时 fail closed。

不能只封闭写侧，把读侧枚举留到实现期。

### D12. 自动处理的知识文档判据与 OCR 授权真源

#### D12.1 canonical 解析资格与 Skill-KB scope 是两个判据

**判据 A：是否走 canonical ingest。** 新上传按现有 API `upload_origin` 决定：

| upload origin / persisted channel | canonical ingest | Skill-KB scope |
|---|---|---|
| `library → library_upload` | Now | 按 owner/visibility/tier 可进入 |
| `kb → kb_upload` | Now | 正式 KB |
| system library category → `system_kb_upload` | Now | 正式 KB |
| `chat → chat_upload` | Now；维持现有 chat parsed-text 依赖 | 不自动建 Skill 绑定；Default Agent 默认无上下文语料排除；显式引用保留 |
| `case` / `sandbox` | 不在本期；继续各自 case/runtime pipeline | 排除 |
| `chat_artifact` / structured runtime | 不走 canonical document ingest | 排除 |

worker 只信任持久化后的 `files.source_channel` 与 document scope，不依赖未落库的请求参数。走 canonical ingest 还必须满足：受支持的 source 文档类型、`files.lifecycle_status='active'`、存在可读 source file、owner/visibility/tier 合法。

**判据 B：检索 scope 的真实执行点。**

- 审方、点评、病历质控等医疗 Skill 通过 `skill_kb_bindings` 与 `list_bound_doc_ids_for_skills()` / `list_retrieval_chunks_for_skills()` 取范围；canonical ingest 只建 parse/index，绝不自动创建 Skill 绑定。`chat_upload` 因而不会仅凭解析成功进入任何 Skill。
- Default Agent 的**默认无上下文语料**才由 `DEFAULT_AGENT_FORMAL_SOURCE_CHANNELS` 与 `DEFAULT_AGENT_BLOCKED_BACKING_FILE_CHANNELS` 约束；`chat_upload` 继续被该默认范围排除。
- 用户显式 `kb_scope`、document context 或当前 chat 引用保持现有 ACL 后可用行为；本期不把 backing-file denylist 扩展到显式引用路径。
- 三条 scope 路径分别测试，不能用 Default Agent denylist 代替 Skill binding 断言。

现有正式通道逐项冻结：

| `kb_documents/files.source_channel` | 本期数据策略 |
|---|---|
| `library_upload` / `kb_upload` / `system_kb_upload` | 新数据直接 canonical；历史 file-backed rows 分批重建 |
| `chat_upload` | canonical parse = Now；不自动建 Skill binding，Default Agent 默认语料排除，显式引用保留 |
| `legacy` | 有可证明 source file 且进入迁移 allowlist时 canonical；其余保持 `run_id IS NULL`，不得按 channel 整类升级 |
| `kb_submission` | 仅 source file 可证明且在迁移 allowlist 时 canonical |
| `system_kb_repair` | 有合法 source file 时 canonical repair；无 source file 的 seed restore 保持 legacy/derived |
| `document_distillation` | 原始 source file 仅按迁移 allowlist canonical；批准派生 KB 不冒充原文 |
| `distillation` / `manual_distillation` | derived KB，`parse_run_id` 允许空，保留独立版本合同 |
| `seed` / `codex_db_seed` | 无 canonical source file 时永久 legacy/derived；不得伪造 IR |
| `api` | 仅 active + storage available + allowlist 的 source file 可成为候选；当前 deleted/missing file cohort 明确永久 legacy `run_id IS NULL` |
| `external_facade` / `harness_stage1_demo` / `user_uploaded_flowchart` / `chat_artifact` | blocked/transient，不做 canonical migration；保留具名 `run_id IS NULL` 或各自 runtime 生命周期 |
| `sentinel` | virtual sentinel，不做 canonical ingest/migration |
| `skill_md` / `nl_authoring_dryrun_fixture` | Skill authoring/test fixture，不做 canonical document ingest |
| 未列入上表、且只存在于 `files`、无任何 `kb_documents` 支撑的 channel | 自动归为非 canonical/file-only 并在 Phase 0 报告记账，不阻断 Gate A |
| 未列入上表、出现在 `kb_documents.source_channel` 或被 KB doc 引用的 file channel | Gate A 阻断，保持原状态且不创建 canonical request，必须先人工归类后更新本表 |

`DEFAULT_AGENT_FORMAL_SOURCE_CHANNELS` 仍决定正式 KB 资格；上表只决定“能否有 canonical source parse”。Phase 0 必须对账生产常量与本表，新增/遗漏 channel 阻断 Gate A。

判据 A 负责新 API 入口，以上 persisted-channel 表负责 worker/migration；两者必须一致。发现冲突时 Gate A 失败，worker 不以任一表“猜测优先级”继续处理。

因此 legacy null-run 分支不是全部临时：对“有 source file 的 canonical 候选”只保留到迁移完成；对“无 source file 的 seed/derived KB”长期保留。完成条件和 Gate E 只要求 canonical source consumers 不再 doc-only，不能误要求所有 derived KB 伪造 parse run。

#### D12.2 OCR 授权真源

`kb_default_pdf_parse_strategy` 只选择策略，不代表数据外发授权。新增部署级、可审计的 `knowledge_document_ocr_policy` system setting：

```json
{
  "mode": "disabled | local_trusted | external_authorized",
  "configured": false,
  "updated_by": "...",
  "updated_at": "..."
}
```

- migration 默认 `disabled, configured=false`，代码和迁移不得自动改成授权。
- 切 `active` 前管理员必须显式保存一次 policy，使 `configured=true`；管理员可以选择 disabled，但这表示明确接受正文-only/结构降级，不是系统静默替他决定。
- `local_trusted` 只表示部署管理员已确认 OCR adapter 与其后端都处于可信本地边界。
- `external_authorized` 表示部署管理员明确授权知识文档使用外部 OCR。
- 本地自部署 OCR adapter 是否符合 `local_trusted` 由部署管理员依据实际 adapter 后端/网络边界决定；计划不代选。
- document distillation 旧 intake 的逐次授权不能自动提升为部署授权，也不能覆盖该 setting。
- 现有 chat PDF 的 `strategy_override='force_vlm_ocr'` 只是策略请求，同样必须经过该 policy；chat 入口不能绕过授权。
- parse policy snapshot 必须同时记录 default strategy、policy mode、adapter endpoint identity/hash、最终 effective strategy 和降级原因。

未授权时：

- 只允许 `fast` 本地解析；
- 不再静默降级，状态明确为 `ready_with_warnings`；
- warning 为“外部 OCR 未授权，表格结构不可用/未验证”；
- 检索正文可以使用，但表格结构完整度不得标为成功；
- 依赖结构化表格的 Skill/targeted extraction 必须 fail closed。

复杂表格真实文件验收的前置条件是测试部署已由管理员显式选择 `local_trusted` 或 `external_authorized`，并在审计中记录；计划和迁移脚本不得替用户作出该授权。未设置授权时，只验收 fast 正文可用和结构能力明确降级，不能把它计入表格完整性通过。

Gate C 要求 `configured=true` 才允许 active cutover；Gate D/本计划最终完成还要求 mode 为 `local_trusted|external_authorized` 并通过真实复杂表格验收。若管理员显式选择 disabled，可上线正文-only canonical ingest，但本计划的“表格完整”目标仍未完成，不能宣称 Gate D READY。

当前 `get_kb_default_pdf_parse_strategy()` 的 selective OCR 静默 fast 降级要改为“策略解析 + 显式 degradation receipt”，并增加兼容回归。该行为变化属于本计划 Now，不新增供应商、不改变 LLM 模型路由。

### D13. 可选蒸馏只消费 canonical source

`targeted_derivation` / Method distillation 若继续使用：

- 输入固定 `source_document_id + parse_run_id + document_ir_hash`
- 从 canonical Document IR 做完整结构扫描
- 可使用 canonical chunks 定位和展示证据
- 不创建第二套 source ingest、Document IR 或原文索引
- canonical repository 持久化并按 manifest hash 校验 `source_manifest.json`、`source_packet.json`、`document_ir.json`、`structural_packet.json`、`structure_map.json`；
- targeted service 按 `source_document_id + parse_run_id` 从 canonical repository 加载，不再从 source-ingest run directory 读取；
- targeted run 自己执行 `bind_model_authorization()` 并把 registry snapshot 写进派生 run manifest；canonical source manifest 不替它授权；
- 旧 `WORKBENCH_ROOT/<source_run_id>` loader 只读兼容到对应 allowlist 文档成功重建，随后由 Gate E 静态引用检查移除。

派生结果仍与原文切片分开。

### D14. Local、PG、Qdrant 与 Tri-Graph 全部消费者的版本策略属于 Gate A

多版本启用前必须完成以下具名迁移；未列入的直接 `kb_chunks` SQL 由静态测试阻断：

| 消费者 | 目标版本语义 |
|---|---|
| `api/v1/kb.py` chunk count/preview | active-only |
| `api/v1/chat.py:_get_kb_parsed_text` | active-only |
| `kb_worker.py` reindex | request 指定的精确 parse run |
| `kb_service.py` list/count/repair/rebuild/recency | active-only |
| `kb_service.py:_replace_kb_chunk_rows` canonical 写入 | 只 replace `doc_id + parse_run_id`；禁止 doc 级 delete |
| `kb_service.py` 文档删除/allowlist cleanup | 显式 all-versions |
| `general_task_service.py` 全文读取 | active-only |
| `skill_normalizer/source_binder.py` | active-only |
| `skill_normalizer/dryrun_service.py` | evidence 给定 ID 时 exact-version；否则 active-only |
| `review_evidence_preview_service.py` | exact-version |
| `retrieval/linearrag/trigraph_builder.py` | active parse run 构建 |
| `retrieval/linearrag/passage_retrieval.py` | active graph 的 parse run + exact chunk IDs |
| `storage_cleanup_service.py` / `library_file_service.py` | 删除文档时显式 all-versions；普通计数不得混合 |
| `document_distillation_lifecycle_service.py` | derived KB 保持自身 version contract，不套 source active pointer |
| `document_distillation_skill_projection_service.py` | derived KB producer；`parse_run_id` 允许空，不是 canonical source producer |

`retrieval_chunks` 与 Qdrant 必须另有完整清单，不能用 `kb_chunks` 清单代替：

| 消费者 | 目标版本语义 |
|---|---|
| `retrieval/pg_fts.py` KB lexical | canonical `doc+active run`；legacy `doc+run IS NULL` |
| `retrieval/vector_qdrant.py:search_semantic_remote` | canonical 与 legacy 分组 hard filter；禁止 doc-only canonical query |
| `retrieval/pg_qdrant_stack.py` | 先解析 active map，分组调用 PG/Qdrant，再按现有 rank contract 合并 |
| `general_agent_runtime_service.py` doc full text | active-only；query 必须含 scope 与 run |
| `document_grounded_chat_service.py` | active-only/exact document context |
| `tool_runtime/search_skill_kb_tool.py:_table_inventory_rescue/_grounded_lexical_rescue` | active-only；保留 `paragraph_id='table:<id>:index'` builder 合同 |
| `kb_service.py` readiness/count/repair | active-run count；legacy derived 才 doc+null-run |
| `kb_service.py:list_retrieval_chunks_for_skills` | 从 `skill_kb_bindings` 解析 doc 后按 canonical pair/legacy null-run 取数；不得 `require_searchable=False` 后混版本 |
| `vector_qdrant.py` health/count | 比较 `doc_id + run_id`，不再用 doc 全版本总数 |
| `kb_worker.py` / repair cleanup | 只用 run-scoped delete；文档删除才 doc-scoped |
| `library_file_service.py` / `document_source_retrieval_service.py` | canonical active/exact；旧 `document_source` 仅兼容 allowlist |
| `bootstrap.py` seed writes | 明确 derived/legacy `run_id IS NULL` |
| `search_distilled_semantic_remote` / `count_distilled_qdrant_points` | derived scope 自身 version contract，不误套 canonical active pointer |

readiness 判据消费者保持既有 `index_status='success'` 语义；warning 不改变该字段：

| 消费者 | 目标 |
|---|---|
| `vector_qdrant.py` searchable/health | success 的 ready 与 ready_with_warnings 都可用 |
| `linearrag/backfill.py` | success 可进入候选，但按 active run 的 graph status 决定构建/回退 |
| `default_agent_kb_scope_service.py` | success + ACL/scope；warning 不计为 not_indexed |
| `kb_service.py` readiness/list | success 为可用，warning 另透传 |
| `table_batch_authoring_readiness_service.py` | success 不代表表格完整；结构任务另检查 warning/coverage |
| `document_distillation_lifecycle_service.py` | success 允许 source 使用；结构依赖另检查 coverage warning |

ingest 发现/修复判据必须识别 paused deferred：

| 消费者 | 目标 |
|---|---|
| `kb_service.py:_fetch_orphan_repair_candidates` | 显式排除 `index_status='ingest_deferred'` |
| `kb_service.py:_fetch_stale_repair_candidates` | 显式排除 deferred，不改写为 failed、不 legacy enqueue |
| `kb_service.py:_fetch_no_chunk_repair_candidates` | 显式排除 deferred |
| resume repair | 仅在 mode 从 paused 切回 shadow/active 后选择 deferred doc，按 D2 创建 request；每 doc 恰好一次 |

paused 期间普通 startup repair 对 deferred 只能统计/告警，不能投递旧 `index_kb_document(doc_id)` 单参任务，也不能改写 `parse_status/active_job_id`。

LinearRAG/Tri-Graph 属于 Now，且必须覆盖整个调用面：

- `trigraph_entities` / `trigraph_edges` 同时增加 `parse_run_id`，索引与唯一性包含 run；
- `trigraph_builder.build_trigraph_for_document` 签名改为 `doc_id + parse_run_id`，只 run-scoped delete/insert，只读精确 versioned `kb_chunks`；
- 两张 graph 表同时写 `projection_write_token`；builder 每个 delete/insert stage 受 lease token/epoch fencing；
- `services/trigraph_orchestrator.py:maybe_build_trigraph` 与 `ingest_service.should_build_trigraph` 接收 request/parse run；
- `passage_retrieval.py`、`entity_activation.py`、`query_router.py` 按 document active parse run 查询；
- `backfill.py` 只能为指定 active/allowlist run 构建，不能用 doc-only LEFT JOIN 判断完成；
- `pg_qdrant_stack.py:_has_trigraph_data` 同时解析 document active run；active parse 的 graph verified 映射 `kb_documents.graph_status='success'`，failed 映射 `failed`，not-applicable 按原因映射现有 `disabled|skipped`；active switch/rollback 同步恢复该 run 的 `graph_status + graph_entity_count + graph_domain + graph_domain_stale` 整组 projection metadata；
- graph 保持现有 best-effort 产品语义：graph staging 成功则该 run `graph_status=verified`；失败时 base local/PG/Qdrant 仍可激活为 `ready_with_warnings(graph_failed)`，该 active run 的 graph path 禁用；
- 查询发现 active graph 缺失/failed 时，只能回退到同一 active run 的普通 KB retrieval；不能读旧 graph；
- 旧 graph 在新 run 激活前继续服务旧 active；失败的新 graph 不影响旧 active；不允许新旧 chunk 边混召。

新增静态 gate：生产代码中任何 `FROM/JOIN kb_chunks`、`FROM/JOIN retrieval_chunks`、Tri-Graph SQL、Qdrant KB filter/delete/count 构造点，以及 `search_retrieval_chunks_fts/search_semantic_remote/list_retrieval_chunks_for_skills` 等 helper 调用点必须命中以下之一：

- 带 `parse_run_id`/active CTE；
- 按全局唯一 `kb_chunk_id + source_parse_run_id` 精确读取；
- 明确为 `run_id IS NULL` 的 legacy/derived 兼容；
- 在代码注释和测试中明确为 all-versions 文档删除/迁移操作。

静态 gate 之外必须有运行时测试，证明 staging point/row 在 pointer 切换前对 PG、Qdrant、Tri-Graph 和所有 rescue/full-text 路径均不可见。

另把 `pg_qdrant_stack.py:_has_trigraph_data` 作为具名 gate：即使它只查 `kb_documents.graph_status`，也必须校验/映射 `active_parse_run_id`，避免 doc-level success 指向旧图。

### D15. Canonical/legacy 分组与 Qdrant 分批不能改变全局 rank 语义

现有 `_merge_hybrid_hits()` 的 RRF 使用列表位置，不能把每个分组/批次各自从 rank 0 开始后直接二次合并。目标合同：

1. lexical 与 semantic 两个 branch 各自在每个 pair batch 取全局 `candidate_limit` 条（不是 `candidate_limit / batch_count`）；
2. 分别 union/dedupe 全部 lexical candidates 与 semantic candidates；
3. lexical 的目标全局稳定键为 `(lexical_score DESC, updated_at DESC, chunk_id ASC)`；`pg_fts.py` 的三个 SELECT 分支必须同时把 `updated_at` 投影/透传，并把 SQL `ORDER BY` 改为 `lexical_score DESC, updated_at DESC, chunk_id ASC`，使 per-batch LIMIT 与 union 后截断同构。semantic 使用 `(vector_score DESC, chunk_id ASC)` 的统一后处理；
4. union 后各 branch 先按上述全局键截断到 `candidate_limit`，再且只再调用一次 `_merge_hybrid_hits()`，按现有 `0.55 lexical + 0.35 semantic + 0.10 rrf` 公式赋 rank；
5. canonical/legacy 只是 filter execution 分组，不拥有独立权重或独立 rank 起点。

回归要求：单次 query 与 pair-filter 分组/分批都使用同一 `(score, updated_at, chunk_id)` lexical 基线和同一 semantic 基线；在同一候选全集、同一 global candidate limit 下，top-k chunk ID 集合与顺序必须完全一致。若底层 ANN 本身返回不同候选，测试必须分开报告 candidate recall，不得用重新加权掩盖。

该第三键不是可选 polish：当前批量 upsert 使用同一事务 `now()`，同批 chunks 的 `updated_at` 相同；空 tsquery fallback 的 lexical score 只有少数固定档位。若 SQL LIMIT 前不加 `chunk_id ASC`，不同 batch 会在大量 ties 中任意截断，Python 全局排序无法补回已丢候选。

---

## 5. 目标数据流

```mermaid
flowchart LR
    U["Library / KB / Chat 上传 source 文档"] --> F["files"]
    F --> D["kb_documents canonical document"]
    D --> Q["canonical ingest job"]
    Q --> P["共享 Parse Plan 与 Parser"]
    P --> IR["Document IR v2 不可变事实产物"]
    IR --> DB["document_parse_runs + blocks/tables/cells/coverage"]
    IR --> C["canonical chunk builder"]
    C --> L["versioned kb_chunks"]
    C --> PG["PG retrieval_chunks scope=kb"]
    C --> V["Qdrant scope=kb"]
    L --> G["三方 ID/hash/count gate"]
    PG --> G
    V --> G
    G --> A["PG 事务切换 active_parse_run_id"]
    A --> QA["问文档"]
    A --> S["医疗 Skills Evidence Runtime"]
    A --> TD["可选 Method/定向整理"]
    D --> SP["Scope resolver"]
    SP -->|"无 skill binding"| X["不进入医疗 Skill 默认范围"]
    SP -->|"chat backing file"| DA["不进入 Default Agent 无上下文语料"]
    SP -->|"显式 document context + ACL"| QA
```

---

## 6. 状态与失败语义

### 6.1 新上传

```text
uploaded
→ queued
→ parsing
→ ir_persisting
→ projecting
→ verifying
→ ready | ready_with_warnings
```

失败：

```text
queued/enqueue failed              → failed(queue_unavailable), 无 active
parsing failed                     → failed(parse_failed), 无 active
IR persist/hash failed             → failed(ir_failed), 无 active
PG/Qdrant/verification failed      → failed(index_failed), 无 active
Tri-Graph staging failed           → base projection 继续验证；成功后 ready_with_warnings(graph_failed)，该 run 禁用 graph
```

`parse_status='partial'` 表示 IR 已持久化但 coverage 或结构能力降级；投影验证完成后，document 可用状态映射为 `ready_with_warnings`。只有 OCR 授权策略允许且结构 coverage gate 通过时，才可声称表格结构 `ready`。

这里的 `ready/ready_with_warnings` 是 `availability_state`，不是 `index_status` 新值；两者都使用现有 `index_status='success'`。只有 paused 的 deferred 使用 `index_status='ingest_deferred'`，无 active failure 使用 `failed`。完整映射以 D8 为准。

上表的 `failed(...)` 是 request/document 展示状态。若 parser/IR 已 verified 而后续 PG/Qdrant/graph 失败，`document_parse_runs.parse_status` 保持 `success|partial`，只有 request 标为 `failed(index_failed)`；后续可用 `projection_repair` 指向该 parse run，不能把可靠 IR 错标成 parse failed。

### 6.2 已有活动版本的 reparse

```text
active v1
→ processing v2
→ v2 成功校验
→ active pointer v1 → v2
```

任一失败：

```text
v2 failed
→ active 仍为 v1
→ is_searchable 保持 true
→ UI 显示 v2 失败、继续使用 v1
```

### 6.3 并发和重试

- `kb_documents` 行锁 + `current_ingest_request_id` 是同一文档的线性化边界；`active_job_id` 只保留现有 ARQ transport 可观测性，不承担幂等。
- 入口创建 request 时先锁 document：已有非终态 ensure 时返回同一 request；已有非终态 reparse/repair 时返回明确 `ingest_in_progress` 冲突，不覆盖 current pointer。每个 document 同时最多一个非终态 request。
- request claim 必须比较 `request_id + source file hash + lease`；worker payload 固定为 `doc_id + request_id`。
- 解析完成提交前再次检查文件身份没有变化。
- 相同 `request_id` 的重复投递：
  - terminal success/partial/failed：返回原结果，不再执行；
  - queued：CAS 分配新的 owner token/epoch 并 claim 为 running；
  - running 且 lease 有效：拒绝第二 worker；
  - running 且 lease 过期：CAS 提升 epoch/更换 owner，核验 stage receipts 后由同一 request 恢复。
- 所有 artifact persist、local/PG/Qdrant/graph staging、receipt 与 activation 都必须验证 current owner token/epoch；仅 request_id 相同不构成写权限。
- 普通 `ensure` 在同一 `parse_input_identity_hash` 已有 verified success 时复用并把 request 指向该 run；用户/API 明确 `reparse=true` 时总是分配新的 `parse_run_id`，即使 identity 相同。
- 受控 stage exception 把 request/新 parse 标成 terminal failed；用户点击 retry、`retry_kb_index` 或 admin repair 后创建新 request。失败 attempt 不在原 ID 上复活。
- 当前 `KBWorkerSettings.retry_jobs=False` 不改变上述合同；本期显式重放来源只有：
  1. 同一 ARQ message 的重复投递；
  2. startup repair 对 lease 过期的非终态 request 重新入队同一 request；
  3. `POST /api/v1/kb/repair` 对非终态 request 做同 ID 恢复，或对 terminal failure 创建新 request；
  4. 用户 retry/reparse：分别创建新 `ensure`/`reparse` request。
- 旧 job 晚到必须因 request/lease 不匹配退出，不能覆盖新 request 的 latest/active pointer。
- reindex-only 建立 `projection_repair` request 并固定 `target_parse_run_id`，只能读取该 run 的 IR/`kb_chunks`，不能读取“当前 doc 下任意 rows”。
- `projection_repair` 默认不改变 active pointer：修复当前 active 的缺失投影后保持 pointer；修复历史 run 只得到 verified historical projection。回切历史版本必须走独立、审计化 rollback action 并核验 expected current active。

---

## 7. 实施步骤

### Phase 0 — 基线冻结与迁移清单

**只读，不改数据。**

1. 导出：
   - `files ↔ kb_documents ↔ document_parse_runs ↔ distilled_documents`
   - 每个 doc 的 local/PG/Qdrant count、ID/hash
   - `skill_kb_bindings`
   - `evidence_links` 中被引用的 chunk
   - `qc_evidence` 中被引用的 chunk
   - `pg_indexes` 中 `uq_kb_documents_source_file` 是否真实存在
   - `skill_versions.method_source_doc_id` 的现存 ID 空间
   - 快照采集时间、代码 commit、PG/Qdrant collection identity，避免把本计划中的 2026-07-29 数量当作实施时事实
   - `DEFAULT_AGENT_FORMAL_SOURCE_CHANNELS`、blocked backing channels，以及 `files.source_channel` 与 `kb_documents.source_channel` 两列各自的 distinct values/组合（两列可能不同）
2. 生成三类 cohort：
   - A：已有 KB doc、无 document source
   - B：同一 file 同时有 KB 与 document source
   - C：只有 document source、无 KB doc
3. 明确允许删除重建的测试 `file_id/doc_id/parse_run_id` allowlist。
4. 保存验证报告，不执行 broad cleanup。
5. 生成 local/PG/Qdrant/Tri-Graph 全量消费者清单，按 D14 标记 active/exact/legacy-null/all-versions/derived 策略；未分类 SQL/filter 阻断 Gate A。
6. 对当前传空 `doc_ids`、实际恒返回空的 `kb_service.py` retrieval 调用点标记为 dead consumer并删除/修复，不得给死代码伪分配版本语义。
7. `source_channel='legacy'` 进入 canonical migration allowlist 必须同时有既存 KB doc、active/readable source file，且未被 case/sandbox/runtime 关联；case/sandbox 上传虽持久化成 legacy，但没有 KB doc，明确排除。

交付：`tasks/document-ir-convergence-baseline-YYYY-MM-DD.{json,md}`。

### Phase 1 — Additive schema 与 canonical loader

涉及：

- `backend/app/core/database_pg.py`
- `backend/app/retrieval/pg_fts.py`（`retrieval_chunks` DDL/ensure_pg_schema 的真实属主）
- `backend/app/services/document_parse_orchestrator_service.py`
- 新建 `backend/app/services/document_ir_repository_service.py`

任务：

1. 添加 `document_ingest_requests` 与 D2/D7/D8/D10/D11 字段、约束和索引；`retrieval_chunks.text_hash/projection_write_token` 在 `pg_fts.ensure_pg_schema` 同步迁移，并覆盖 `_schema_verified` 进程缓存下的升级/首次请求；同一 Phase 增加 `trigraph_entities.parse_run_id/projection_write_token`、`trigraph_edges.parse_run_id/projection_write_token` 及 run-inclusive 索引/约束，不能等 Phase 3 写 graph 时再补列。
2. 先执行 D2 的兼容 DDL：放宽旧 NOT NULL/FK/UNIQUE，确保 canonical row 可写；不得把这一步推迟到 cleanup。
3. 将 parse-run persistence 改为绑定 `source_document_id`，实现 request table/lease/stage receipts 与随机版本 `parse_run_id`。
4. 抽出：
   - `persist_document_ir()`
   - `load_document_ir(parse_run_id)`
   - `verify_document_ir_artifacts()`
5. 将 canonical artifacts（含 structure artifacts）写入独立路径。
6. 支持 legacy rows 的只读兼容，但新写入不得依赖 distillation run。
7. 增加 local/PG/Qdrant/Tri-Graph 静态 gate 与 D14 消费者迁移清单。

迁移以兼容方式展开：Phase 1 只执行 canonical row 可写所必需的旧约束放宽/替换，并保留旧字段与 legacy read；旧列删除、legacy read 删除和最终 schema 收紧只能在重建与 cutover gate 通过后执行。

### Phase 2 — IR v2 与统一 projection builder

涉及：

- `backend/app/services/document_mineru_ir_service.py`
- `backend/app/services/document_distillation_ir_service.py`（后续重命名为中立名称，兼容 import 保留薄 wrapper）
- `backend/app/services/document_source_coverage_service.py`
- `backend/app/services/document_source_retrieval_service.py`（抽出中立 builder）
- `backend/app/services/kb_service.py`

任务：

1. 实现 `page_order_index` 合同。
2. 用 IR v2 同时生成正文和表格 chunk。
3. chunk 写入完整 `source_ref_json` 与 hash。
4. 删除 `_build_body_chunks + _build_table_chunks + _merge_body_and_table_chunks` 作为生产主路径；兼容函数只服务旧测试直至迁移完成。
5. 为 IR v1 loader 提供明确兼容或要求重建，禁止把缺失 page order 猜成准确顺序。

### Phase 3 — KB worker 改用 canonical ingest

涉及：

- `backend/app/kb_worker.py`
- `backend/app/services/kb_service.py`
- `backend/app/services/upload_service.py`
- `backend/app/services/ingest_service.py`
- `backend/app/services/library_file_service.py`
- `backend/app/services/skill_asset_import_service.py`
- `backend/app/services/system_settings_service.py`
- `backend/app/services/kb_service.py` 中 startup repair / repair candidates
- `backend/app/api/v1/kb.py:repair_kb`

任务：

1. worker 只调用共享 parse plan/parser。
2. API/repair 先持久化 request，再入队 `doc_id + request_id`；按 lease/stage receipt claim/replay，相同 request 不新建 parse，明确 reparse 创建新 request/version。
   入口枚举必须包含 `library_file_service.reprocess_file()` existing-doc 重解析与 `skill_asset_import_service` KB 入库分支；两者不得保留单参 `index_kb_document(doc_id)`，paused 时也不得创建 request或改写 deferred 的 `parse_status/active_job_id`。
3. 完整构建并持久化 Document IR。
4. 生成 versioned local chunks。
5. 按 D9 写不可见 staging PG/Qdrant/graph，再用 exact-run + current-token admin query 验证；`build_trigraph_for_document` 的两条 doc 级 DELETE 同批改为 run/token-scoped，graph 失败按 D14 降级而不阻断 base projection。
6. 只在 gate 通过后通过 PG 事务切 active pointer；Qdrant 可见性完全由 pointer-resolved run filter控制。
7. repair/reindex 创建 `projection_repair` request 并使用指定 parse run；实现 KB run-scoped Qdrant search/count/delete。
8. 新上传、reparse、startup repair 共用同一状态合同。
9. 按 D12 把 `library/kb/system/chat` file-backed 文档送入 canonical ingest；chat 不自动创建 `skill_kb_bindings`、Default Agent 默认语料排除、显式引用保留，不再误写成“不解析 chat”。
10. 实现 D12 的 OCR policy 真源与 degradation receipt；默认 disabled，只有已审计的管理员配置才能选择 local/external OCR。
11. 实现 paused 的 deferred-doc 合同与 resume repair；paused 不创建 request，in-flight 只 drain 不 abandon；普通 startup repair 的 orphan/stale/no-chunk 三类查询都显式排除 deferred，不能 legacy enqueue 或改成 failed。

### Phase 4 — 原文入口与消费者切换

涉及：

- `backend/app/api/v1/document_distillation.py`
- `backend/app/services/document_distillation_workspace_service.py`
- `backend/app/services/document_distillation_lifecycle_service.py`
- `backend/app/services/document_grounded_chat_service.py`
- `backend/app/services/document_dual_layer_rag_service.py`
- `backend/app/services/document_targeted_derivation_service.py`
- `backend/app/services/default_agent_kb_scope_service.py`
- `backend/app/services/general_agent_runtime_service.py`
- `backend/app/services/table_batch_authoring_readiness_service.py`
- `backend/app/services/trigraph_orchestrator.py`
- `backend/app/services/tool_runtime/search_skill_kb_tool.py`
- `backend/app/retrieval/pg_qdrant_stack.py`
- `backend/app/retrieval/pg_fts.py`
- `backend/app/retrieval/vector_qdrant.py`
- `backend/app/retrieval/linearrag/trigraph_builder.py`
- `backend/app/retrieval/linearrag/passage_retrieval.py`
- `backend/app/retrieval/linearrag/entity_activation.py`
- `backend/app/retrieval/linearrag/query_router.py`
- `backend/app/retrieval/linearrag/backfill.py`

任务：

1. library file intake 改为“解析 canonical document 状态/确保 canonical ingest 已入队”，不再创建 source ingest。
2. source chunk list 改读 `active_parse_run_id` 对应 `kb_chunks`。
3. 文档 chat context 固定 `source_document_id + active_parse_run_id + document_ir_hash`。
4. KB hybrid search 实现 D9 的 canonical/legacy 分组过滤，不能让未重建文档消失。
5. targeted derivation 从 repository loader 读 Document IR、source packet、structural packet 与 structure map。
6. 双层 RAG 中“原文层”与“普通 KB 层”不再重复检索同一 file。
7. 保留 derived/current approved knowledge 的独立业务语义，但不把它当原文事实源。
8. LinearRAG/Tri-Graph 按 D14 版本化并随 active pointer 切换。
9. `general_agent_runtime_service` 全文读取、table inventory rescue、readiness/health count 全部改为 active/exact 版本，且保留 table index paragraph ID 合同。
10. 按 D15 让 `pg_fts.py` 三个 SQL 分支 SELECT/返回 `updated_at`，并把 SQL ORDER BY 改为 `lexical_score DESC, updated_at DESC, chunk_id ASC`；分组/分批候选 union 后按同一稳定键截断 global candidate limit，再做一次 hybrid merge；不得二次 RRF。

### Phase 5 — Evidence 与预览版本锚定

涉及：

- `backend/app/core/database_pg.py`
- `backend/app/graph/workflow.py`
- `backend/app/skill_runtime/artifacts.py`
- `backend/app/skills_runtime/v2_persistence.py`
- `backend/app/qc_report/projection.py`
- `backend/app/qc_report/compiler.py`
- `backend/app/qc_report/inputs.py`
- `backend/app/external/record_findings_projection.py`
- `backend/app/skill_runtime/load_findings.py`
- `backend/app/services/review_service.py`
- `backend/app/services/review_evidence_preview_service.py`
- `backend/app/services/tool_runtime/kb_citation_audit.py`
- `backend/app/services/case_processing_inspector_service.py`
- `backend/app/services/finding_evidence_anchor_service.py`
- `backend/app/services/skill_normalizer/dryrun_service.py`
- `backend/app/graph/nodes/aggregate_findings.py`
- `backend/app/skills_runtime/ab_compare.py`

任务：

1. retrieval hit 透传 `parse_run_id/document_ir_hash/source_file_sha256`。
2. `evidence_links` 与 `qc_evidence` 所有 persistence 写 `source_parse_run_id`。
3. preview 同时核对 `source_id + source_parse_run_id + source_chunk_id`。
4. evidence guardrail 不因索引收敛而放宽；无可靠 KB evidence 仍 blocked/insufficient。
5. 静态测试枚举并锁定所有 evidence INSERT 与 read/preview resolver，缺一条即失败。

### Phase 6 — UI 最小适配

不做视觉重设计。

涉及：

- `frontend/src/components/library/FileDetailPanel.tsx`
- `frontend/src/components/skill-editor/EnhancedFilePicker.tsx`
- `frontend/src/app/(admin)/kb/page.tsx`
- `frontend/src/app/(admin)/document-distillation/documents/[documentId]/page.tsx`
- `frontend/src/lib/document-distillation-workbench.ts`
- `frontend/src/lib/api.ts`
- `backend/app/services/library_file_service.py` 与 KB 文档列表 API（availability/warning payload）

任务：

- 上传后直接显示自动状态。
- paused 模式显示“已接收，索引暂缓”，不伪装成 queued/running。
- UI 只用 `availability_state + ingest_warning_codes_json` 区分 ready/warning/deferred；不能把展示词反写成新的 searchable `index_status`。
- EnhancedFilePicker 不把 deferred 显示成 ready/已索引，并显示明确徽章；KB admin 页不直接裸渲染 `ingest_deferred` 内部值。
- KB admin 的 ready/processing/failed 计数桶把 deferred 单列，不得因 `parse_status='pending'` 计入“处理中”；deferred 期间禁用重解析/重建按钮。
- EnhancedFilePicker 对 deferred 显示“索引暂缓”、不显示“已索引”；勾选/绑定语义保持现状不变，不能因文案歧义擅自禁止显式绑定。
- library file payload 与 KB 文档列表 API 外露 `availability_state`、`ingest_warning_codes_json`，否则前端不得猜测 warning/deferred。
- 删除/隐藏“建立文档知识”主操作。
- 显示 active 与 latest attempt 差异。
- “问文档”只在 active projection ready 时启用。
- 表格结构不完整时显示明确 warning，不声称完全可用。

### Phase 7 — 受控重建与旧路径退出

1. 先重建 allowlist 中的测试文档。
2. 每份文档校验：
   - Document IR hash
   - table/row/cell count
   - local/PG/Qdrant ID 集合与 hash
   - source preview
   - Skill evidence preview
3. C 类 source-only 文件先创建 canonical KB doc，再重建。
4. B 类双路径文件切 canonical active 后，删除其测试 `document_source` rows/points。
5. 停止新建 `source_ingest`。
6. 确认代码无活动 `document_source` query/write 后，删除旧写入逻辑；旧数据清理由 allowlist 驱动。
7. allowlist 若删除旧 parse run，先显式处理 `document_projection_assets` 等非 CASCADE FK，再按 graph → chunks/retrieval → blocks/tables/cells/coverage → parse run 的依赖顺序删除；默认不删历史 verified run。
8. 最后才删除已无消费者的 distillation ownership 旧列/约束；`run_id IS NULL` 的具名 seed/derived 合同与 nullable `kb_chunks.parse_run_id` 保留，不做错误的全表收紧。

---

## 8. 兼容、灰度与回滚

### 8.1 Feature flag

使用单一迁移开关，例如：

```text
DOCUMENT_IR_UNIFIED_INGEST_MODE=paused|shadow|active
```

- `paused`：入口仍可保存 file/document，但**不创建 request、不占用 `current_ingest_request_id`**，document 标记 `ingest_deferred`；已经 running 的 request 继续 drain 到终态，不能半途 abandon。恢复为 shadow/active 后 startup repair 为 deferred docs 创建新 request。
- `shadow`：生成 canonical IR/projection 并做一致性比较，不切 active。
- `active`：新上传与重建文档使用 canonical active pointer。

不得为同一文件在 shadow 阶段再次调用 parser；shadow 比较必须复用同一次 ParseResult/IR。

feature flag 只控制新 request 的创建/激活，绝不把 canonical 文档读法退回 doc-only。mixed version-safe reader 是 schema 启用后的永久安全合同，不受 flag 关闭。切入 paused 前要先停止新 claim 并等待/观察在途 request drain；不得把非终态 request 静默改成 abandoned。

### 8.2 Rollback

- active pointer 切换前失败：无需回滚，旧版本未变。
- active pointer 切换后出现读取问题：将 pointer 回切到上一 verified parse run。
- feature flag 可暂时回 `paused` 停止新激活；已激活文档靠 pointer 精确回滚，不得退回 doc-only 或重新启用双解析写入。
- 旧投影在稳定窗口前不自动 GC。
- schema 删除和旧数据删除是最后一步；执行前另行列出精确 SQL 与 allowlist，并取得实施阶段授权。

### 8.3 不可接受的回滚方式

- 不删除原始 `files`
- 不清空全部 `kb_documents` / `kb_chunks`
- 不清空 Qdrant collection
- 不靠标题匹配恢复 evidence
- 不用“重新上传一遍”替代版本回滚

---

## 9. 测试与验证

### 9.1 单元测试

必须覆盖：

1. parse identity 与幂等：
   - 同一 `request_id` 重放只产生一个 request，且不重复已经持久化完成的 parser/IR stage；
   - 普通 ensure 对 verified same identity 复用；
   - 显式 reparse 对相同 identity 仍产生新的随机 `parse_run_id`；
   - lease 有效时第二 worker 拒绝，lease 过期时同 request 按 receipt 恢复；
   - terminal failed 的 retry 创建新 request，不复活旧 request；
   - 旧 lease epoch worker 在 parser 返回、staging 写前后、receipt 和 activation 均被 fencing；不同 epoch 数据不能共同通过 gate；
2. IR v2 page order
3. table header path、rowspan/colspan、caption、footnote
4. cross-page row ordering
5. body/table interleave
6. chunk ID determinism
7. same IDs for local/PG/Qdrant payload
8. active/latest state transitions
9. stale job cannot activate
10. parse/IR/index failure keeps old active
11. canonical doc 使用 `doc_id + active parse run`；legacy/derived doc 使用 `doc_id + run_id IS NULL`；混合多文档查询两组都能召回且不混版本
12. `evidence_links` 与 `qc_evidence` 的所有写入都固定 parse version，preview 用 fixed-version lookup
13. source-only intake no longer creates source ingest，但 structure artifacts 仍可由 canonical IR 读取
14. `upload_origin=library|kb|chat` 落成对应 persisted channel并走正确 parser；canonical 化不为 chat 自动建 `skill_kb_bindings`，Default Agent 默认语料排除 chat，但显式 document/chat 引用仍可检索；case/sandbox 不走该路径
15. OCR policy 三种模式、默认 disabled、未授权时 `index_status='success' + availability_state='ready_with_warnings'`，既有 readiness 消费者仍可读正文，结构依赖消费者 fail closed
16. LinearRAG graph 只读取/查询一个 parse run；新 graph 失败不能与旧 graph/chunk 混用
17. local/PG/Qdrant/Tri-Graph 静态枚举：所有生产消费者都具有 active/exact/legacy-null/all-versions/derived 之一
18. `kb_chunk_id` 与 `source_chunk_id` canonical 同值约束，以及 evidence 全量读侧 fixed-version/legacy 分支
19. grouped/batched retrieval 在同一候选集、同一 `(score, updated_at, chunk_id)` 基线与 global candidate limit 下，与单查询 top-k ID/顺序完全一致；专门构造同 `updated_at`、同 lexical score、总数超过 candidate limit 的 ties，重复执行仍稳定
20. paused 时新上传写 `index_status='ingest_deferred' + availability_state='deferred' + parse_status='pending' + active_job_id=NULL`、不创建/current claim request；运行完整 startup repair（含 35 分钟 stale 模拟）后四字段不变且无队列投递，但 deferred 仍出现在 repair 统计/告警；在途 drain；恢复后每 doc 恰好创建一个 request
21. `chat_upload/legacy/sentinel/skill_md/nl_authoring_dryrun_fixture` 按 D12 表归类；未知 file-only/no-KB-doc channel 记账但不阻断，未知 KB-backed channel 不创建 canonical request且 Gate A 报错

优先复用并修订：

- `backend/tests/unit/test_kb_table_projection.py`
- `backend/tests/unit/test_document_distillation_ir_service.py`
- `backend/tests/unit/test_document_parse_orchestrator_service.py`
- `backend/tests/unit/test_document_source_retrieval_service.py`
- `backend/tests/unit/test_kb_index_reliability.py`
- `backend/tests/unit/test_library_api.py`
- `backend/tests/unit/test_document_grounded_chat_service.py`
- `backend/tests/unit/test_search_skill_kb_tool_builder.py`
- `backend/tests/unit/test_kb_citation_audit.py`

### 9.2 PostgreSQL/Qdrant 集成测试

每个测试文档验证：

```text
set(kb_chunks.kb_chunk_id where parse_run_id=active)
==
set(retrieval_chunks.chunk_id where source_scope='kb' and run_id=active)
==
set(Qdrant.chunk_id where source_scope='kb' and run_id=active)
```

上述 Qdrant 集合断言只能通过新增的 exact-run scroll/count API 执行；在该原语实现并验证前 Gate B 必须失败，不能用 doc 总数近似。

并比较：

- count
- builder 全文 `text_hash` 集合
- doc/file/parse identity payload
- page/paragraph/source refs

失败注入：

- Redis enqueue unavailable
- parser raises / returns failed
- IR persist hash mismatch
- PG upsert partial/failure
- Qdrant upsert partial/failure
- worker crash before/after active switch
- reindex replay旧 parse run
- 两个 reparse 并发
- LinearRAG graph staging 失败

两个 reparse 并发的预期结果固定为：一个 request 被创建并 claim，另一个收到 `ingest_in_progress`，不能靠“最后写入 wins”覆盖 current/latest。

LinearRAG graph staging 失败的预期结果固定为：base local/PG/Qdrant 通过后 active 切换，document 为 `ready_with_warnings(graph_failed)`；graph query 不读旧 run，回退同 active run 的普通 KB retrieval。

增加长解析 fencing 注入：worker A 的 parser 阶段跨过模拟 lease expiry，worker B 以新 epoch claim；A 返回后在 artifact/staging/activation 前均被拒绝，三方 verified rows/points 的 projection token 只能来自 B。

必须覆盖两个 staging 可见性窗口：

1. 已有 canonical active v1，v2 已写 local/PG/Qdrant/graph 但 pointer 未切：所有普通 lexical、semantic、table/grounded rescue、full-text、LinearRAG、`chat.py:_get_kb_parsed_text`、KB preview/count、source binder、general task，以及 `list_retrieval_chunks_for_skills` 的 recency 分支只返回 v1；exact admin query 可见 v2。
2. legacy doc 的 active pointer 为 NULL，canonical v1 已 staging：普通 legacy query 只返回 `run_id IS NULL` 的旧 rows/points，不得看到 v1 staging。

激活后所有普通路径只返回新 active；失败 staging 的 run-scoped cleanup 不删除旧 active。另模拟“请求先读到旧 pointer、随后发生切换”，确认旧 verified projection 保留并能完成该请求。

再执行一次 pointer v2 → v1 回切，确认旧 PG rows 仍 searchable、旧 Qdrant points 仍存在、所有普通路径重新只返回 v1。

迁移兼容集成用例：

- 旧 `document_parse_runs` row 仍能读取，canonical row 不需要 `distilled_documents`；
- 旧 `distillation_run_id` partial unique、request PK 与新 parse `origin_ingest_request_id` partial unique 同时成立；
- canonical `kb_chunks.parse_run_id` 非空，derived/legacy row 可空；
- `active_parse_run_id IS NULL` 的未重建 KB 文档在 shadow/active 模式仍可召回；
- `document_ingest_requests` 的 request/lease/receipt 状态机与 `kb_documents.current_ingest_request_id` 一致；
- `source_channel='distillation'` 的 derived KB 在 canonical + legacy 混合查询中只走 `run_id IS NULL` 且仍可召回；
- OCR policy `configured=false` 阻断 active cutover；显式 disabled 只能得到正文 warning；trusted/authorized 才能通过表格 Gate D；
- `uq_kb_documents_source_file` 缺失或历史重复时 Gate A 明确失败，不静默继续。

### 9.3 真实文件验收

至少：

1. 慢性酒精相关性脑损害指南：核对第 4 页 Table 2 与原文位置。
2. 一份跨页表格：核对后续页 rows 的页码、表头路径与顺序。
3. 一份 DOCX/MD/TXT：核对非 PDF 自动处理。
4. 一份无表格 PDF：确保不会因 table gate 误报失败。

复杂表格两份样本只能在测试部署已显式记录 `local_trusted` 或 `external_authorized` 时计入通过；否则该轮只证明正文 fallback 与 warning 正确，表格验收仍为阻断项。

验证项目：

- 原文件视觉对照
- IR unit coverage
- source preview 顺序
- 问文档引用
- 一个实际医疗 Skill 的 KB evidence 与预览
- 对同一真实文件触发一次失败 reparse：确认旧版本仍可检索、既有 evidence 仍按旧 parse/chunk 预览，失败 staging 不出现在任何普通查询

### 9.4 前端回归

- 上传后自动状态
- queue failure/retry
- ready_with_warnings
- previous active + latest failed
- 问文档 enable/disable
- 证据点击定位
- 不再出现“建立文档知识”

### 9.5 构建与完整回归

实施完成后至少运行：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_kb_table_projection \
  backend.tests.unit.test_document_distillation_ir_service \
  backend.tests.unit.test_document_parse_orchestrator_service \
  backend.tests.unit.test_document_source_retrieval_service \
  backend.tests.unit.test_kb_index_reliability \
  backend.tests.unit.test_kb_citation_audit -v

cd frontend && npm run build
```

再根据受影响 import/调用图补充定向回归，不能把上述清单误称为全量测试。

---

## 10. 可观测性与审计

不引入新监控基础设施，复用结构化日志、数据库状态和现有 trace。

每个 ingest job 至少记录：

- `job_id`
- `request_id / operation_kind / lease_owner_token / lease_epoch / lease_expires_at`
- `source_document_id`
- `source_file_id/file_sha256`
- `parse_run_id`
- `previous_active_parse_run_id`
- stage 与 duration
- last completed stage 与 receipt hash
- parser backend/strategy/policy hash
- IR block/table/row/cell/coverage count
- local/PG/Qdrant count/hash
- activation outcome
- error stage/code

新增只读一致性检查脚本：

```text
scripts/document_ir_index_consistency.py
```

模式：

- 单 doc
- allowlist
- 全量只读摘要

exit semantics：

- `0`：全部通过
- `1`：发现一致性失败
- `2`：依赖不可用，结果 inconclusive

不得把依赖不可用当成功。

---

## 11. 安全、权限和医疗证据约束

- canonical document 继承 `files` 的 owner、visibility、folder 与 KB tier。
- 文档预览、chunk preview、下载和 retrieval 必须继续执行现有 ACL。
- personal 文档不能因索引收敛进入 system/department scope。
- case/sandbox 病历文档不能进入知识库。
- source file hash、parse run、chunk ID 和 evidence 绑定必须写入审计。
- 语义检索分数不能单独证明证据支持；既有 evidence audit/guardrail 保持。
- 非 `insufficient_info` finding 无可靠 evidence 仍必须 blocked。
- 表格 `placeholder/needs_human_review/parse_failed` 不得被标成“结构完整”；Skill 若依赖结构化表格，应 fail closed 或显示证据不足。

---

## 12. 主要风险与对策

| 风险 | 影响 | 当前对策 |
|---|---|---|
| 把所有现有 KB 数据误当测试数据删除 | 破坏 Skill 与审计 | Phase 0 精确 cohort + allowlist；禁止 broad delete |
| parse run 继续依附 distilled document | 双路径无法真正退出 | D2 schema ownership 先改 |
| 新旧 chunk 混合召回 | 错误证据与版本漂移 | active parse hard filter |
| staging rows/points 在 pointer 切换前可见 | 未完成版本污染回答 | PG staged false + canonical active-run filter + legacy null-run filter |
| 旧 worker lease 过期后继续写 | 同 request 被并发污染并错误激活 | owner token + epoch + TTL + stage/activation fencing |
| Qdrant 写失败后旧数据已删 | 文档不可检索 | versioned write + pointer switch |
| Qdrant 无 run 级 filter/delete/count | 无法隔离或回收版本 | Phase 3 明确补齐 KB run 原语 |
| chunk ID 在三处被不同逻辑重写 | 证据预览失败 | 单一 builder；三方集合 gate |
| 表格与正文页内顺序仍是假排序 | 内容看似丢失 | IR v2 page_order_index |
| 自动 OCR 绕过授权 | 数据外发风险 | policy snapshot + fail closed |
| migration 默认 disabled 导致 OCR 能力静默下降 | chat/library 表格退化 | configured gate + admin 明确选择 + Gate D 真实表格 |
| reparse 失败清空旧 active | 已有 Skill 突然失去依据 | latest/active 分离 |
| 旧 evidence 只存 chunk_id | 历史版本歧义 | source_parse_run_id |
| targeted derivation 继续读 run-dir 私有 IR | 第二事实源复活 | repository loader |
| 排除 chat ingest 后丢失 chat parsed text | chat 上传功能退化 | chat 走 canonical ingest；不自动绑定、默认语料排除、显式引用保留 |
| 把 Default Agent denylist 当成医疗 Skill 边界 | 误放入 Skill 或破坏显式引用 | Skill binding / default scope / explicit context 三路分离 |
| request ID 只存在于 ARQ job | 重放生成重复版本 | request table + durable lease/receipt |
| 分批检索各自从 rank 0 合并 | 医疗证据排序漂移 | 全局 raw-score 排序后只做一次 hybrid/RRF merge |
| graph 构建失败阻断原本文档 | 可用 KB 被可选图能力拖死 | ready_with_warnings + 同 active run 普通检索 fallback |
| 把展示 warning 写进 `index_status` | 现有 success 判据把可用文档排除 | success 保持；availability/warning 独立字段 |
| paused deferred 被 startup repair 当 orphan/stale | 回滚闸门失效并绕过 request 合同 | 三类 repair 显式排除，resume repair 唯一恢复入口 |

---

## 13. 交付拆分与评审门

### Gate A — Schema/contract READY

- D1-D15 无未决身份/版本/失败语义
- 实际数据库中的唯一索引、旧约束和历史重复已取证；migration SQL 可回滚
- local/PG/Qdrant/Tri-Graph 全量消费者和 `evidence_links` / `qc_evidence` 全量读写者静态清单无遗漏
- knowledge-document 判据、OCR 授权真源和默认 fail-closed 行为已冻结
- request table、lease、stage receipts、terminal retry 与 projection repair 合同已冻结
- lease owner/epoch fencing 已覆盖 artifact、三类 projection、graph、receipt 与 activation

### Gate B — IR/projection READY

- IR v2 顺序、表格、chunk ID 单测通过
- shadow local/PG/Qdrant 三方一致性通过
- LinearRAG 同版本 graph 成功路径与 `graph_failed → ready_with_warnings + same-run base fallback` 都通过
- empty projection 与 OCR degradation receipt 回归通过
- same-score/same-updated-at、候选数超过 limit 的单查询/分批全局排名回归通过

### Gate C — Consumer cutover READY

- 文档问答与至少一个 Skill 使用 canonical active projection
- legacy null-run 与 canonical active-run 混合召回回归通过
- 新旧 evidence 都能按各自版本预览；缺失版本 fail closed
- OCR policy 已由管理员显式保存、`configured=true`；若仍是 migration default，禁止切 active
- chat 不自动创建 Skill binding、Default Agent 默认排除、显式引用保留三条回归通过
- 旧 document source 不再是活动依赖

### Gate D — Data rebuild READY

- allowlist 明确
- 备份/回滚指针明确
- OCR mode 为 `local_trusted|external_authorized` 且审计可查
- 真实文件验收通过

### Gate E — Cleanup READY

- 无活动 `document_source` reader/writer
- 无未迁移 evidence 引用
- 对所有 canonical source 文档，无 doc-only local/PG/Qdrant/Tri-Graph 普通读取
- 无 source file 的 seed/derived KB 仅允许具名 `run_id IS NULL` 兼容分支，不作为 cleanup 阻断
- 用户另行授权执行 destructive cleanup

---

## 14. 计划本身的验收

Claude 严格评审必须按以下结论收口：

- `READY`：无 P0/P1；所有实现阻断决策均已冻结；P2 只允许非阻断优化。
- `NOT READY / CHANGES REQUIRED`：继续修改本文件并复审。

本文件 `READY` 只代表可以进入开发，不代表授权开发、提交、推送、合并、删除数据或重启服务。

### Claude 评审记录

- Round 1：`CHANGES REQUIRED`，发现 3 个 P0、5 个 P1；核心为 parse version/idempotency 混用、多版本 `kb_chunks` 消费者未封闭、OCR 无授权真源，以及 legacy schema/evidence/structure artifact/入口边界缺口。
- Round 2：`CHANGES REQUIRED`，发现 5 个 P0、7 个 P1；确认 OCR 授权与 evidence 写侧闭合，但指出 staging 可见性、Qdrant run 原语、chat 解析归属、request/receipt 落点，以及 PG/Qdrant/Tri-Graph/读侧消费者仍未封闭。
- Round 3：`CHANGES REQUIRED`，发现 2 个 P0、7 个 P1；确认 Round 2 的 5 个 P0 主体闭合，但指出 lease 缺 fencing，以及把 Default Agent denylist 错当医疗 Skill/显式引用边界；同时要求冻结 graph 降级、全文 hash、paused、全局 rank、OCR cutover 与未知 channel。
- Round 4：`CHANGES REQUIRED`，0 个 P0、3 个 P1；确认 lease/chat 等 Round 3 主体闭合，剩余为 persisted channel 表漏现有值、展示状态与 `index_status='success'` 冲突、D15 tie-break 与 PG `updated_at` 不一致。
- Round 5：`CHANGES REQUIRED`，0 个 P0、2 个 P1；确认 channel 主体、success/warning 映射与四个 P2 修复成立，剩余为 deferred 会被 legacy startup repair 重新入队，以及 SQL LIMIT 前尚未加入 `chunk_id ASC`。
- Round 6：`READY`，0 个 P0、0 个 P1、4 个非阻断 P2；确认 deferred repair 与 SQL 第三键关闭，P2 仅为 UI/API/入口枚举完整性。
- Revision 6：吸收 Round 6 的 P2：补 existing-doc reparse/skill asset request 入口、availability/warning API 外露、deferred 计数/按钮/徽章语义和 repair 正向统计断言。
- Round 7：最终微型 closure `READY`，0 个 P0、0 个 P1；确认 Revision 6 的 P2 增补与既有 READY 技术合同及当前代码无直接矛盾。
