# Document Distillation v3b-1d Operator Workbench Entry Plan

- Date: 2026-07-09
- Status: draft for review
- Baseline: `main` at `c95218f3 feat: add reviewed source grounding gate`
- Scope: turn the proven build-phase distillation scripts into one repeatable operator entry with explicit status, next-action guidance, safe defaults, and redacted reports

## 0. Mainline Guard

This phase stays on the generic document-distillation mainline:

```text
clean source packet
  -> build-phase strong-model distillation capture
  -> anti-fake-green validation
  -> optional DB staging
  -> optional DB review
  -> optional reviewed source-grounding query
```

v3b-1a proved a manual-capture Workbench can validate real raw outputs. v3b-1b proved go-qualified Workbench runs can enter DB staging. v3b-1c proved reviewed `support_only` DB items can be safely consumed for source grounding.

v3b-1d does not add a new clinical capability. It removes operator ambiguity by making the existing path one coherent development-time workflow.

This is not:

- a PPI repair round
- a bulk document ingestion round
- a PDF/OCR/table extraction round
- a frontend UI round
- a hospital-runtime feature
- a skill runtime wiring round
- a deterministic rule / `rule_assets` publication round
- an API-provider automation round for calling external LLMs
- a clinical sign-off workflow

PPI may remain a smoke sample. The primary validation must include the non-PPI anti-seizure ADR Workbench run.

## 1. Why This Is The Next Step

The shortest path is not "more documents" yet. The current path works, but only if the operator remembers several separate entrypoints:

- `scripts/document_distillation_workbench.py`
- `scripts/import_workbench_run_to_knowledge_staging.py`
- `export_knowledge_item_reviewer_pack(...)`
- `apply_knowledge_item_review_decisions(...)`
- `scripts/query_approved_knowledge_source_grounding.py`

That is fragile for a build-phase tool. The next step should make the existing proven flow repeatable without changing its safety properties.

The product value of v3b-1d is:

> An operator can inspect a Workbench run, see the next required action, execute the safe next step, and produce redacted evidence reports without remembering the internal script chain.

## 2. Current Code Facts To Preserve

Existing relevant code:

- `backend/app/services/document_distillation_workbench.py`
  - `prepare_run(...)`
  - `seal_raw_receipt(...)`
  - `parse_raw(...)`
  - `ensure_parsed_artifacts(...)`
  - `validate_pack(...)`
  - `write_redacted_summary(...)`
- `scripts/document_distillation_workbench.py`
  - modes: `prepare`, `seal`, `parse`, `review-pack`, `validate`, `summary`, `run`
  - `run` performs `prepare -> seal -> ensure parsed -> validate -> optional summary`
- `scripts/import_workbench_run_to_knowledge_staging.py`
  - imports go-qualified runs into `knowledge_item_*` staging
  - default is dry-run/rollback unless `--apply`
- `backend/app/services/knowledge_item_service.py`
  - `import_workbench_run_to_knowledge_staging(...)`
  - `export_knowledge_item_reviewer_pack(...)`
  - `apply_knowledge_item_review_decisions(...)`
  - `build_approved_source_grounding_candidates(...)`
- `scripts/query_approved_knowledge_source_grounding.py`
  - read-only reviewed source-grounding query
  - committed report keeps `quote_hash` and source locator metadata, not source excerpts

v3b-1d must reuse these functions. It must not duplicate parsing, validation, staging import, review apply, or source-grounding logic.

After v3b-1d, `scripts/document_distillation_operator.py` should be the recommended build-phase operator entry. The older scripts remain supported building blocks and test fixtures, but routine operator instructions should point to the operator entry first.

## 3. Product Boundary

The user-facing concept is:

> Development-time document distillation workbench entry.

It is allowed to:

- create or inspect a local Workbench run directory
- tell the operator what step is missing
- generate prompts and receipt templates
- seal raw model output after manual capture
- parse and validate raw output
- write redacted summaries
- dry-run or apply DB staging with explicit flags
- export a redacted DB reviewer pack
- apply an explicit DB review decision pack with drift guards
- query approved source-grounding candidates read-only

It must not:

- call a model provider automatically
- infer clinical approval
- publish runtime rules
- bind a skill
- index RAG/retrieval chunks
- accept raw PDFs as proof of ingestion quality
- commit source packet text, raw model output, verbatim quotes, or reviewer notes

## 4. Operator State Model

Add a derived status model. Do not create a DB table for this phase.

Suggested status fields:

```json
{
  "run_dir": "...",
  "source_id": "...",
  "source_doc_type": "...",
  "source_manifest_exists": true,
  "source_packet_exists": true,
  "prompt_exists": true,
  "raw_output_exists": true,
  "receipt_exists": true,
  "receipt_valid": true,
  "parsed_artifacts_exist": true,
  "reviewer_decisions_exist": true,
  "go_qualified": true,
  "collection_id": "...",
  "collection_exists": true,
  "collection_status": "in_review",
  "items_by_review_status": {"pending": 5, "approved": 5},
  "source_grounding_ready": true,
  "next_action": "query_source_grounding",
  "blocking_reasons": []
}
```

