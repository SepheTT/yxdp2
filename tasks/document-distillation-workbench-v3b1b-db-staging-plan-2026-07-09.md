# Document Distillation Workbench v3b-1b DB Staging Plan

- Date: 2026-07-09
- Status: draft for review
- Baseline: `main` at `56b25a85 test: harden distillation workbench validation`
- Scope: import go-qualified Workbench outputs into knowledge-item DB staging

## 0. Mainline Guard

This phase moves one step forward on the generic document-distillation mainline:

```text
Workbench local-only real run
  -> verified draft items / evidence capsules
  -> DB staging collection
  -> later review / RAG / skill / validator projection
```

This is not:

- PPI source repair
- bulk document ingestion
- PDF/OCR/table extraction
- frontend UI
- runtime skill consumption
- structured RAG projection
- deterministic rule publication

PPI may remain one smoke sample, but v3b-1b must import at least one non-PPI Workbench run.

## 1. Why This Is The Next Step

v3b-1a made build-phase distillation repeatable and auditable, but the output still lives in local artifact files.

The product path needs reviewed knowledge assets. Therefore the next shortest reusable step is:

```text
take go-qualified Workbench output and stage it in existing knowledge-item tables
```

Do not build UI or runtime consumption until we can prove the storage boundary is safe.

## 2. Current Code Facts To Preserve

The existing DB layer already has staging tables:

- `knowledge_item_collections`
- `knowledge_items`
- `evidence_capsules`

The existing import service already has useful patterns:

- `import_clinical_dictionary_source_to_knowledge_staging(...)` in `backend/app/services/knowledge_item_service.py`
- `compute_knowledge_staging_collection_hash_v3a1b1(...)`
- `validate_knowledge_item_row(...)`
- `_insert_knowledge_capsule(...)`
- `_insert_knowledge_item(...)`

The existing Workbench module produces:

- `knowledge_item_drafts.json`
- `evidence_capsule_drafts.json`
- `usage_routing_report.json`
- `reports/distillation_quality_report.json`
- redacted summary with `provenance_attestation`

v3b-1b should reuse these patterns. It should not create a parallel staging schema unless a real blocker appears.

Important active-DDL constraint:

- `knowledge_items.item_type` is constrained to the current DB vocabulary.
- `knowledge_items.source_doc_type` and `evidence_capsules.source_doc_type` are also constrained.
- Workbench output currently has a broader vocabulary than the DB.

Therefore v3b-1b must perform an explicit Workbench-to-DB vocabulary reconciliation before insert. It must not silently copy Workbench values into CHECK-constrained columns.

## 3. Input Contract

Input is a Workbench run directory:

```text
tasks/document-distillation-distillation0-real-run-local-only/
tasks/document-distillation-distillation0-anti-seizure-adr-real-run-local-only/
```

or any future directory with the same Workbench output contract.

Required files:

```text
source_manifest.json
parsed_outputs/<source_id>.parsed.json
knowledge_item_drafts.json
evidence_capsule_drafts.json
usage_routing_report.json
reviewer_pack.json
reports/distillation_quality_report.json
raw_model_outputs/<source_id>.receipt.json
reviewer_decisions/<source_id>.reviewer_decisions.json
```

Required quality gate:

```json
{
  "go_qualified": true,
  "single_document_real_run": true,
  "cross_document_generality": false,
  "raw_pdf_ingestion_proven": false,
  "limits": {
    "db_writes": false,
    "rule_assets_written": 0,
    "source_json_modified": false,
    "clinical_signoff": false
  }
}
```

The importer must call the Workbench validator before any DB write. Do not trust committed redacted summaries as the source of truth.

The importer must also verify that the local-only run directory is not tracked by Git before writing reports intended for commit. If the source license is unclear, committed reports must only contain counts, IDs, hashes, and status fields.

## 3.5 Workbench-To-DB Vocabulary Reconciliation

v3b-1b will not add DDL or expand CHECK constraints. It maps Workbench vocabulary into the existing DB vocabulary and stores the original Workbench value in JSON fields for lossless audit.

