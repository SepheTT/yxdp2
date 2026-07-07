# Knowledge Asset v3a-1b1 Writing Plan

Date: 2026-07-07

## 0. Goal

v3a-1b1 的目标不是“导入 497 全集”，而是把 v3a-1b0 已确认的结构化来源
`ppi_table_batch_v1/source/clinical_dictionaries/*.json` 里证据完整的 canonical records
安全落到知识资产 staging DB。

本轮交付一个最小、可回滚、不可 runtime 消费的 DB staging 层：

- 导入结构化字典来源的证据完整记录。
- 缺证据记录只进入 `unimportable_records` / `source_ref_failures` 报告，不写 DB。
- 所有导入 item 均为 `review_status='pending'` + `max_execution_class='support_only'`。
- 0 个 executable，0 个 rule_assets，0 个 rule_collections 发布资产。
- 只做 staging import + 报告 + 回归测试，不做 UI、审核台、投影发布、PPI skill 接线。

## 1. Current Facts To Preserve

这些事实来自 v3a-1b0 产物和活代码，v3a-1b1 开发前必须重新跑脚本确认，不能硬编码：

- v3a-1b0 adapter 当前读出 `186` 条 canonical records。
- 其中 `95` 条 records 有 source_refs，`91` 条 records 无 source_refs。
- 当前 source_refs 总数为 `269`。
- 已有 source_refs 全部具备 `doc_id/doc_title/source_chunk_id/quote_text/quote_hash/owner_type/owner_id/paragraph_id/source_type`。
- `retrieval_score` 大量为空，必须作为 nullable provenance 字段处理。
- `knowledge_items` 现有 schema 没有 `source_authority/source_manifest_id/source_record_id/stable_item_key/identity_quality`。
- `evidence_capsules` 现有 schema 没有 `owner_type/owner_id/paragraph_id/source_type/retrieval_score`。
- 现有 `validate_knowledge_item_row` 是应用层 fail-closed 门，不是 DB CHECK；bulk importer 必须显式复用或等价执行。
- 现有 `source_ref_complete` 要求 `doc_id/source_chunk_id/quote_text/quote_hash`，本轮不能降低这个门。

## 2. Non-Goals

- 不导入 `491/497` 文本全集。
- 不把 SQLite 派生表当权威源。
- 不写 `rule_assets` / `rule_asset_sources` / `rule_collections` 运行资产。
- 不发布到 PPI skill，不改 `asset_loader`，不改 deterministic engine。
- 不新增 ICD/LOINC/病历事实抽取。
- 不做前端 UI。
- 不做人工审核工作流，只保留 pending staging 与报告。

## 3. Decisions

### D1. Authority Source

本轮唯一允许写 DB 的来源是：

`backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries/*.json`

其 `source_authority` 固定为：

`ppi_table_batch_v1_clinical_dictionaries`

任何 491/497 文本全集、SQLite 派生表、Markdown 讨论稿只能进入审计/对照报告，不能进入 DB import。

### D2. Manifest Gate

导入前必须重新计算并验证：

- `source_authority`
- `source_sha256`
- `schema_fingerprint`
- `normalization_map_sha256`
- `stable_identity_scheme_version`
- `source_manifest_id`

`source_manifest_id` 的目录 hash 与 canonical JSON 规则沿用 v3a-1b0，但 v3a-1b1
明确把 `stable_identity_scheme_version` 纳入 manifest 输入。这是有意的公式升级，用来避免身份
算法变化后 manifest 不变；不要把它描述成与 v3a-1b0 产物里的旧 4 字段 manifest id 完全相同。

```text
sha256(canonical_json({
  source_authority,
  source_sha256,
  schema_fingerprint,
  normalization_map_sha256,
  stable_identity_scheme_version
}))
```

`stable_identity_scheme_version` 本轮固定为：

```text
stable_item_key_v1_source_authority_record_type_nfkc
```

其中 `canonical_json` 必须是：

```python
json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
```

manifest gate 的基准是“本次从源文件现场重算出的 manifest 与 importer/report 内部使用的 manifest
完全一致”，不是拿 v3a-1b0 probe JSON 里旧公式算出的 historical manifest id 做相等比对。

manifest mismatch 必须 fail before write。

### D3. Pending Staging Only

导入记录必须满足：

- `knowledge_item_collections.status in ('draft', 'in_review')`，建议本轮用 `in_review`。
- `knowledge_items.review_status='pending'`。
- `knowledge_items.max_execution_class='support_only'`。
- `evidence_capsules.review_status='pending'`。
- `knowledge_items.quality_flags_json` 对 DDI/dose/admin/policy 记录可标 `candidate_executable_pending_review`。
- 不允许出现任何 `max_execution_class='executable'`。

