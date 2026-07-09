# Document Distillation v3b-1c DB Review And Source-Grounding Consumption Plan

- Date: 2026-07-09
- Status: draft for review
- Baseline: `main` at `e656e885 test: harden workbench staging importer guards`
- Scope: move one go-qualified Workbench DB staging collection from `pending` to reviewed `support_only`, then prove approved items can be safely consumed as evidence-grounded source material

## 0. Mainline Guard

This phase stays on the generic document-distillation mainline:

```text
document
  -> build-phase strong-model distillation
  -> anti-fake-green validation
  -> DB staging
  -> review
  -> safe source-grounding consumption
```

v3b-1b proved the storage boundary. v3b-1c proves the first safe consumption boundary.

This is not:

- a PPI repair round
- a bulk document ingestion round
- a PDF/OCR/table extraction round
- a frontend UI round
- a runtime skill wiring round
- a deterministic rule / `rule_assets` publication round
- a clinical sign-off workflow

PPI may remain a smoke sample only. The primary path must use the non-PPI anti-seizure ADR guideline Workbench run.

## 1. Why This Is The Next Step

Right now the system can create, validate, and stage distilled knowledge items. But staged `pending` rows are not useful yet.

The next shortest useful step is not "more documents" and not "UI". It is:

```text
approved support_only knowledge item
  -> source-grounding candidate
  -> quote-backed answer material
```

This proves that distilled structure can be consumed more safely than generic raw-document RAG, while still avoiding hard findings.

## 2. Current Code Facts To Preserve

Existing relevant code:

- `import_workbench_run_to_knowledge_staging(...)` in `backend/app/services/knowledge_item_service.py`
  - validates Workbench pack before writing
  - imports only `pending + support_only`
  - writes no `rule_assets` or `rule_collections`
- `export_knowledge_item_reviewer_pack(...)`
  - exports reviewable item/capsule/source-ref material
- `apply_knowledge_item_review_decisions(...)`
  - can approve support-only items and approve their pending capsules
  - blocks stale/hash-drifted decisions
  - does not publish runtime rules
- `build_source_rag_candidates(...)`
  - currently builds source candidates from usage tags
  - **important gap:** it does not enforce `review_status='approved'`, capsule approval, stale=false, or source-ref hash integrity as a consumption gate

v3b-1c must not simply expose `build_source_rag_candidates(...)` as-is. That would let `pending` staged knowledge become consumable.

Implementation note:

- Add a docstring/comment to `build_source_rag_candidates(...)` stating it is a pre-review candidate helper, not a reviewed-consumption gate.
- The new reviewed consumption path must live behind `build_approved_source_grounding_candidates(...)`.

## 3. Product Boundary

The user-facing concept this phase validates is:

> A reviewed distilled knowledge item can be used as grounded supporting material for chat/RAG/skill answers.

It does not claim:

- the item is clinically signed off
- the item can emit a hard finding
- the item has been compiled into deterministic validator assets
- the source PDF ingestion path is proven
- this scales to bulk document processing

Terminology:

- **approved support item**: `knowledge_items.review_status='approved'` and `max_execution_class='support_only'`
- **source-grounding candidate**: an approved support item plus verified source refs, safe to pass to a chat/RAG/skill answer composer as supporting evidence
- **hard finding**: explicitly out of scope for this phase

## 4. Input

Primary input:

```text
tasks/document-distillation-distillation0-anti-seizure-adr-real-run-local-only/
```

Optional smoke input:

```text
tasks/document-distillation-distillation0-real-run-local-only/
```

Existing v3b-1b importer command:

```bash
PYTHONPATH=backend python3 scripts/import_workbench_run_to_knowledge_staging.py \
  --run-dir tasks/document-distillation-distillation0-anti-seizure-adr-real-run-local-only \
  --apply \
  --out-json tasks/document-distillation-v3b1c-anti-seizure-import-apply-report-2026-07-09.json
```

The apply report must be redacted: no `quote_text`, no `claim_text`, no raw model output, no reviewer note text.

## 5. Output Contract

v3b-1c should produce:

1. A dev-DB apply report for the non-PPI anti-seizure Workbench run.
2. A DB reviewer pack for the imported collection.
3. A review decision pack approving a small, explicit subset of support-only items.
4. An apply-review report showing those items became `approved` and their capsules became `approved`.
5. A source-grounding query/smoke report showing only approved support items are returned.
6. A redacted closeout.

Committed artifacts must not include long source quotes or source-document excerpts. They may include:

- collection id
- item ids
- source manifest id
- review status counts
- item type counts
- source hash ids
- redacted result metadata
- proof that no `rule_assets` / `rule_collections` changed

## 6. Review Semantics

v3b-1c is allowed to approve support-only items for source-grounding use. That approval means:

```text
source quote supports the distilled claim enough to use it as supporting material
```

It does not mean:

```text
clinically signed off
hard-rule eligible
published validator
runtime finding eligible
```

Review decision rules:

- Only items whose Workbench review action is `accept` should be considered for automatic pilot approval.
- Workbench `revise`, `reject`, and `merge` items must remain unapproved.
- v3b-1c should approve a small subset first, not the whole collection by default.
- Every approval decision must include `expected_item_hash` and `expected_source_refs_hash`.
- If drift/stale/hash mismatch occurs, approval must block.
- Approving an item may approve its pending capsules via existing `apply_knowledge_item_review_decisions(...)`.

Suggested first pilot subset:

- 3-5 anti-seizure ADR guideline items with Workbench action `accept`
- at least two DB mapped item types if available, for example `recommendation` and `policy_constraint`
- no PPI items in the primary approval pilot

## 7. Consumption Contract

Add a minimal source-grounding consumer, preferably a service function first:

```python
build_approved_source_grounding_candidates(
    conn,
    collection_id: str,
    query: str | None = None,
    limit: int = 5,
) -> list[dict]
```

This function is not a full search engine. For v3b-1c it can use simple deterministic matching/scoring over:

- `claim_text`
- `item_type`
- `subject_json`
- source metadata

The important part is the gate, not ranking quality.

Required gates:

- collection exists
- collection `stale=false`
- collection `status` is not `archived`
- item `review_status='approved'`
- item `max_execution_class='support_only'`
- item `stale=false`
- item `source_refs_hash` matches the current `source_refs_json`
- referenced capsules exist
- all referenced capsules have `review_status='approved'`
- each returned `source_ref` is backed by a referenced approved capsule, matched by capsule id or by stable source identity plus quote hash
- all source refs pass quote hash validation
- each referenced capsule also passes `quote_hash == quote_hash(capsule.quote_text)`
- item has no runtime projection that can emit hard finding

Required output shape:

```json
{
  "item_id": "...",
  "collection_id": "...",
  "item_type": "...",
  "claim_text": "...",
  "source_refs": [
    {
      "doc_id": "...",
      "doc_title": "...",
      "page_no": 1,
      "section": "...",
      "source_chunk_id": "...",
      "quote_text": "...",
      "quote_hash": "sha256:..."
    }
  ],
  "can_emit_hard_finding": false,
  "consumer_surface": "source_grounding"
}
```

Committed reports must remove `quote_text` and source-document excerpts entirely. They should keep source locator metadata and `quote_hash` only. Service-level output may include the quote because it is local runtime data.

## 8. CLI / Script Contract

Add a small script:

```text
scripts/query_approved_knowledge_source_grounding.py
```

Modes:

```bash
PYTHONPATH=backend python3 scripts/query_approved_knowledge_source_grounding.py \
  --collection-id <collection_id> \
  --query "皮疹 监测" \
  --limit 5 \
  --out-json tasks/document-distillation-v3b1c-source-grounding-smoke-2026-07-09.json
```

Default behavior:

- read-only
- no DB writes
- no runtime skill invocation
- no LLM call
- no retrieval index update
- redacted report by default

Optional local-only full-output mode can be deferred. Do not commit full long quotes unless licensing is cleared.

## 9. Tasks

### T0. Baseline And Dev DB Readiness

Verify:

- branch is based on `origin/main`
- worktree is clean except this phase
- local dev DB is reachable
- `rule_assets` and `rule_collections` starting counts are recorded
- local-only Workbench directories are not git-tracked
- v3b-1c dev-DB rows are isolated by `knowledge_scope='document_distillation'` and deterministic `knowledge-v3b1b-...` collection ids
- because T1 intentionally writes a durable dev-DB staging collection, record an optional cleanup command in the closeout; do not silently cleanup before tests have consumed the collection

Output:

```text
tasks/document-distillation-v3b1c-baseline-2026-07-09.json
```

### T1. Apply Non-PPI Workbench Run To Dev DB

Run the v3b-1b importer with `--apply` for:

```text
tasks/document-distillation-distillation0-anti-seizure-adr-real-run-local-only/
```

Acceptance:

- DB collection exists
- collection id uses the deterministic `knowledge-v3b1b-...` namespace from v3b-1b
- `domain='clinical'`
- `knowledge_scope='document_distillation'`
- all imported items start `pending + support_only`
- no `rule_assets` / `rule_collections` count changes
- report is redacted

### T2. Export Reviewer Pack

Use existing reviewer-pack export for the new collection.

Acceptance:

- pack contains item ids, claim summaries, source metadata, item/capsule review status, hashes
- pack exposes `item_hash` and `source_refs_hash`, so T3 can build drift-guarded decisions without recomputing hidden state
- pack does not get committed with long source quotes unless redacted
- pack clearly says support-only approval does not publish runtime rules

### T3. Build Review Decision Pack

Create a small pilot decision pack:

- approve 3-5 anti-seizure items whose Workbench action was `accept`
- leave `revise/reject/merge` out of approval
- include drift guards:
  - `expected_item_hash`
  - `expected_source_refs_hash`
  - `collection_id`
  - `source_manifest_id`

Acceptance:

- decision pack is deterministic
- no PPI items in primary pilot
- no item without complete source refs is approved

### T4. Apply Review Decisions

Apply the decision pack using `apply_knowledge_item_review_decisions(...)`.

Acceptance:

- selected items become `approved`
- their capsules become `approved`
- non-selected items remain `pending`
- no `rule_assets` / `rule_collections` count changes
- apply report includes blocked/skipped/applied counts
- drift/hash mismatch test blocks

### T5. Implement Approved Source-Grounding Candidate Builder

Add service function:

```python
build_approved_source_grounding_candidates(...)
```

Do not reuse `build_source_rag_candidates(...)` without adding approval gates. It currently represents pre-existing source-RAG candidate logic, not reviewed-consumption gating.

Acceptance:

- old `build_source_rag_candidates(...)` is labeled as pre-review/internal candidate generation, not a reviewed-consumption gate
- collection stale/archived gates are enforced
- pending item not returned
- approved item returned
- stale approved item not returned
- approved item with non-approved capsule not returned
- approved item from stale collection not returned
- approved item from archived collection not returned
- approved item with bad quote hash not returned
- approved item with capsule quote hash mismatch not returned
- source refs not backed by referenced capsules are not returned
- output always sets `can_emit_hard_finding=false`

### T6. Add Query Script

Add read-only script:

```text
scripts/query_approved_knowledge_source_grounding.py
```

Acceptance:

- script does not import write helpers except read connection access
- no `INSERT`, `UPDATE`, `DELETE`, `DDL`
- default output is redacted
- supports `--collection-id`, `--query`, `--limit`, `--out-json`

### T7. Source-Grounding Smoke

Run the query script against the approved anti-seizure collection.

Acceptance:

- returns only approved support-only items
- includes source metadata and quote hash
- committed report removes verbatim quote text and source-document excerpts entirely
- reports `hard_findings_emitted=0`
- reports `rule_assets_written=0`, `rule_collections_written=0`

### T8. Tests

Add tests covering:

- non-PPI collection can be imported, reviewed, and queried
- pending items are not consumable
- rejected/needs_revision items are not consumable
- archived collection is not consumable
- stale collection is not consumable
- stale approved item is not consumable
- approved item with pending/rejected capsule is not consumable
- quote hash mismatch is not consumable
- capsule quote hash mismatch is not consumable
- source_refs_json refs not backed by evidence capsules are not consumable
- support-only item cannot emit hard finding
- script is read-only
- redacted report does not contain verbatim quote text, source-document excerpts, or claim text
- `rule_assets` / `rule_collections` counts do not change

Run adjacent regression:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_document_distillation_workbench \
  backend.tests.unit.test_workbench_knowledge_staging_import \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_knowledge_asset_ddl \
  backend.tests.unit.test_knowledge_asset_v3a0_schema \
  backend.tests.unit.test_knowledge_asset_v3a0_routing \
  backend.tests.unit.test_knowledge_asset_v3a0_source_rag \
  backend.tests.unit.test_knowledge_asset_v3a0_ddi_projection \
  -v
```

## 10. Red Lines

Stop if any of these happen:

- source-grounding returns `pending` items
- source-grounding returns items from stale or archived collections
- source-grounding returns stale items
- source-grounding returns items with non-approved capsules
- source-grounding returns bad quote hashes
- source-grounding returns source refs not backed by approved capsules
- support-only item is marked hard-finding-capable
- any `rule_assets` / `rule_collections` rows are inserted or updated
- any skill binding is created
- any retrieval index is updated
- any LLM call is added to the query path
- PPI becomes the primary pilot
- committed reports contain long quotes, raw model output, source packet text, or reviewer notes

## 11. Exit Criteria

v3b-1c is complete when:

- one non-PPI Workbench collection is officially imported into dev DB
- a small subset of its items is approved as support-only
- approved source-grounding query returns only safe reviewed candidates
- pending/stale/bad-hash/non-approved-capsule paths fail closed
- collection stale/archive paths fail closed
- ref-to-capsule binding is enforced
- zero `rule_assets` / `rule_collections` changes are proven
- reports are redacted and committed
- tests pass

## 12. What This Proves

It proves:

- distilled document knowledge can move from artifacts into DB
- DB items can be reviewed
- reviewed support-only items can be consumed as grounded answer material
- the system can use structured distilled knowledge without pretending it is a rule

It does not prove:

- broad document ingestion quality
- bulk throughput
- clinical sign-off
- deterministic rule execution
- production chat UI quality
- runtime skill integration

## 13. Next Decision After v3b-1c

After v3b-1c, choose one:

1. **v3b-1d Source-Grounding API/UI**
   - expose approved source-grounding candidates through an internal API or admin UI
2. **v3b-2 Skill Consumption Contract**
   - let a skill declare knowledge needs and consume approved support-only items
3. **ingestion-0**
   - measure raw PDF/table extraction quality
4. **distillation broader-run**
   - run the Workbench on at least one more non-PPI document

Do not start bulk processing until the consumption path is proven.
