# 知识资产层 v3a-1b0 writing-plan：权威源审计 + Adapter Dry-run（零 DB 写）

- 日期：2026-07-07
- 状态：draft for review
- 基线提交：`77462e49 feat: add knowledge asset v3a1 db staging`
- 前置产物：
  - `tasks/knowledge-asset-layer-v3a1-writing-plan-2026-07-07.md`
  - `tasks/knowledge-asset-v3a1-import-report-2026-07-07.{json,md}`
  - `backend/app/services/knowledge_item_service.py`

## 1. 目标

v3a-1b0 只解决“PPI 蒸馏素材全集到底是什么、能不能被稳定转换成 canonical source records”这个问题。

```text
candidate sources
  -> source audit
  -> authoritative-source decision
  -> adapter dry-run
  -> canonical record schema
  -> normalization map draft
  -> v3a-1b1 execution spec
```

本轮 **零 DB 写**。不导入 `knowledge_items`，不生成 `evidence_capsules`，不写 `rule_assets`。

## 2. 非目标

v3a-1b0 不做：

- 不写任何 PostgreSQL 表。
- 不做 staging importer。
- 不做 pilot/full import。
- 不新增 UI。
- 不新增 runtime consumer。
- 不写 `rule_assets / rule_collections`。
- 不发布 DDI/dose/admin executable asset。
- 不新增 `knowledge_projections`、检索索引或 skill binding。
- 不建设通用 ICD-10/LOINC 词典。
- 不把“497”当作已证实事实；T0 raw count 与 T1 canonical count 都必须来自实际读取/adapter 输出。

如果执行中需要写 DB，说明已经越过 v3a-1b0 边界，必须停下改 plan。

## 3. 当前事实

### 3.1 v3a-1 已证明

- 3 表已落库：`knowledge_item_collections / evidence_capsules / knowledge_items`。
- `source_refs_json` 可由 capsule 派生，`quote_hash` 可复验。
- DB item 可路由并可从 approved executable DDI item 投影到 v1a asset，穿过 `asset_loader -> engine`。
- `item_hash` 不包含 routing/capability 输出，reroute 不导致 hash churn。
- `pending/rejected/needs_revision` capsule 不能支撑 approved/executable item。

### 3.2 v3a-1 未证明

v3a-1 report 明确显示：

```text
dry_run_497.status = source_schema_not_confirmed
```

也就是说，权威 497 数据源尚未确认，schema 尚未探测，不能开始真导入。

### 3.3 当前可见候选源

必须逐一审计以下候选，不能只看讨论稿或派生 SQLite。

#### Candidate A：讨论稿

```text
tasks/distilled-content-usage-and-issues-2026-07-06.md
```

性质：讨论/分析文档，不是结构化全集，不可作为导入源。

#### Candidate B：派生 SQLite

```text
storage/skill-templates/ppi-single-agentic/references/ppi_distilled_kb.sqlite
```

快速计数：

```text
conditional_indications: 1
negative_boundaries: 2
dose_regimens: 25
ddi_interactions: 36
administration_constraints: 6
evidence_refs: 241
```

性质：agentic skill 的只读派生 KB。它可用于 adapter 形状参考，但不能直接证明“497 项全集”。

#### Candidate C：legacy method-package structured JSON（首要候选）

`build_ppi_distilled_kb.py` 明确写了 SQLite 的 source of truth：

```text
backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries/*.json
```

当前目录可见：

```text
administration_constraints.json
conditional_indications.json
ddi_catalog.json
dose_regimens.json
dose_table.json
drug_classes.json
drug_master.json
gastroprotection_risk_model.json
hp_eradication_regimens.json
indication_concepts.json
negative_boundaries.json
special_population_flags.json
special_population_guidance.json
sup_risk_factors.json
```

这批 JSON 是 in-repo、结构化、带 source_refs 的最强候选。但它的粒度是“结构化字典项”，未必等于“Claude 497/491 文本记录全集”。

#### Candidate D：外部/本地 DB collection

review 中提到过 DB collection `39b67e70-...` / `scratchpad/distilled_491_dump.txt`。当前 worktree 未发现 `scratchpad/distilled_491_dump.txt`。v3a-1b0 必须查本地 DB 和本机路径，确认是否存在。