### D4. Evidence Gate

只有 source_ref 完整且 quote_hash 真值匹配的 records 才能入库。

完整 source_ref 最小字段：

- `doc_id`
- `doc_title`
- `source_chunk_id`
- `quote_text`
- `quote_hash`
- `owner_type`
- `owner_id`
- `paragraph_id`
- `source_type`

`retrieval_score` 可空。

多 source_ref record 必须所有 refs 都完整才可导入；任一 ref 不完整时，该 record 整条跳过并写入报告。
不能写入 `knowledge_items` 后再靠 runtime 降级。

### D5. Identity

DB 必须存储版本无关身份与版本相关身份：

- `source_authority`
- `source_manifest_id`
- `source_record_id`
- `stable_item_key`
- `identity_quality`

`knowledge_items.item_id` 使用 v3a-1b0 的 `versioned_item_id_candidate`。

`stable_item_key` 必须与 normalization map 和 manifest version 无关：

```text
sha256(source_authority + source_record_id + item_type_hint)
```

`source_manifest_id` 改变时，`item_id` 可以改变；`stable_item_key` 不应改变。

### D6. Re-Import

同一 manifest 重复导入必须幂等。

如果已有 row 被人工改过 `review_status`，re-import 不得覆盖人工状态。建议规则：

- raw 内容、source_ref、quote_hash 未变：保留人工 `review_status`，更新非人工派生字段。
- quote_hash 或行为字段变化：标记 `stale=true`，保留旧人工状态，并在 report 中列为 `needs_re_review`。
- 跨 manifest 版本：默认只生成 carryover candidates 报告；只有稳定身份相同且 source_refs 真值完全相同，才可自动继承状态。

### D7. Content Hash

本轮不得让 hash 漏掉会影响审计或行为的输入。

需要新增 v3a-1b1 专用 collection hash，或以向后兼容方式扩展现有函数，使其至少覆盖：

- source manifest summary：`source_authority/source_manifest_id/source_sha256/schema_fingerprint/normalization_map_sha256/stable_identity_scheme_version`
- item identity：`item_id/source_authority/source_manifest_id/source_record_id/stable_item_key/identity_quality`
- item behavior/evidence：沿用现有 `item_hash` 行为字段与 source_refs snapshot。
- capsule evidence/provenance：`source_doc_id/source_title/source_chunk_id/page_no/section/quote_hash/review_status/owner_type/owner_id/paragraph_id/source_type/retrieval_score`

不能把 runtime routing 输出算进 `item_hash`。

优先新增 `compute_knowledge_staging_collection_hash_v3a1b1` 之类的专用函数，避免改变 v3a-1/v3a-1b0
fixture collection 的既有 hash 语义。若选择扩展共享 `compute_collection_content_hash`，必须证明旧路径
在新 nullable 字段为空时 hash 不漂移，或显式更新相应测试与说明。

### D8. Transaction

每次 import 必须单事务：

- manifest gate 失败：0 写入。
- 任一 insert/update 失败：rollback，0 partial rows。
- 报告要记录 `writes_db=true/false`、`committed=true/false`、`rolled_back=true/false`。

## 4. Schema Changes

只允许 expand-only DDL。

### knowledge_items

新增 nullable columns：

- `source_authority TEXT`
- `source_manifest_id TEXT`
- `source_record_id TEXT`
- `stable_item_key TEXT`
- `identity_quality TEXT`

新增 nullable CHECK：

- `identity_quality IS NULL OR identity_quality IN ('source_record_id','degraded_identity')`

新增 indexes：

- `idx_knowledge_items_stable_identity(collection_id, stable_item_key)`
- `idx_knowledge_items_source_record(source_authority, source_record_id)`
- `idx_knowledge_items_source_manifest(source_manifest_id)`

### evidence_capsules

新增 nullable columns：

- `owner_type TEXT`
- `owner_id TEXT`
- `paragraph_id TEXT`
- `source_type TEXT`
- `retrieval_score DOUBLE PRECISION`

新增 indexes：

- `idx_evidence_capsules_owner(owner_type, owner_id)`
- `idx_evidence_capsules_source_type(source_type)`

### knowledge_item_collections

不新增列。`source_summary_json` 必须写入完整 manifest 与 import 统计：

- `source_authority`
- `source_manifest_id`
- `source_sha256`
- `schema_fingerprint`
- `normalization_map_sha256`
- `stable_identity_scheme_version`
- `canonical_record_count`
- `imported_item_count`
- `skipped_unimportable_count`
- `source_ref_coverage`
- `per_file_source_ref_coverage`

## 5. Import Mapping

### Collection