`next_action` must be deterministic and conservative. Example ordering:

1. `create_source_manifest`
2. `prepare_prompt`
3. `capture_raw_output`
4. `seal_raw_output`
5. `parse_raw_output`
6. `create_reviewer_decisions`
7. `validate_pack`
8. `import_staging`
9. `export_db_reviewer_pack`
10. `apply_db_review_decisions`
11. `query_source_grounding`
12. `done`

If licensing/PHI or local-only safety is unclear, `next_action` must be `blocked`.

If `validate_pack(...)` can run but returns `go_qualified=false`, `next_action` must also be `blocked` or `remediate_validation`. It must not fall through to `import_staging`. The status payload must surface the failed hard/soft gates in `blocking_reasons` so the operator knows whether to fix source refs, reviewer decisions, support-only leakage, representativeness, or other quality gates.

## 5. New Service Contract

Add a small orchestration layer, for example:

```python
# backend/app/services/document_distillation_operator.py

inspect_distillation_run(
    run_dir: str | Path,
    *,
    collection_id: str | None = None,
    include_db: bool = True,
) -> dict

run_operator_step(
    step: str,
    run_dir: str | Path,
    *,
    source_manifest: str | Path | None = None,
    model_profile: str | Path | None = None,
    model_or_agent: str | None = None,
    distiller_session_id: str | None = None,
    capture_method: str | None = None,
    post_edited: bool | None = None,
    collection_id: str | None = None,
    decision_pack: dict | None = None,
    query: str | None = None,
    apply: bool = False,
) -> dict
```

This service should be mostly a coordinator. It should call existing Workbench and knowledge-item services instead of reimplementing them.

Rules:

- `inspect_distillation_run` is read-only.
- steps that write files must write only under the specified `run_dir` or explicit `out_json` path.
- DB writes require explicit `apply=True`.
- review apply requires an explicit decision pack; no auto-approval in v3b-1d.
- source-grounding query is read-only.
- all committed reports must be redacted and quote-hash-only.

## 6. CLI Contract

Add one operator entrypoint:

```text
scripts/document_distillation_operator.py
```

Suggested modes:

```bash
PYTHONPATH=backend python3 scripts/document_distillation_operator.py status \
  --run-dir tasks/document-distillation-distillation0-anti-seizure-adr-real-run-local-only \
  --collection-id knowledge-v3b1b-5bdfa630e493af77feb685c9 \
  --out-json tasks/document-distillation-v3b1d-status-2026-07-09.json

PYTHONPATH=backend python3 scripts/document_distillation_operator.py prepare \
  --run-dir <run_dir> \
  --source-manifest <source_manifest.json> \
  --model-profile tasks/document-distillation-workbench-model-profile-example.json

PYTHONPATH=backend python3 scripts/document_distillation_operator.py seal \
  --run-dir <run_dir> \
  --model-or-agent <build_phase_model_or_agent> \
  --distiller-session-id <independent_session_id> \
  --capture-method manual_capture

PYTHONPATH=backend python3 scripts/document_distillation_operator.py validate \
  --run-dir <run_dir> \
  --out-json <redacted_quality_report.json>

PYTHONPATH=backend python3 scripts/document_distillation_operator.py import-staging \
  --run-dir <run_dir> \
  --out-json <redacted_import_report.json>

PYTHONPATH=backend python3 scripts/document_distillation_operator.py import-staging \
  --run-dir <run_dir> \
  --apply \
  --out-json <redacted_import_apply_report.json>

PYTHONPATH=backend python3 scripts/document_distillation_operator.py apply-review \
  --run-dir <run_dir> \
  --collection-id <collection_id> \
  --decision-pack <review_decision_pack.json> \
  --out-json <redacted_review_apply_dry_run_report.json>

PYTHONPATH=backend python3 scripts/document_distillation_operator.py apply-review \
  --run-dir <run_dir> \
  --collection-id <collection_id> \
  --decision-pack <review_decision_pack.json> \
  --apply \
  --out-json <redacted_review_apply_report.json>

PYTHONPATH=backend python3 scripts/document_distillation_operator.py query-source-grounding \
  --collection-id <collection_id> \
  --query "monitoring pregnancy" \
  --out-json <redacted_source_grounding_report.json>
```

Default behavior:

- `import-staging` is dry-run unless `--apply`
- `apply-review` is dry-run unless `--apply`
- `status`, `validate`, `review-pack`, `query-source-grounding`, and `summary` are read-only
- reports are redacted by default

## 7. Why No Frontend UI In v3b-1d

A frontend page would be premature because the operator boundary is still file-based and local-only:

- source packet text and raw model output may be copyright-sensitive
- model capture is still manual, not provider API-backed
- review independence is operator-attested, not cryptographically proven
- PDF/OCR ingestion quality is explicitly not proven

The right next abstraction is a service + CLI contract that a UI can call later. That is enough to eliminate the current manual script chain without creating a misleading product surface.

## 8. Tasks

### T0. Baseline

Verify:

- branch is based on current `main`
- worktree is clean except v3b-1d changes
- local-only Workbench dirs are not git-tracked
- v3b-1c collection still exists if used for smoke:
  - `knowledge-v3b1b-5bdfa630e493af77feb685c9`
- `rule_assets` and `rule_collections` starting counts are recorded

Output:

```text
tasks/document-distillation-v3b1d-baseline-2026-07-09.json
```

### T1. Implement Run Inspection

Implement `inspect_distillation_run(...)`.

Acceptance:

- works when only manifest/source packet exists
- works when raw output is missing
- works when receipt is stale or invalid
- works when parsed artifacts exist
- works when reviewer decisions exist
- calls `validate_pack(...)` only when enough files exist
- reports `next_action=blocked` or `next_action=remediate_validation` when `validate_pack(...)` returns `go_qualified=false`
- never points a non-go-qualified run to `import_staging`
- includes the failed quality gates in `blocking_reasons`
- optionally checks DB collection status if `collection_id` is provided
- never writes files or DB rows
- never includes source packet text, raw output, quote text, claim text, or reviewer note text in committed output

### T2. Implement Operator CLI

Implement `scripts/document_distillation_operator.py`.

Acceptance:

- supports `status`, `prepare`, `seal`, `parse`, `review-pack`, `validate`, `summary`, `import-staging`, `export-db-review-pack`, `apply-review`, `query-source-grounding`
- delegates to existing services
- default DB-affecting modes are dry-run
- requires `--apply` for DB writes
- report output is redacted by default
- returns non-zero on missing prerequisites

### T3. Redacted Reports

Generate committed reports for the non-PPI anti-seizure run:

```text
tasks/document-distillation-v3b1d-status-2026-07-09.json
tasks/document-distillation-v3b1d-import-dry-run-2026-07-09.json
tasks/document-distillation-v3b1d-source-grounding-query-2026-07-09.json
tasks/document-distillation-v3b1d-closeout-2026-07-09.md
```

Do not commit source packet text, raw output, verbatim quotes, claim text, or reviewer notes.

### T4. Tests

Add tests covering:

- parameterized status cases show the correct `next_action` for at least:
  - missing raw output
  - missing receipt
  - stale receipt
  - missing reviewer decisions
  - `validate_pack(...)` returns `go_qualified=false`
  - valid but not imported
  - imported but still pending-only
  - reviewed and source-grounding-ready
- status on a valid Workbench run reports `go_qualified=true`
- status on a non-go-qualified Workbench run reports blocked/remediation action and never reports `import_staging`
- stale receipt blocks validation
- `status` is read-only
- `import-staging` dry-run writes no DB rows
- `import-staging --apply` is only tested in a temp schema
- `apply-review` dry-run writes no DB rows
- `query-source-grounding` returns only approved support-only items
- reports do not contain source packet text, raw output, quote text, claim text, reviewer notes, `quote_excerpt`, or `claim_excerpt`
- PPI and non-PPI runs both work through the same operator CLI with no PPI-specific branch

Adjacent regression:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_document_distillation_workbench \
  backend.tests.unit.test_workbench_knowledge_staging_import \
  backend.tests.unit.test_approved_source_grounding \
  -v
```

## 9. Red Lines

Stop if any of these happen:

- operator CLI invents raw model output or reviewer decisions
- operator CLI calls an LLM provider
- operator CLI accepts raw PDFs as proof of ingestion quality
- committed reports contain source packet text, raw output, verbatim quotes, claim text, reviewer notes, `quote_excerpt`, or `claim_excerpt`
- DB writes happen without `--apply`
- `rule_assets` or `rule_collections` rows are inserted/updated
- skill binding is created
- retrieval index is updated
- runtime skill/chat path is changed
- PPI becomes the primary validation path
- frontend UI work starts in this phase

## 10. Exit Criteria

v3b-1d is complete when:

- one operator CLI can inspect and run the build-phase distillation workflow steps
- the CLI can dry-run or apply DB staging with explicit flags
- the CLI can export DB reviewer packs and apply explicit decision packs
- the CLI can run reviewed source-grounding queries
- status reports tell the operator the next action
- all reports are redacted and committed
- tests prove read-only defaults and no source-text leakage
- no runtime/rule/skill/index side effects occur

## 11. What This Proves

It proves:

- the document-distillation flow is repeatable by an operator
- the system can guide the operator through missing steps instead of relying on tribal script knowledge
- the proven v3b-1a/b/c mechanics can be used as one build-phase workflow

It does not prove:

- raw PDF ingestion quality
- bulk throughput
- provider API model invocation
- clinical correctness
- hard-rule publishing
- runtime skill integration

## 12. Next Options After v3b-1d

Choose only one next axis:

1. **v3b-1e minimal admin UI/API**
   - turn the operator CLI/service into an internal admin page or backend API
   - still no runtime skill impact

2. **distillation-broader-run**
   - run the workbench on 2-3 additional non-PPI documents
   - measure repeated distillation quality

3. **ingestion-0**
   - test raw PDF/table extraction quality separately

4. **v3b-2 runtime support-only consumption**
   - allow chat/skill surfaces to consume approved source-grounding candidates
   - no hard findings