Required `source_doc_type` mapping:

| Workbench | DB |
|---|---|
| `expert_consensus` | `review_consensus` |
| `review_consensus` | `review_consensus` |
| `drug_label` | `drug_label` |
| `guideline` | `guideline` |
| `local_policy` | `local_policy` |
| `insurance_policy` | `local_policy` |
| `study` | `study` |
| anything else | `other` |

Required `item_type` mapping:

| Workbench | DB |
|---|---|
| `dose` | `dose` |
| `ddi` | `ddi` only when the Workbench payload already contains engine-ready `engine_projection`; otherwise `recommendation` |
| `administration` | `admin` |
| `admin` | `admin` |
| `contraindication` | `conditional_indication` |
| `conditional_indication` | `conditional_indication` |
| `monitoring_recommendation` | `recommendation` |
| `risk_factor` | `other` |
| `policy_constraint` | `policy_constraint` |
| `evidence_summary` | `evidence_summary` |
| `definition` | `definition` |
| anything else | `other` |

Preservation requirement:

- store `workbench_source_doc_type` in `source_summary_json`, `quality_flags_json`, or `raw_payload_json`
- store `workbench_item_type` in `knowledge_items.quality_flags_json` or `raw_payload_json`
- store the mapped DB value in the constrained DB column

Execution-class requirement:

- after mapping, recompute or cap `max_execution_class` against the DB item type
- if a Workbench executable type maps to a non-validator DB item type, downgrade to `support_only` unless a later explicit validator projection supports it
- v3b-1b must not create hard validators or runtime projections
- current Workbench DDI narrative items are support material unless they already satisfy the existing `item_type='ddi'` engine-projection validator; original `workbench_item_type='ddi'` must still be preserved in JSON

## 4. Output Contract

The importer creates one `knowledge_item_collections` row and corresponding `knowledge_items` / `evidence_capsules`.

Collection:

```json
{
  "status": "in_review",
  "domain": "clinical",
  "knowledge_scope": "document_distillation",
  "source_batch_id": "<workbench run id or source_id>",
  "source_summary_json": {
    "source_id": "...",
    "source_doc_type": "...",
    "source_title": "...",
    "source_packet_hash": "sha256:...",
    "prompt_hash": "sha256:...",
    "raw_output_hash": "sha256:...",
    "distiller_session_id": "...",
    "reviewer_session_id": "...",
    "go_qualified": true,
    "workbench_run_dir": "...",
    "single_document_real_run": true,
    "cross_document_generality": false,
    "raw_pdf_ingestion_proven": false
  }
}
```

Items:

- `review_status='pending'`
- DB `item_type` is the mapped DB vocabulary value from Section 3.5
- original Workbench `item_type` is preserved in JSON
- `max_execution_class` copied from Workbench output only after Section 3.5 execution-class capping
- `usage_tags_json` copied from Workbench output
- `runtime_projection_json` and `capability_match_json` should remain empty/null
- `stale=false`
- `normalization_status` preserved from draft if present, otherwise `unresolved`
- `source_manifest_id` is:

```text
sha256(canonical_json({
  "source_authority": source_id,
  "source_packet_hash": source_packet_hash,
  "prompt_hash": prompt_hash,
  "raw_output_hash": raw_output_hash,
  "source_doc_type_db": mapped_source_doc_type
}))
```

- `source_refs_hash` and `item_hash` must be computed by service code, not trusted from artifacts
- `workbench_review_decision_json` must be preserved in `quality_flags_json` or `review_decision_json` without changing DB `review_status`

Capsules:

- `review_status='pending'`
- `extraction_status='ok'`
- DB `source_doc_type` is the mapped DB vocabulary value from Section 3.5
- original Workbench `source_doc_type` is preserved in JSON
- source quote/provenance copied from Workbench output
- quote hash recomputed and must match

No `rule_assets`, `rule_collections`, skill bindings, retrieval index rows, or runtime projections are written.

## 5. Import Semantics

### 5.1 Go-Qualified Only

If Workbench validation returns `go_qualified=false`, the importer fails before writing anything.

### 5.2 Pending Staging Only