### 3.4 两个目标不能混为一谈

v3a-1b0 必须回答：

```text
A. consensus/text record全集：可能是 491/497 条文本蒸馏记录
B. structured dictionary资产：method-package JSON / SQLite 中的 dose/ddi/admin/condition 条目
```

两者的 record id、证据、粒度、item_type、幂等策略不同。不能把 B 的 70-ish 结构化条目说成 497，也不能把 A 的文本记录直接当 engine-ready 字典项。

## 4. 核心决策

### D1. Source audit 是硬门

v3a-1b0 完成前，不允许写 importer。

必须输出：

- 每个候选源的路径、存在性、checksum。
- T0 原始记录数 `raw_record_count`；T1 adapter 后的 canonical 记录数另算。
- schema fingerprint。
- 是否有稳定 record id。
- source_ref/quote_text 覆盖率。
- 是否是源头还是派生产物。
- 是否对应目标 A、目标 B，或二者都不是。

### D2. Canonical source record 必须保真 provenance

真实 evidence schema 里存在的字段不能静默丢进 `raw_payload` 后无人消费。v3a-1b0 的 canonical record 要把 provenance 做成一等字段。

### D3. stable_item_key 与 versioned item_id 分离

跨源版本追踪不能依赖 `item_id`。`item_id` 可以随 collection/version 变化，但必须有版本无关的 `stable_item_key` 支持 diff 和 review 状态延续。

### D4. v3a-1b1 真导入默认 pending staging

这是下一轮执行约束，本轮只写规格。真实全集不是 trusted fixture。未来真导入默认：

```text
evidence_capsules.review_status = pending
knowledge_items.review_status = pending
knowledge_item_collections.status = draft 或 in_review
```

v3a-1b1 产出默认应为 **0 个 executable**。看起来可执行的记录只能以 `candidate_executable_pending_review` 标记，并存为 `support_only` 或 `conflict_pending`，直到审核/机器门禁升级。

### D5. 缺 quote/source_ref 不写 knowledge_items

v3a-1 的 `evidence_capsules.quote_text` 是 NOT NULL。无 quote/source_ref 的记录不能伪装入库。

v3a-1b0 要把这类记录作为一等治理产物输出到：

```text
unimportable_records.json
source_ref_failures.json
```

这意味着 DB staging 不会覆盖“所有原始记录”，而是只覆盖证据完整的记录；缺证据项由 report/reviewer pack 继续治理。

### D6. normalization map 是版本输入

归一映射会影响 `normalization_status`、`max_execution_class` 和 routing/gap 统计。mapping fingerprint 必须进入 source manifest / future collection source_summary_json。映射变化必须导致新 version/import run。

## 5. v3a-1b0 数据契约

### 5.1 Source Manifest

```json
{
  "source_id": "ppi_distilled_source_candidate",
  "source_authority": "version-independent logical source id assigned by T0",
  "source_manifest_id": "sha256:...",
  "source_kind": "json_dir|json|jsonl|sqlite|db_export|markdown",
  "source_path": "...",
  "source_sha256": "sha256:...",
  "raw_record_count": 0,
  "raw_record_count_unit": "json_top_level_entry|sqlite_table_row|markdown_detected_record|db_collection_row|unknown",
  "raw_per_file_counts": {},
  "schema_fingerprint": "sha256:...",
  "normalization_map_sha256": "sha256:...|null",
  "stable_identity_scheme_version": "stable_item_key_v1_source_authority_record_type_nfkc",
  "target_kind": "text_record全集|structured_dictionary|derived_reference|not_authoritative",
  "is_authoritative": false,
  "created_at": "...",
  "notes": []
}
```

`raw_record_count` 必须来自 T0 实际读取，不能写死 497。T0 不产出 canonical source record，因此不得把它的计数称为 `canonical_record_count`。

T0 raw count 的单位必须按源类型显式写入：

