# Knowledge Asset Layer v3a-1b1 Execution Spec

## 0. Decision

v3a-1b0 found one authoritative structured source:

- `source_authority`: `ppi_table_batch_v1_clinical_dictionaries`
- source path: `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries`
- target kind: `structured_dictionary`
- T0 raw record count: `186`
- T1 canonical record count: `186`
- source-ref/quote coverage: `0.5108`
- skipped/unimportable records: `91` with `missing_source_refs`
- stable item key collisions: `0`
- degraded identity count: `0`

v3a-1b1 must import only this structured dictionary source into pending staging.

It must not claim to import the 491/497 consensus text-record全集. In this worktree, the discussion markdown and `scratchpad/distilled_491_dump.txt` are missing, and the SQLite file is a derived reference with 449 raw rows, not the source-of-truth 497全集.

## 1. Scope

### In Scope

- Expand-only DB changes needed to preserve stable identity and provenance.
- Import `clinical_dictionaries/*.json` canonical records into `knowledge_item_collections`, `knowledge_items`, and `evidence_capsules`.
- Default all imported records to pending staging.
- Preserve full source manifest and normalization-map fingerprints.
- Generate import report and unimportable-record report.

### Out of Scope

- Importing 491/497 text-record全集.
- Writing `rule_assets` or `rule_collections`.
- Publishing executable assets.
- UI/workbench.
- New ICD/LOINC/general normalization service.

## 2. Required DB Mapping

### 2.1 knowledge_items expand-only fields

Add nullable columns:

```text
source_authority TEXT
source_manifest_id TEXT
source_record_id TEXT
stable_item_key TEXT
identity_quality TEXT
```

Recommended indexes:

```text
idx_knowledge_items_stable_identity(collection_id, stable_item_key)
idx_knowledge_items_source_record(source_authority, source_record_id)
```

`item_id` remains versioned. `stable_item_key` is the cross-version review carryover key.

### 2.2 evidence_capsules expand-only fields

Add nullable columns:

```text
owner_type TEXT
owner_id TEXT
paragraph_id TEXT
source_type TEXT
retrieval_score DOUBLE PRECISION
```

Mapping:

- `doc_title` -> existing `evidence_capsules.source_title`
- `owner_type` -> new `owner_type`
- `owner_id` -> new `owner_id`
- `paragraph_id` -> new `paragraph_id`
- `source_type` -> new `source_type`
- `retrieval_score` -> new `retrieval_score`

Do not bury these fields only in `raw_payload` or unrelated JSON columns; reviewer packs and future stale checks must be able to query them directly.

### 2.3 collection source_summary_json

`knowledge_item_collections.source_summary_json` must include:

```json
{
  "source_authority": "...",
  "source_manifest_id": "...",
  "source_sha256": "...",
  "schema_fingerprint": "...",
  "normalization_map_sha256": "...",
  "stable_identity_scheme_version": "stable_item_key_v1_source_authority_record_type_nfkc",
  "raw_record_count": 186,
  "canonical_record_count": 186,
  "source_ref_coverage": 0.5108,
  "quote_text_coverage": 0.5108,
  "unimportable_count": 91
}
```

## 3. Import Contract

### 3.1 Manifest Gate

Importer must require a source manifest and fail before writing if:

- `source_authority` is missing or not `ppi_table_batch_v1_clinical_dictionaries`.
- actual directory `source_sha256` does not match manifest `source_sha256`.
- actual `schema_fingerprint` does not match manifest `schema_fingerprint`.
- `source_manifest_id` does not equal `sha256(canonical_json({source_authority, source_sha256, schema_fingerprint, normalization_map_sha256, stable_identity_scheme_version}))`.

`canonical_json` must use:

```python
json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
```

### 3.2 Pending Staging

For every imported item:

- `knowledge_items.review_status = 'pending'`
- `knowledge_items.max_execution_class = 'support_only'`
- `knowledge_items.quality_flags_json` includes `candidate_executable_pending_review` for DDI/dose/admin records.
- `evidence_capsules.review_status = 'pending'`
- `knowledge_item_collections.status = 'draft'` or `in_review`

v3a-1b1 must produce `0` executable items. Promotion to executable requires a later review/signing step.

### 3.3 Evidence Gate

Records with no complete source ref must not be inserted into `knowledge_items` or `evidence_capsules`.

They must be written to:

```text
tasks/knowledge-asset-v3a1b1-unimportable-records-2026-07-07.json
tasks/knowledge-asset-v3a1b1-source-ref-failures-2026-07-07.json
```

Complete source ref requires:

- non-empty `quote_text`
- adapter-computed `quote_hash == quote_hash(quote_text)`
- non-empty `doc_title`
- non-empty `source_chunk_id`

### 3.4 Validation Gate

Before insert, importer must build the DB row shape and run `validate_knowledge_item_row` or an equivalent fail-closed validator.

Validation must reject:

- fake normalized IDs marked complete
- executable item with pending/rejected/needs_revision capsule
- item with incomplete source refs
- DDI engine projection missing required fields if later promoted executable

### 3.5 Re-import / Review Carryover

Re-import lookup order:

1. `source_authority + source_record_id`
2. `stable_item_key`
3. no match -> new item

Rules:

- Do not overwrite manual `review_status`, reviewer notes, or signed decisions.
- New versioned `item_id` may be created when `source_manifest_id` changes.
- Carry over review state only through `stable_item_key` after showing diff in report.
- If source ref quote hash changes, mark old item/capsule stale and require re-review.

### 3.6 Transactionality

The importer must run in a single transaction per collection import.

Any failure after the first insert must rollback the whole import:

- no partial `knowledge_items`
- no partial `evidence_capsules`
- no partial collection row

## 4. Expected v3a-1b1 Outputs

```text
tasks/knowledge-asset-v3a1b1-import-report-2026-07-07.json
tasks/knowledge-asset-v3a1b1-import-report-2026-07-07.md
tasks/knowledge-asset-v3a1b1-unimportable-records-2026-07-07.json
tasks/knowledge-asset-v3a1b1-source-ref-failures-2026-07-07.json
```

The report must state clearly:

- imported item count
- imported capsule count
- skipped/unimportable count
- `0` executable items
- `0` `rule_assets` rows inserted
- `source_manifest_id`
- `stable_identity_scheme_version`
- stable identity collision count
- review carryover count

## 5. Hard Tests

v3a-1b1 must add tests for:

- source manifest checksum mismatch -> no DB writes
- schema fingerprint mismatch -> no DB writes
- source_manifest_id mismatch -> no DB writes
- import inserts only records with complete source refs
- imported records default to pending and support_only
- importer inserts zero rule assets
- re-import does not overwrite manual review_status
- partial failure rollback leaves no collection/item/capsule rows
- fake normalized IDs cannot be marked complete
- stable_item_key remains stable when normalization_map_sha256 changes
- versioned item id changes when source_manifest_id changes
- owner_type/owner_id/paragraph_id/source_type/retrieval_score survive DB round trip

## 6. No-Go Conditions

- Any code path imports the missing 491/497 text-record全集 without a confirmed source schema.
- Any imported item is executable by default.
- Any imported record loses source quote/provenance fields.
- Any importer writes `rule_assets`.
- Any manifest/hash mismatch can still write rows.