Even if Workbench review accepted an item, DB staging starts at:

```text
review_status='pending'
```

Reason: Workbench review is build-phase content/evidence review, not the platform knowledge-governance decision.

Workbench review decisions are still important audit signals. v3b-1b must preserve the per-item Workbench review decision in JSON, including:

- action: `accept | revise | reject | merge`
- evidence support
- review note
- reviewer identity/session metadata

Import policy:

- `accept` and `revise` items may be imported as DB `pending`
- `reject` items must not be imported as ordinary pending items unless explicitly marked `workbench_rejected=true` and excluded from reviewer-ready queues
- preferred v3b-1b behavior: skip `reject` items and report `skipped_workbench_rejected_count`
- `merge` items are not applied in v3b-1b; treat them as skipped or pending with a preserved decision note, but do not merge/delete records

### 5.3 Content Hash

Use a dedicated content hash for Workbench staging collections, or extend the existing `compute_knowledge_staging_collection_hash_v3a1b1(...)` only if old v3a/v3a-1b paths are proven not to drift.

Hash inputs should include:

- collection source summary
- capsule IDs, quote hashes, review statuses
- item IDs, source refs hashes, item hashes, review statuses
- Workbench provenance hashes

Do not include runtime routing outputs that may vary by consumer.

### 5.4 Idempotency

v3b-1b must choose one explicit policy:

Preferred initial policy:

```text
same workbench source_id + source_packet_hash + raw_output_hash + prompt_hash -> same collection_id, upsert rows
```

If a different `raw_output_hash` or `prompt_hash` appears, create a new collection version rather than overwriting the old collection.

Re-importing the exact same run must not duplicate rows.

### 5.5 Review Status Preservation

If re-importing the exact same collection after manual DB review changes, preserve existing `review_status` for the same `item_id` / `capsule_id`.

Within the same collection identity, `source_refs_hash` should not change. If it changes, the importer must fail closed rather than overwrite reviewed rows.

If `source_packet_hash`, `raw_output_hash`, or `prompt_hash` changes, create a new collection. Do not overwrite reviewed rows in the old collection.

Do not implement cross-collection carryover in v3b-1b.

## 6. Implementation Tasks

### T0 Baseline Audit

Before coding, verify:

- current Workbench validator still passes both smoke runs
- local-only run directories are untracked
- existing knowledge-item DDL tests pass
- no existing importer already supports Workbench run dirs

### T1 Service Function

Add a service function, likely in `backend/app/services/knowledge_item_service.py`:

```python
def import_workbench_run_to_knowledge_staging(
    conn,
    *,
    run_dir: Path,
    owner_user_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    ...
```

Responsibilities:

1. Call `document_distillation_workbench.validate_pack(run_dir)`.
2. Fail before write if not go-qualified.
3. Load draft items/capsules from Workbench artifacts.
4. Apply Section 3.5 vocabulary reconciliation before insert.
5. Recompute quote hashes.
6. Build collection/source summary from quality report and receipt.
7. Preserve per-item Workbench review decisions in JSON.
8. Insert/upsert collection, capsules, and items in one transaction.
9. Return a report with counts and IDs.

Do not commit inside the service. Transaction control belongs to CLI/caller tests.

### T2 CLI

Add:

```text
scripts/import_workbench_run_to_knowledge_staging.py
```

Modes:

```bash
python3 scripts/import_workbench_run_to_knowledge_staging.py \
  --run-dir tasks/document-distillation-distillation0-anti-seizure-adr-real-run-local-only \
  --dry-run

python3 scripts/import_workbench_run_to_knowledge_staging.py \
  --run-dir tasks/document-distillation-distillation0-anti-seizure-adr-real-run-local-only \
  --apply
```

Default should be dry-run.

The CLI must:

- open DB connection
- call the service
- commit only with `--apply`
- rollback on dry-run or exception
- print JSON report

### T3 Tests

Add tests for:

- go-qualified Workbench run imports into temporary PG schema
- non-PPI guideline run imports successfully
- PPI run is not special-cased
- Workbench-only item types map into DB CHECK-compatible values
- Workbench-only source doc types map into DB CHECK-compatible values
- original Workbench item/source types are preserved in JSON
- `max_execution_class` is capped after DB item-type mapping
- `source_manifest_id` follows the declared formula
- Workbench per-item review decisions are preserved in JSON without changing DB review status
- Workbench `reject` items are skipped or explicitly quarantined according to the chosen policy
- all imported items/capsules are `pending`
- no `rule_assets` or `rule_collections` rows are inserted
- manifest/hash mismatch fails before writing
- bad quote hash fails before writing
- `go_qualified=false` fails before writing
- exact re-import is idempotent
- same collection with changed `source_refs_hash` fails closed rather than overwriting reviewed rows
- dry-run rolls back
- service does not commit internally
- redacted reports do not contain source quotes, claim text, raw output, or review notes
- local-only run directories remain untracked by Git
- `source_summary_json` contains Workbench provenance hashes
- imported support-only rows do not get runtime projection or capability match data

Run existing regressions:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_document_distillation_workbench \
  backend.tests.unit.test_document_distillation_distillation0_real_run \
  backend.tests.unit.test_document_distillation_distillation0_artifacts \
  backend.tests.unit.test_document_distillation_v3b0_artifacts \
  backend.tests.unit.test_knowledge_item_ddl \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_knowledge_item_review_service -v
```

### T4 Smoke Reports

Produce committed redacted DB-staging reports:

```text
tasks/document-distillation-workbench-v3b1b-ppi-db-staging-report-2026-07-09.json
tasks/document-distillation-workbench-v3b1b-anti-seizure-db-staging-report-2026-07-09.json
```

Reports must include counts and collection IDs, not source quotes or raw output.

Reports must also include:

- mapped source doc type counts
- mapped item type counts
- skipped Workbench rejected count
- skipped Workbench rejected item IDs
- whether any item was execution-class downgraded by Section 3.5
- rule asset / rule collection inserted counts, both zero

If source licensing is unclear, reports must not include full Workbench review notes. They may include non-sensitive skipped item IDs and coarse skip reasons such as `workbench_rejected`.

### T5 Closeout

Write:

```text
tasks/document-distillation-workbench-v3b1b-closeout-2026-07-09.md
```

Must state:

- imported source types
- item/capsule counts
- all review statuses
- no rule assets/skill bindings/runtime projections
- tests run
- what remains unproven

## 7. Red Lines

Stop and report if:

- importer needs to weaken Workbench validation
- importer needs to trust redacted summary instead of local-only run dir
- Workbench vocabulary cannot be mapped into DB CHECK-compatible values
- quote hash mismatch can be inserted
- imported accepted items become DB `approved`
- Workbench rejected items are silently imported as ordinary pending rows
- same-collection source refs changes overwrite reviewed rows
- any `rule_assets` or `rule_collections` write is needed
- DB staging requires runtime skill changes
- PPI-specific logic is needed for non-PPI guideline import
- source licensing would require committing local-only contents

## 8. Acceptance Criteria

v3b-1b is complete only if:

- at least one non-PPI Workbench run imports into staging
- Workbench vocabulary reconciliation is deterministic and tested
- all imported rows are pending and evidence-bound
- Workbench decisions are preserved without changing DB review status
- Workbench rejected rows are skipped or quarantined, never silently treated as ordinary pending rows
- no runtime/rule/skill side effects occur
- dry-run is default and rollback-proven
- apply path is transactionally safe
- exact re-import is idempotent
- same-collection source refs changes fail closed
- tests include negative cases for hash mismatch and go-qualified=false
- reports are redacted and commit-safe

## 9. What Comes After

If v3b-1b succeeds, the next most valuable choices are:

1. **reviewer UI / minimal review surface** if the bottleneck is approving staged items.
2. **structured knowledge RAG projection** if the bottleneck is letting chat/skills consume support knowledge.
3. **ingestion-0** if the bottleneck is raw PDF/table extraction into source packets.

Do not start bulk processing until v3b-1b and one ingestion-quality spike are both honestly measured.