- `json_dir`：`raw_record_count` = 所有纳入审计 JSON 文件的顶层候选 entry 数；`raw_per_file_counts` 列每个相对路径的顶层候选 entry 数。
- `sqlite`：`raw_record_count` = 相关候选表 row count 之和，并在 notes 或明细中列 per-table row count。
- `markdown`：若能稳定识别记录边界，记录检测到的 section/record 数；否则 `raw_record_count_unit="unknown"`。
- `db_collection`：`raw_record_count` = 只读 `SELECT` 读到的 collection row count。

`json_dir` 的目录身份定义必须固定：

- `source_sha256` = canonical directory hash：对目录内纳入审计的文件逐个按原始 bytes 计算 `file_sha256`，生成按 `relative_path` 排序的 `[{relative_path, file_sha256, size_bytes}]`。
- 上述列表必须用 `json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")` 序列化后再计算 sha256。文件增删、改名、内容变化都必须改变目录 hash。

`schema_fingerprint` 必须和内容 hash 分工清楚：

- `source_sha256` 反映文件内容变化。
- `schema_fingerprint` 反映结构变化，不把业务内容值纳入 hash。
- `json/json_dir` 的 schema fingerprint 至少包含 record path、字段路径、字段类型集合；`sqlite` 至少包含 table/column/type/primary key；`markdown/db_collection` 若无法稳定推断 schema，必须写明 `schema_fingerprint="unknown"` 或阻塞原因。
- schema 结构集合也必须用同一 `canonical_json` 规则序列化后 hash，不能让不同实现自由拼字符串。

`source_authority` 与 `source_manifest_id` 的定义：

- `source_authority` 由 T0 为每个逻辑源分配并写入 manifest，例如 `ppi_table_batch_v1_clinical_dictionaries`、`ppi_consensus_text_distillation`。它是版本无关命名空间，后续 re-audit 必须复用，不得逐次手填新值，也不得包含 source sha、timestamp、version 或本机路径 hash。
- `normalization_map_sha256` 在 T0 可为 `null`；T2 产出 mapping 后必须更新 manifest/probe report。
- `stable_identity_scheme_version` 是 stable key 计算方案版本；方案变化必须进入 manifest，避免 review carryover 静默失配。
- `source_manifest_id = sha256(canonical_json({source_authority, source_sha256, schema_fingerprint, normalization_map_sha256, stable_identity_scheme_version}))`，其中 `canonical_json` 使用同一个 `json.dumps(..., ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")` 规则。

### 5.2 Canonical Source Record

Adapter dry-run 输出的统一中间结构：

```json
{
  "source_authority": "version-independent logical source id",
  "source_record_id": "stable id from source",
  "stable_item_key": "sha256(source_authority + source_record_id + item_type_hint)",
  "versioned_item_id_candidate": "sha256(source_manifest_id + stable_item_key)",
  "item_type_hint": "ddi|dose|admin|conditional_indication|recommendation|definition|other",
  "claim_text": "...",
  "source_doc_id": "...",
  "source_doc_type": "...",
  "source_title": "...",
  "source_refs": [
    {
      "owner_type": "dose_regimen|ddi_interaction|...",
      "owner_id": "...",
      "doc_id": "...",
      "doc_title": "...",
      "page_no": 1,
      "paragraph_id": "...",
      "section": "...",
      "quote_text": "...",
      "quote_hash": "sha256(adapter-computed-from-quote_text)",
      "source_chunk_id": "...",
      "source_type": "...",
      "retrieval_score": 0.55
    }
  ],
  "normalization": {
    "subject": {},
    "normalization_status": "complete|partial|unresolved",
    "unresolved_terms": []
  },
  "raw_payload": {}
}
```

注意：

- `quote_hash` 由 adapter 对 `quote_text` 计算，不要求源文件自带。
- `owner_type/owner_id` 是 evidence_refs 的分组键，不能丢。
- `doc_title/paragraph_id/source_type/retrieval_score` 是 reviewer pack 与治理判断的一等 provenance 字段。
- v3a-1b0 不决定这些字段最终落 DB column 还是 JSON；但必须输出 `db_mapping_recommendation`，供 v3a-1b1 在写库前决定是否扩 `evidence_capsules`。

### 5.3 Stable Identity

```text
stable_item_key = sha256(source_authority + source_record_id + item_type_hint)
versioned_item_id = sha256(source_manifest_id + stable_item_key)
capsule_key = sha256(stable_item_key + source_ref_index + quote_hash)
```