创建或复用一个 deterministic staging collection：

- `domain='pharmacy'`
- `knowledge_scope='ppi_medication_review'`
- `source_batch_id=source_manifest_id`
- `status='in_review'`
- `version=source_manifest_id[:12]` 或等价可读版本号
- `source_summary_json` 写完整 manifest + stats

### Evidence Capsules

每个完整 source_ref 生成一个 capsule。

字段映射：

- `source_doc_id <- ref.doc_id`
- `source_doc_type <- record.source_doc_type`
- `source_title <- ref.doc_title`
- `page_no <- ref.page_no`
- `section <- ref.section`
- `source_chunk_id <- ref.source_chunk_id`
- `quote_text <- ref.quote_text`
- `quote_hash <- ref.quote_hash`
- `owner_type <- ref.owner_type`
- `owner_id <- ref.owner_id`
- `paragraph_id <- ref.paragraph_id`
- `source_type <- ref.source_type`
- `retrieval_score <- ref.retrieval_score`
- `review_status='pending'`
- `extraction_status='ok'`

`quote_hash` 必须由 adapter 或 importer 重新计算验证，不信任源文件。

### Knowledge Items

每个 importable canonical record 生成一个 item。

字段映射：

- `item_id <- record.versioned_item_id_candidate`
- `source_authority <- record.source_authority`
- `source_manifest_id <- manifest.source_manifest_id`
- `source_record_id <- record.source_record_id`
- `stable_item_key <- record.stable_item_key`
- `identity_quality <- record.identity_quality`
- `item_type <- record.item_type_hint`
- `claim_text <- record.claim_text`
- `normalized_payload_json <- record.raw_payload.payload` 的保真快照
- `subject_json <- record.normalization.subject` 或 minimal subject placeholder
- `source_refs_json <- 完整 source_refs snapshot`
- `evidence_capsule_ids_json <- 本 item 对应 capsule_ids`
- `max_execution_class='support_only'`
- `review_status='pending'`
- `normalization_status <- record.normalization.normalization_status`
- `quality_flags_json` 标出 `candidate_executable_pending_review` / `unresolved_terms` 等

`usage_tags_json` 建议：

- definition 类：`["definition"]`
- 其他 pending candidate 默认 `[]`；只有明确要作为来源检索素材的 item 才标 `["source_rag"]`。

不要用 `structured_rag` 标签副作用来触发证据门。D4 的 9 字段 source_ref 门必须由 importer 主动执行；
`validate_knowledge_item_row` 只是 4 字段 quote_hash backstop，不等价于本轮完整 provenance gate。

## 6. Implementation Tasks

### T0. Baseline and Preflight

Commands:

```bash
git status --short --branch
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_asset_ddl \
  backend.tests.unit.test_knowledge_item_ddl \
  backend.tests.unit.test_knowledge_item_source_adapters \
  backend.tests.unit.test_knowledge_item_import_service \
  -v
```

Hard stop if current baseline is red, except for explicitly documented pre-existing unrelated failures.

### T1. DDL Expand

Modify `backend/app/core/database_pg.py`:

- Add columns to SQLAlchemy table definitions.
- Add `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` migrations in `init_pg_tables()`.
- Add indexes with `CREATE INDEX IF NOT EXISTS`.

Update `backend/tests/unit/test_knowledge_item_ddl.py` to assert new columns and indexes.

Also keep `backend/tests/unit/test_knowledge_asset_ddl.py` green to avoid v1a DDL regression.

### T2. Importer Service

Add a new importer function, preferably in `backend/app/services/knowledge_item_service.py` or a small adjacent module:

```python
import_clinical_dictionary_source_to_knowledge_staging(conn, source_dir, normalization_map_path, *, dry_run=False) -> dict
```

Required behavior:

- Calls v3a-1b0 adapter, does not reimplement source parsing.
- Recomputes v3a-1b1 manifest with the 5-field formula above and gates mismatch before opening write transaction.
- Computes importable vs unimportable records from actual source_ref completeness, not hardcoded `95/91`.
- Implements D4's 9-field all-refs-complete gate itself; do not rely on `usage_tags_json` or `validate_knowledge_item_row`
  to enforce provenance completeness.
- Revalidates quote_hash.
- Builds capsules and items.
- Calls `validate_knowledge_item_row` as a backstop before insert/update, but treats it as weaker than the D4 provenance gate.
- Writes all rows in one transaction.
- Does not write `rule_assets` or `rule_collections`.
- Emits machine-readable import report.

### T3. Source Ref / Capsule Helpers

Extend `source_ref_from_capsule` or add a v3a-1b1-specific helper so source_ref snapshots can preserve:

- `owner_type`
- `owner_id`
- `doc_title`
- `paragraph_id`
- `source_type`
- `retrieval_score`

Do not regress existing consumers that only expect the smaller source_ref shape.

### T4. Re-Import and Stale Logic

Implement deterministic upsert:

- Same `item_id`: update generated fields but do not overwrite manual `review_status`.
- Same `stable_item_key` but different `item_id`: report carryover candidate.
- quote_hash changed: mark stale / needs re-review, do not silently approve.

Add report sections:

- `inserted_items`
- `updated_items`
- `preserved_review_status`
- `carryover_candidates`
- `stale_due_to_quote_change`
- `skipped_unimportable`

### T5. Import CLI

Add a script:

`scripts/knowledge_asset_v3a1b1_import_staging.py`

Required options:

- `--source-dir`
- `--normalization-map`
- `--out-json`
- `--out-md`
- `--unimportable-out`
- `--source-ref-failures-out`
- `--dry-run`

Default run should write only to a temporary or explicit DB selected by the caller; tests should use a temporary PG schema.

### T6. Reports

Expected artifacts:

- `tasks/knowledge-asset-v3a1b1-import-report-2026-07-07.json`
- `tasks/knowledge-asset-v3a1b1-import-report-2026-07-07.md`
- `tasks/knowledge-asset-v3a1b1-unimportable-records-2026-07-07.json`
- `tasks/knowledge-asset-v3a1b1-source-ref-failures-2026-07-07.json`

Report must state clearly:

- This is structured dictionary staging, not 497 全集。
- Imported item count.
- Skipped count and reasons.
- 0 executable.
- 0 rule_assets/rule_collections.
- Source manifest id.
- Whether DB write committed.

### T7. Tests

Add/extend tests:

- DDL columns and indexes exist.
- `identity_quality` CHECK accepts only `source_record_id/degraded_identity` or NULL.
- Manifest mismatch fails before write.
- `source_manifest_id` uses the v3a-1b1 5-field formula with fixed `stable_identity_scheme_version`; tests must not compare against v3a-1b0's old 4-field historical id.
- Bad quote_hash fails before write or skips the record according to the importer mode, with no partial rows.
- Records without source_refs are skipped and reported, not inserted.
- Records where any source_ref lacks one of D4's 9 required fields are skipped and reported, not inserted.
- Imported items are all `pending/support_only`.
- Imported capsules are all `pending`.
- Imported capsules have `extraction_status='ok'`.
- No `rule_assets` / `rule_collections` rows are created.
- Provenance fields round-trip in `evidence_capsules`.
- `source_refs_json` preserves full provenance snapshot.
- Reimport preserves manual `review_status`.
- Same source + same manifest import is idempotent.
- Transaction rollback leaves 0 partial rows.
- If using a dedicated v3a-1b1 collection hash, it changes when manifest/provenance changes; if extending the shared hash function, old nullable-empty fixture paths do not drift.
- Existing v1a/v3a tests remain green.

Suggested command:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_asset_ddl \
  backend.tests.unit.test_knowledge_item_ddl \
  backend.tests.unit.test_knowledge_item_source_adapters \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_knowledge_item_routing_service \
  backend.tests.unit.test_knowledge_item_ddi_projection_from_db \
  backend.tests.unit.test_knowledge_item_stale_propagation \
  -v
```

### T8. Final Diff Audit

Before commit:

```bash
git status --short
git diff --check
rg "rule_assets|rule_collections|published|executable" backend/app/services backend/tests scripts tasks/knowledge-asset-v3a1b1* -n
```

The grep is not a failure by itself; it is a review pass to ensure these words appear only in gates, assertions, or explicit non-goals.

## 7. Red Lines

Stop and report instead of continuing if any of these occur:

- Source manifest cannot be recomputed exactly.
- Importer needs to write records without complete source_refs.
- Importer needs to create executable items.
- Importer needs to write rule_assets/rule_collections.
- DB schema requires destructive migration.
- Reimport would overwrite manual review_status.
- Current source count materially diverges from v3a-1b0 and the reason is unknown.
- Any test requires weakening `asset_loader`, `validate_knowledge_item_row`, or quote_hash validation.

## 8. Exit Criteria

v3a-1b1 is complete only when:

- Expand-only DDL is in place and idempotent.
- Structured dictionary source imports into knowledge staging DB.
- Import report shows evidence-complete records inserted and missing-evidence records skipped.
- All inserted records are pending/support_only.
- No rule_assets/rule_collections are written.
- Provenance fields round-trip from canonical source_ref to DB and report.
- Manifest mismatch and quote_hash mismatch are fail-closed.
- Reimport is idempotent and does not overwrite manual review_status.
- Full targeted test command is green.