要求：

- `source_authority` 是 T0 分配并持久化进 manifest 的版本无关逻辑源命名空间，例如 `ppi_table_batch_v1_clinical_dictionaries` 或 `ppi_consensus_text_distillation`；不得包含 source sha、timestamp、version 或本机路径 hash。
- `stable_item_key` 必须源锚定、归一无关；normalization map 变化不得改变它。
- `stable_item_key` 必须包含 `source_authority`，防止 text record 全集与 structured dictionary 等多源并存时发生跨源碰撞。
- 同一逻辑记录跨 source 小修时，`stable_item_key` 尽量稳定。
- 只有 source audit 判定源没有稳定 record id 时，才允许退化为内容派生 key：`sha256(source_authority + item_type_hint + normalized_claim_text + sorted quote_hashes)`。
- `normalized_claim_text` 必须先做 Unicode NFKC、折叠连续空白、strip，再进入 hash。
- 退化公式和 review 状态迁移风险必须写入 probe report。
- `versioned_item_id` 可以随 source manifest 变化。
- v3a-1b1 真导入前必须决定 review 状态如何从 old stable_item_key 迁移到新 versioned item。

## 6. v3a-1b0 实施任务

### T0：source audit（只读）

新增脚本：

```text
scripts/knowledge_asset_v3a1b_source_audit.py
```

审计对象：

- `tasks/distilled-content-usage-and-issues-2026-07-06.md`
- `storage/skill-templates/ppi-single-agentic/references/ppi_distilled_kb.sqlite`
- `storage/skill-templates/ppi-single-agentic/scripts/build_ppi_distilled_kb.py`
- `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries/*.json`
- 本地 DB 中 review 提到的 collection `39b67e70-...`
- 本机 `scratchpad/distilled_491_dump.txt`

T0 允许只读 DB 查询，例如 `SELECT` 检查本地 collection 是否存在；禁止任何 INSERT/UPDATE/DELETE/DDL。

输出：

```text
tasks/knowledge-asset-v3a1b-source-audit-2026-07-07.json
tasks/knowledge-asset-v3a1b-source-audit-2026-07-07.md
```

红灯：

- 没有任何权威候选源。
- source audit 无法区分 text record全集 与 structured dictionary。
- report 写死 497，而不是实际读取 `raw_record_count`。
- T0 把 raw record count 误标为 canonical record count。

### T1：adapter dry-run（零 DB 写）

新增：

```text
backend/app/services/knowledge_item_source_adapters.py
scripts/knowledge_asset_v3a1b_source_probe.py
```

要求：

- 至少支持首要候选 `clinical_dictionaries/*.json` 的 dry-run。
- 如果找到 DB/export 形式的 text record全集，再支持对应 adapter。
- 所有 adapter 都输出 canonical source record。
- 不写 PostgreSQL。

输出：

```text
tasks/knowledge-asset-v3a1b-adapter-probe-2026-07-07.json
tasks/knowledge-asset-v3a1b-adapter-probe-2026-07-07.md
```

统计：

- actual `canonical_record_count`
- `canonical_record_count_unit = canonical_source_record`
- per-file canonical record counts
- schema_fingerprint
- field coverage
- source_ref coverage
- quote_text coverage
- adapter-computed quote_hash coverage
- item_type_hint distribution
- target_kind distribution
- skipped/unimportable reason distribution
- stable_item_key collision count

### T2：normalization map draft（零 DB 写）

新增：

```text
tasks/knowledge-asset-v3a1b-normalization-map-2026-07-07.json
tasks/knowledge-asset-v3a1b-unresolved-terms-2026-07-07.json
tasks/knowledge-asset-v3a1b-source-manifest-with-normalization-2026-07-07.json
```

要求：

- 只覆盖本批实际术语。
- 药品/PPI 优先复用现有 PPI dictionaries。
- 未命中项进入 `unresolved_terms`。
- 任意 fake `*_ids` 不能被判 complete。
- `normalization_map_sha256` 写入 source/probe report，并按 §5.1 规则重算 `source_manifest_id`。

### T3：v3a-1b1 execution spec

不写 importer，只输出下一轮规格：

```text
tasks/knowledge-asset-layer-v3a1b1-execution-spec-2026-07-07.md
```

必须包含：

- 选定权威源。
- canonical record schema。
- DB mapping decision：
  - provenance 字段是否扩 `evidence_capsules`；
  - 如果不扩，具体落哪个 JSON 字段，读取路径是什么。
- `stable_item_key` 与 versioned item 的 review 状态迁移策略。
- importer 必须要求 source_manifest，并校验 source_sha256 与实际文件匹配。
- importer 必须逐条复用 `validate_knowledge_item_row` 或等价校验。
- importer 默认产出 0 executable。
- re-import upsert 不得覆盖人工 `review_status`。
- partial failure 必须 rollback，无残留 capsule/item。
- source manifest / normalization map fingerprint 必须进入 future collection `source_summary_json`。
- `source_manifest_id`、`source_authority`、`source_sha256`、`schema_fingerprint`、`normalization_map_sha256` 的计算和持久化规则。

## 7. 测试门

v3a-1b0 只新增 dry-run 测试：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_item_source_adapters -v
```

测试必须覆盖：

- source manifest checksum 来自实际文件。
- T0 `raw_record_count` 来自读取，不写死 497。
- T1 `canonical_record_count` 来自 adapter 输出，不复用 T0 raw count。
- canonical directory hash 在不同文件遍历顺序下保持一致。
- `schema_fingerprint` 在字段结构变化时变化、仅内容值变化时不变化。
- `source_manifest_id` 对同一 manifest 输入稳定；`source_sha256`、`schema_fingerprint`、`normalization_map_sha256` 或 `stable_identity_scheme_version` 变化时必须变化。
- adapter 对 quote_text 计算 quote_hash。
- canonical source record 保留 owner_type/owner_id/doc_title/paragraph_id/source_type/retrieval_score。
- stable_item_key 跨 source_manifest 变化保持稳定。
- `source_manifest_id` 变化时 `versioned_item_id_candidate` 变化，但 `stable_item_key` 不变。
- normalization map 变化不改变 stable_item_key。
- 不同 source_authority 下相同 source_record_id/item_type_hint 不得产生相同 stable_item_key。
- 无稳定 source_record_id 的内容派生 stable key 必须在 report 中标记为 degraded_identity。
- fake `*_ids` 不会被 normalization map 判 complete。
- adapter/probe 不写 PostgreSQL。

保留 v3a-1 回归：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_item_ddl \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_knowledge_item_routing_service \
  backend.tests.unit.test_knowledge_item_ddi_projection_from_db \
  backend.tests.unit.test_knowledge_item_stale_propagation -v
```

## 8. v3a-1b1 必须继承的红灯

这些不在 v3a-1b0 实现，但必须写入 v3a-1b1 execution spec：

- 找不到权威源：不写 DB。
- source_sha256 与 manifest 不匹配：拒绝导入。
- pending capsule 仍可产生 executable item：拒绝导入。
- importer 写入 `rule_assets`：失败。
- 同一 source 重跑产生重复 item/capsule：失败。
- schema/mapping 变化但未新建 version/import run：失败。
- manifest checksum 变化没有触发新 version 行为：失败。
- import 部分失败后留下 partial rows：失败。
- `stable_item_key` 跨 re-import 不稳定：失败。
- `normalization_map_sha256` 未进入 future collection source summary：失败。

## 9. Exit Criteria

v3a-1b0 完成只意味着：

- 权威源候选已审计。
- “text record全集”与“structured dictionary资产”已区分。
- 至少一个候选源已完成 adapter dry-run。
- canonical source record schema 已定稿或列出阻塞项。
- normalization map draft 和 unresolved report 已生成。
- v3a-1b1 真导入规格已写出。

它不意味着：

- 497/491 已导入 DB。
- staging collection 已创建。
- 任何 item 已可执行。
- PPI skill 已能消费这些素材。

一句话判断：v3a-1b0 的目标不是“导入更多东西”，而是把后续导入建立在权威源、稳定身份、完整 provenance 和可验证归一之上。这里慢半步，后面少返工。
