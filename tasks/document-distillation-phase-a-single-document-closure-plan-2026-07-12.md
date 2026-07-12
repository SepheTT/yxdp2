# Phase A: Single-Document Distillation Closure Plan

**Date:** 2026-07-12
**Status:** draft for development review
**Branch base:** `origin/main@5ae3f945`
**Mainline:** document upload -> scoped/full distillation -> evidence review -> approved knowledge -> document Chat -> local repair -> reviewed replacement

## 0. Decision

Phase A is one delivery phase, one implementation branch, and one development review. It absorbs the proposed retrieval `cycle-3`; it must not create `A1/A2/A3` sub-phases merely because the work contains several tasks.

The phase is complete only when a real, non-PPI document can pass this loop:

```text
upload PDF
  -> parse and confirm scope
  -> distill all selected valuable content
  -> review exact evidence
  -> stage pending/support-only knowledge
  -> approve selected knowledge
  -> ask questions in document Chat with citations
  -> report an omission, wrong claim, or wrong citation
  -> create a source-grounded local repair
  -> review and stage the replacement
  -> atomically activate it
  -> ask the same question again and observe the corrected result
```

This is not a bulk-processing phase, a multi-document retrieval phase, or a hard-rule publication phase.

## 1. Why This Phase Is Necessary

The repository already has most of the single-document path. The remaining gaps are load-bearing rather than decorative:

1. cycle-2 honestly stopped at `not_go_qualified` because raw retrieval can match the correct clinical target in the wrong disease/treatment context;
2. table-like content is detected, but `table_structure_proven` is still always false and table-derived evidence has no row/cell fidelity gate;
3. Chat feedback creates remediation cases, but the current UI explicitly says it only records and triages them and does not repair knowledge;
4. the existing pipeline can retry structure nodes and merge partial content decisions, but there is no safe path from a Chat remediation case to a reviewed replacement item;
5. the system therefore proves generation, review, storage, and Chat separately, but has not yet proven the complete correction loop.

Phase A closes those gaps without widening into Phase B multi-document/version operations or Phase C bulk operations.

## 2. Current Code Truths To Reuse

Do not fork these owners.

| Capability | Current owner | Current truth |
|---|---|---|
| PDF run, scope, structural packets, bounded node retries | `backend/app/services/document_distillation_pipeline.py` | built; supports full/selected/custom scope and selective node retry |
| Human item decisions and PDF spot-check gate | `save_human_content_decisions(...)` | built; accepted items require explicit PDF spot check |
| Coverage ledger | `backend/app/services/document_distillation_scope.py` and pipeline | built; blocked/incomplete nodes cannot become review-ready |
| Workbench API | `backend/app/api/v1/document_distillation.py` | built; admin-authenticated run-id API |
| Workbench UI | `frontend/src/app/(admin)/document-distillation/page.tsx` | built; scope, review, staging, Chat launch, remediation triage |
| Approved source-grounding gate | `build_approved_source_grounding_candidates(...)` | built; approved/support-only/non-stale/evidence-complete only |
| Document Chat answer states | `build_document_grounded_answer(...)` | built; covered / possible gap / not found |
| Raw structural search | `search_run_structural_blocks(...)` | built; query-time only, never a formal citation |
| Remediation capture | `document_distillation_remediation_cases` and `create_remediation_case(...)` | built; capture and triage only |
| Knowledge review apply | `apply_knowledge_item_review_decisions(...)` | built; drift-guarded, pending capsules first, no rule publication |
| Staging import | `import_workbench_run_to_knowledge_staging(...)` | built; pending/support-only, no internal commit |

Current constraints that must remain true:

- raw blocks never become formal Chat citations;
- support-only knowledge cannot emit a hard finding;
- Workbench review is not clinical sign-off;
- no repair is activated without a fresh human review;
- no rule assets, rule collections, skill bindings, or retrieval indexes are written by this phase;
- source PDF, model raw output, claims, quotes, and review notes remain local-only unless source clearance explicitly permits otherwise.

## 3. In Scope

### 3.1 Retrieval context compatibility

Replace the cycle-2 one-topic-facet admission rule with a frozen, generic context-compatibility gate for raw candidates.

The rule must distinguish at least:

- clinical entity/context facets: disease, population, drug/class, procedure, treatment context;
- clinical target facets: organ, adverse effect, outcome, monitoring target;
- action facets: dose, adjustment, monitoring, treatment, timing, route, selection;
- low-value wording/context.

The implementation must not contain an anti-seizure-specific, PPI-specific, tumor-specific, or case-number-specific dictionary.

The cycle-3 candidate rule family is:

```text
raw admission requires:
  existing weighted anchor/coverage gates
  AND at least one matched non-action clinical facet
  AND sufficient coverage of the query's required high-specificity context facets

direct locator requires:
  raw admission
  AND the existing direct-locator evidence/role/window gates
```

`required_context_coverage` must be computed from query analysis and candidate matches. It must not be a decorative field. The exact threshold and general-purpose facet classification rules are calibrated only on the declared development set, then frozen before the new holdout is run.

Freeze the metric contract before development-set calibration:

- `required_context_facets` are normalized, non-action, non-low-value query facet groups;
- aliases inside one normalized facet group are OR alternatives and count once;
- distinct disease, population, drug/class, procedure, and treatment-context groups are hard context constraints and use AND semantics;
- clinical-target groups such as organ/adverse effect/outcome participate in weighted coverage but cannot alone satisfy a query that contains a hard context constraint;
- `required_context_coverage = matched required-context group weight / total query required-context group weight`;
- a hard context group absent from the entire selected document yields `not_found_in_document`;
- a hard context group present in the selected document but absent from one candidate rejects that candidate; other candidates may still produce covered/gap;
- the facet-group extraction rules, aliases, weights, denominator, and AND/OR semantics are frozen before threshold calibration, not fitted after seeing holdout results.

Cycle-1 case 25 and cycle-2 case 101 are visible regression cases, not holdout cases.

### 3.2 Native-text table evidence quality

Phase A supports a bounded, honest table slice:

- native-text PDF tables or table-like text with recoverable row/column boundaries;
- at least one representative clinical table in a real local-only PDF;
- deterministic table, row, and cell identifiers;
- page locator plus raw source offsets for every table evidence span;
- exact quote reconstruction from source text;
- human PDF row/cell spot checks before table-derived knowledge can be accepted.

The implementation must produce `table_evidence_packet.json` with:

```json
{
  "schema_version": "document_table_evidence/v1",
  "run_id": "...",
  "tables": [
    {
      "table_id": "...",
      "page_no": 1,
      "source_block_ids": ["..."],
      "caption": "local-only text or null",
      "headers": [{"column_id": "...", "text": "...", "raw_start_offset": 0, "raw_end_offset": 0}],
      "rows": [
        {
          "row_id": "...",
          "cells": [{"column_id": "...", "text": "...", "raw_start_offset": 0, "raw_end_offset": 0}],
          "row_text_hash": "sha256:..."
        }
      ],
      "structure_status": "candidate|verified|blocked",
      "spot_check_ids": []
    }
  ]
}
```

The extraction mechanism is fixed for Phase A; the implementer must not infer cells from already-flattened `ParseResult.pages[*].text` alone:

1. reopen the local source PDF through the existing PyMuPDF dependency (`pymupdf>=1.24`);
2. use `Page.find_tables()` as the primary native-text table/row/cell detector;
3. use `Page.get_text("blocks")` plus the existing page text to retain page/bounding-box provenance and map extracted cells back to raw page text;
4. normalize only with the existing exact-span NFKC/whitespace policy while maintaining normalized-to-raw offsets;
5. require a unique contiguous raw page span for every evidence-bearing cell; a row is a set of independently anchored cell spans and is not required to form one contiguous page-text quote;
6. if `find_tables()` is unavailable, returns ambiguous merged cells, or a row cannot be uniquely mapped to raw page text, mark that table/row `blocked` rather than inventing boundaries;
7. keep `ParseResult` backward compatible; table evidence is a sidecar artifact produced from the same source PDF, not a silent change to every parser consumer.

Each evidence-bearing cell becomes an exact source span/capsule. A table-derived claim may cite multiple verified cell capsules from the same row. `get_text("blocks")` is supporting provenance, not a substitute table parser. OCR/VLM-only tables remain out of scope and blocked.

Phase A does not add LlamaIndex, LlamaParse, LiteParse, Haystack, GraphRAG, or another vector database. PyMuPDF is already present and is tested first. If the real native-text table cannot pass with `find_tables()`, `native_table_evidence_ready=false`; evaluating a different parser becomes a later, separately justified adapter experiment rather than an automatic Phase A dependency.

`table_structure_proven=true` is allowed only when:

- at least one detected table is reconstructed;
- a human checks the selected header and representative rows against the PDF;
- all checked cells preserve row/column association and exact text;
- every table-derived accepted item cites verified row/cell identities;
- no unresolved table-structure blocker remains in the selected distillation scope.

Scanned/OCR tables, merged-cell ambiguity, or unrecoverable rows remain `blocked`; they must not be silently flattened and reported as proven. Supporting unsupported table forms is not required for Phase A, but fail-closed reporting is required.

### 3.3 Durable local repair workflow

The existing remediation case becomes the entrypoint. It does not itself mutate knowledge.

Supported repair routes:

| Case type | Phase A route |
|---|---|
| `missing_knowledge` | selectively distill one or more confirmed structural nodes and propose new candidate items |
| `knowledge_claim_incorrect` | propose a replacement item using the same stable identity and exact source evidence |
| `citation_mismatch` | propose replacement source refs from exact structural/table evidence; do not edit a quote by hand |
| `source_structure_error` | return to structure correction/retry; do not create a knowledge replacement until structure is valid |
| `answer_synthesis_error` | route to Chat behavior triage; do not mutate knowledge |
| `outside_document` | dismiss or keep blocked; do not distill unrelated material |

Add an expand-only audit table `document_distillation_repair_revisions` rather than overloading the remediation case's current status field:

```text
repair_revision_id PK
case_id FK -> document_distillation_remediation_cases
run_id
collection_id
repair_type
target_item_id nullable
target_stable_item_key nullable
target_structure_node_ids_json
proposal_hash
source_manifest_id_before
source_manifest_id_after nullable
replacement_item_id nullable
status draft|awaiting_review|staged|approved|activated|rejected|failed
proposal_json
decision_json nullable
created_by
reviewed_by nullable
created_at
updated_at
activated_at nullable
```

The migration must be idempotent. Expanding the remediation-case status CHECK to include `resolved` must preserve all existing rows, and `update_remediation_case(...)` must accept `resolved` only for the activation path or an equivalent guarded internal service path.

`proposal_json` is an authenticated-admin payload and may contain local review material. It must never be copied into committed closeouts. API summary responses and committed reports remain hash/locator-only.

Repair identity is deterministic. First compute `proposal_hash` from canonical JSON containing only semantic inputs:

```text
case_id
repair_type
target_item_id / target_stable_item_key
sorted target_structure_node_ids
source_manifest_id_before
proposed item behavior fields
sorted source-ref locator + quote-hash fields
```

Exclude timestamps, reviewer fields, model/session names, invocation latency, and mutable status. Then derive:

```text
repair_revision_id = "repair_rev_" + sha256(case_id + "|" + proposal_hash)[:32]
```

The first model invocation receipt for that revision remains immutable audit data. Replaying semantically identical proposal content returns the existing revision and IDs without overwriting its receipt. Any claim, condition, source-ref, target, or evidence change changes `proposal_hash` and therefore creates a new revision.

### 3.4 Repair proposal and review rules

A repair proposal may be generated by the configured build-phase strong model, but it is only a draft.

The proposal must include:

- remediation case and source question hashes;
- target item/stable key when replacing an item;
- target structural node IDs;
- exact evidence spans resolved against structural blocks or verified table rows/cells;
- proposed claim/subject/item type/condition/source refs;
- proposal hash and model invocation receipt;
- explicit change class: omission / claim correction / citation correction / structure correction;
- a human-readable diff against the old item for corrections.

The same agent/session may not both produce and approve the proposal. Human approval requires PDF spot checks for every accepted replacement source ref.

The strong model must never directly:

- update knowledge items;
- mark an item approved;
- mark an old item stale;
- alter the authoritative PDF/source packet;
- publish a rule or bind a skill.

### 3.5 Same-collection repair overlay

Phase A does not build Phase B's general document-version platform. It implements the minimum safe repair overlay inside the existing collection:

- omission: insert a new pending/support-only item with a deterministic repair item ID;
- claim/citation correction: insert a new pending/support-only item with the same `stable_item_key`, a new versioned `item_id`, and `replacement_of_item_id` in `_remediation` metadata;
- every staged repair item starts with `stale=true` and records `quality_flags_json.remediation_stale_reason=remediation_pending_activation:<repair_revision_id>`, so approval alone cannot make it consumable;
- the old approved item remains active while the replacement is pending;
- replacement source refs and capsules receive normal provenance and quote-hash validation;
- re-running the same repair proposal is idempotent;
- a changed proposal hash creates a new repair revision and cannot overwrite an approved replacement.

Repair IDs must not reuse `_db_item_id_for_workbench_item(source_manifest_id, stable_item_key)`, because an in-place source repair may retain both inputs and collide with the base item. Add a repair-only derivation:

```text
repair_item_id = "workbench_item_" +
  sha256(source_manifest_id + "|" + stable_item_key + "|" + repair_revision_id)[:32]
```

For an omission, first derive a source-anchored stable key from the accepted candidate's source authority/record identity/item type, then derive the item ID with the same repair formula. Replacement capsule IDs must derive from the repair item ID, so base and repair capsules cannot collide.

The base importer continues using its existing item-ID formula. Its current same-item re-import path preserves the existing `stale` value; Phase A must retain that behavior rather than add a second activated-repair branch to the shared importer. Because repair rows use a distinct repair item ID, base re-import does not address or delete them. Add regression tests proving that re-import keeps the superseded base item stale and leaves the activated replacement unchanged. A changed document/source manifest is a Phase B version event and must not silently carry this repair overlay into another collection/version.

Add a partial unique index as a DB backstop after auditing existing rows:

```sql
UNIQUE (collection_id, stable_item_key)
WHERE stable_item_key IS NOT NULL
  AND review_status = 'approved'
  AND stale = false
```

If existing data violates this invariant, migration must stop with an audit report rather than silently deleting or staling rows.

### 3.5.1 Review of pending-activation stale items

The existing `_review_decision_drift_reason(...)` rejects every stale item. Phase A must explicitly extend the review service; treating it as unchanged reuse would deadlock the repair flow.

A stale replacement may bypass only the generic `item_stale` review block when all are true:

- `quality_flags_json.remediation_stale_reason` equals `remediation_pending_activation:<repair_revision_id>`;
- a locked `document_distillation_repair_revisions` row exists for that ID;
- its `replacement_item_id` equals the reviewed item;
- its collection, stable key, proposal hash, expected item hash, and expected source-ref hash match;
- its status is `staged`; `awaiting_review` is proposal review before DB staging and cannot authorize knowledge-item approval;
- the decision is applied by an independent reviewer.

The pending-activation authorization is resolved in `apply_knowledge_item_review_decisions(...)` or its immediate DB-aware outer service: use `SELECT ... FOR UPDATE` to validate the repair revision, then pass an explicit validated authorization into `_review_decision_drift_reason(...)`. The pure drift helper must never authorize itself by reading `quality_flags_json` alone. Superseded, source-drifted, quote-drifted, archived, or forged pending-activation stale items remain blocked by the ordinary drift guard.

The base collection remains the Chat collection. No partial replacement collection is introduced.

### 3.6 Atomic activation

Activation is separate from staging and occurs only after the replacement item and all of its capsules are approved.

In one DB transaction:

1. lock the collection, repair revision, old item when present, replacement item, and replacement capsules in a fixed order;
2. recompute and validate proposal hash, item hash, source refs hash, quote hashes, collection ID, stable key, and review/capsule status;
3. for a correction, set the old item `stale=true` and record `quality_flags_json.remediation_stale_reason=remediation_superseded:<repair_revision_id>`;
4. set the approved replacement/new omission item `stale=false` and replace its pending marker with an activated repair audit flag;
5. for an omission, activate the new approved item without staling unrelated items;
6. recompute the collection content hash with the existing contract over the complete collection row set, including active, pending, and stale items/capsules;
7. mark the repair revision `activated` and the remediation case `resolved`; `resolved` must reference that activated repair revision and cannot be set by the ordinary disposition API;
8. commit all changes or roll back all changes.

The remediation-case status CHECK may be expanded to include `resolved`; existing rows and statuses must remain valid.

If any drift or validation fails, activation writes nothing. There is no review-status carryover after claim or source-ref changes.

Activation is idempotent: replay of an already activated revision returns the same final state after revalidating its linkage. The partial unique index and application-level locks jointly guarantee at most one approved, non-stale row per `(collection_id, stable_item_key)`.

### 3.7 Workbench UX

Keep the existing `/document-distillation` page. Do not add another admin product surface.

Replace the current flat feedback buttons with a compact remediation inbox:

- rows show issue type, question summary, answer state, and repair status;
- selecting a row opens one unframed detail workspace;
- the detail view shows current answer/citation state, target item or raw block, proposed replacement, exact evidence, and a clear old/new diff;
- technical IDs are hidden by default and available only in a diagnostic disclosure;
- exactly one primary action is visible for the current repair state;
- secondary actions use small outline/ghost controls;
- no oversized pills, duplicate save buttons, nested cards, hero copy, or button wall;
- table evidence is rendered as a compact row/column preview with page locator and spot-check checkbox;
- the page states clearly that model proposals are drafts and activation requires human approval.

State-driven primary actions:

```text
reported/triaged        -> create repair draft
draft                   -> submit for review
awaiting_review         -> record repair decision
approved but not staged -> stage replacement
staged/pending          -> open knowledge review
approved                -> activate replacement
activated               -> re-run original Chat question
blocked/failed          -> inspect blocker or retry safe step
```

The UI must never offer activation for a pending item, failed spot check, stale proposal, or drifted source.

## 4. Out Of Scope

- multi-document Chat or corpus-wide Chat;
- document collection selection beyond the current single-document context;
- general document-version browsing, rollback UI, or review carryover across full document versions;
- bulk upload queue and throughput optimization;
- OCR/scanned-table reconstruction;
- automatic clinical sign-off;
- rule-asset or hard-validator publication;
- runtime skill binding or RAG indexing;
- PPI repair work;
- a new model-provider or credential system;
- LlamaIndex/LlamaParse/LiteParse/Haystack/GraphRAG adoption in Phase A;
- embeddings, vector search, or a knowledge graph added only to fix retrieval cases;
- disease-specific keyword patches for known evaluator questions.

## 5. Evaluation Discipline

Phase A has three independently reported component gates:

- `retrieval_context_ready`;
- `native_table_evidence_ready`;
- `repair_loop_ready`.

A component implementation and its honest not-go evidence may be committed without pretending the whole Phase passed. `single_document_internal_beta_ready=true` and entry to Phase B require all three component gates. A table-source or retrieval holdout blocker must not erase or roll back a correctly completed repair-loop implementation, but it does keep Phase A overall not-ready.

### 5.1 Retrieval development and holdout sets

Before modifying the context gate:

1. retain cycle-1 case 25 and cycle-2 case 101 as visible regressions;
2. create a development set containing cross-context negatives and valid positives;
3. create a new source-safe holdout with questions not used to choose thresholds or facet rules;
4. write fixture hashes and frozen formula metadata before the first holdout run.

The development set may choose the context-coverage threshold and generic facet classification. After the first holdout run, no threshold, alias, facet set, analyzer, scoring, or ranking change is allowed in Phase A.

If the holdout misses, Phase A remains `not_go_qualified`; do not tune it inside the phase.

Minimum retrieval gates:

- all previous 30 cycle-1/cycle-2 regression questions remain strict-pass;
- case 25 remains not found;
- case 101 becomes not found through the generic context rule;
- all prior 18 gap questions retain a direct first locator;
- all approved questions retain mandatory approved item IDs;
- new holdout strict and negative thresholds are frozen before measurement;
- raw text never enters a formal citation.

### 5.2 Table fidelity measurement

Before implementation measurement, freeze a table spot-check manifest with:

- source file hash;
- selected page/table IDs;
- expected header count and representative row/cell coordinates;
- exact PDF visual-check requirements;
- minimum three checked rows from at least one clinically meaningful table;
- at least one negative/ambiguous table fixture that must remain blocked.

Passing parser fixtures alone cannot set `table_structure_proven=true` for the real source.

### 5.3 Repair acceptance cases

Use an isolated dev acceptance collection. Do not corrupt or overwrite the durable pilot collection to create failures.

Prove three cases end to end:

1. **Omission**: Chat reports a gap -> repair extracts an omitted source-backed item -> human review -> stage/approve/activate -> same question becomes covered.
2. **Wrong claim**: Chat answer points to an intentionally incorrect acceptance item -> replacement claim is generated from exact source -> old item stays active while pending -> after approval/activation old item becomes stale and corrected item is returned.
3. **Wrong citation**: citation mismatch is reported -> replacement ref is selected from exact source/table evidence -> bad ref is never edited in place -> after approval/activation Chat returns the correct quote hash/locator.

At least one case must use the real local-only non-PPI PDF. The remaining deterministic failure injections may use source-safe fixtures, but the closeout must distinguish fixture proof from real-source proof.

## 6. API Contract

Add thin admin-authenticated endpoints under the existing document-distillation router:

```text
GET  /document-distillation/runs/{run_id}/remediation-cases/{case_id}
POST /document-distillation/runs/{run_id}/remediation-cases/{case_id}/repair-draft
GET  /document-distillation/runs/{run_id}/repair-revisions/{repair_revision_id}
POST /document-distillation/runs/{run_id}/repair-revisions/{repair_revision_id}/submit
POST /document-distillation/runs/{run_id}/repair-revisions/{repair_revision_id}/decision
POST /document-distillation/runs/{run_id}/repair-revisions/{repair_revision_id}/stage
POST /document-distillation/runs/{run_id}/repair-revisions/{repair_revision_id}/activate
```

Rules:

- use the existing admin role dependency;
- resolve `run_id` through the existing safe workbench-root resolver;
- stage and activate default to dry-run; writes require explicit `apply=true`;
- service functions do not commit;
- API responses are recursively sanitized and never expose raw output, absolute paths, provider URLs, secrets, or unapproved source text outside the authenticated review detail;
- optimistic concurrency uses expected proposal/item/source-ref hashes;
- stable error codes distinguish invalid case route, missing exact evidence, spot-check required, reviewer conflict, staging drift, activation drift, and not-approved replacement.

## 7. Implementation Tasks

### T0 Baseline And Frozen Inputs

- create the implementation branch from current `origin/main`;
- record current DB counts for knowledge, capsules, rule assets, and rule collections;
- record hashes of the real run's structural packet, scope contract, coverage ledger, accepted item artifacts, and table candidate pages;
- freeze retrieval development/holdout fixtures and table spot-check manifest;
- confirm source licensing/PHI/commit policy; real source material remains local-only by default;
- confirm whether the existing anti-seizure PDF contains a suitable native-text table; if not, require a second licensed/local-only table-bearing PDF before table proof can pass.
- do not install a second parser speculatively; if PyMuPDF fails the real-table gate, report the table component not-go and record a later parser-adapter comparison as an optional next decision.

### T1 Context-Compatible Raw Retrieval

- extend query analysis with generic facet classes and required-context diagnostics;
- implement context coverage in `_raw_block_match(...)` and direct-locator qualification;
- keep approved retrieval and consumption gates unchanged;
- expose redacted match diagnostics for evaluation;
- add regression tests for cases 25 and 101 plus positive anti-seizure questions;
- run the frozen holdout exactly once after formula freeze.

### T2 Table Evidence Packet And Gate

- add deterministic native-text table segmentation through PyMuPDF `Page.find_tables()` in the existing pipeline owner;
- use `Page.get_text("blocks")` and exact normalized-to-raw mapping for page/bbox/raw-offset provenance;
- map table/row/cell text to raw source offsets and page locators;
- write `table_evidence_packet.json` atomically under the run lock;
- allow candidate evidence to reference verified table row/cell IDs;
- add human table spot-check decisions and recompute `table_structure_proven`;
- keep ambiguous and unsupported tables blocked;
- make coverage/review-ready gates account for in-scope blocked tables.

### T3 Repair Revision Persistence

- add the expand-only repair revision table and indexes;
- safely expand remediation status to include `resolved`;
- audit then add the partial unique index for one approved/non-stale item per collection/stable key;
- add CRUD/service contracts with row locking and idempotency;
- implement canonical proposal hashing and deterministic `repair_revision_id`; identical proposal replay must return the original immutable revision/receipt;
- keep proposal source content out of committed artifacts;
- add sanitized report projections.

### T4 Repair Draft Generation

- route each remediation case type to the correct repair strategy;
- use selective node retry rather than full-document redistillation;
- validate exact source/table evidence before saving a proposal;
- preserve model invocation receipts and independent-review identity;
- build human-readable old/new diffs;
- never mutate staging or knowledge during draft generation.

### T5 Repair Review, Staging, And Activation

- record independent human decisions and PDF/table spot checks;
- validate pending-activation authorization in the DB-aware outer review service with `SELECT ... FOR UPDATE`, pass the validated result into the pure drift guard, and keep every other stale reason blocked;
- derive replacement item/capsule IDs with `repair_revision_id` so the base row cannot be overwritten;
- stage deterministic pending/support-only/stale overlay items in the same collection so they remain non-consumable until activation;
- preserve the old approved item until replacement approval;
- implement drift-guarded dry-run/apply activation;
- atomically stale superseded items and activate approved replacements;
- recompute collection content hash without changing unrelated item hashes;
- ensure rollback leaves no partial stale/active state;
- ensure a later base re-import cannot overwrite the overlay or reactivate a superseded base item;
- preserve the existing importer behavior that carries forward an item's current stale state; do not add a parallel repair-aware import path unless a failing regression proves it necessary;
- write zero rule assets, rule collections, skill bindings, or indexes.

### T6 Workbench UX

- replace the flat remediation button row with the compact state-driven inbox and detail workspace;
- add repair draft, evidence/table preview, diff, review, staging, activation, and re-test actions;
- maintain exactly one primary action;
- keep medical-facing labels simple and hide technical identifiers by default;
- verify desktop and mobile layouts with screenshots and no horizontal overflow.

### T7 Real End-To-End Acceptance

- run the real non-PPI PDF through scope/full distillation without modifying its authoritative source;
- complete representative human item and table spot checks;
- stage/approve a bounded reviewed subset;
- execute the frozen Chat retrieval suite;
- execute omission, wrong-claim, and wrong-citation repair cases;
- re-run the original questions after activation;
- verify old corrected items are stale, replacements are approved/non-stale, and unrelated items are unchanged;
- keep clinical sign-off explicitly false unless a qualified human supplies it.

### T8 Closeout

Write source-safe JSON/Markdown closeouts containing:

- retrieval regression and holdout metrics;
- table detection/verified/blocked counts and fidelity result;
- remediation counts by type/status;
- before/after item IDs only where safe, hashes, and stale/activation counts;
- DB/rule/index before/after counts;
- real-source vs fixture evidence labels;
- explicit `single_document_internal_beta_ready` boolean;
- explicit `retrieval_context_ready`, `native_table_evidence_ready`, and `repair_loop_ready` booleans plus the overall boolean;
- explicit not-proven list;
- no source excerpts, claims, descriptive section text, absolute paths, provider URLs, credentials, or local-only filenames.

## 8. Test Gates

### 8.1 Backend

Add or extend tests for:

- required context coverage rejects case 101;
- valid disease/population/drug context positives remain covered/gap as expected;
- pure action and wrong-context matches cannot become raw candidates/direct locators;
- approved retrieval is unchanged;
- native table rows/cells preserve exact offsets and hashes;
- table extraction uses real `find_tables()` output and blocks rows that cannot uniquely map back to raw page text;
- every evidence cell has its own exact contiguous raw span/capsule; a row may aggregate multiple verified cell spans without inventing one contiguous quote;
- ambiguous/unsupported tables remain blocked;
- table-derived accept requires verified row/cell spot check;
- remediation routing never mutates knowledge during capture/draft;
- same-agent proposal/review is rejected;
- a DB-validated pending-activation stale item can be approved, while forged/superseded/drifted stale items remain blocked;
- omission/claim/citation repairs stage pending/support-only items;
- staged replacements remain stale and non-consumable even after review approval, until activation succeeds;
- old approved item remains active before replacement approval;
- activation requires approved item and approved capsules;
- activation atomically stales the superseded item;
- activation drift and injected write failure roll back fully;
- idempotent replay does not duplicate revisions/items;
- two identical proposal attempts return the same `proposal_hash`, `repair_revision_id`, repair item ID, and capsule IDs;
- a semantic proposal change produces a different revision ID;
- base and repair rows with the same stable key have different item IDs and capsule IDs;
- base re-import after activation does not overwrite the replacement or revive the superseded item;
- base re-import preserves the old stale state without requiring a new repair-specific importer branch;
- concurrent activation cannot create two approved/non-stale rows for one stable key;
- activation changes collection content hash and the hash input includes the complete collection, including stale rows;
- zero rule assets/collections/index/skill writes;
- raw blocks remain absent from formal citations.
- ordinary remediation disposition cannot set `resolved`; activation can set it only with a matching activated repair revision.
- context coverage tests lock the denominator, alias-group OR semantics, hard-context AND semantics, document-absent not-found path, and candidate-mismatch rejection path.

Run at least:

```bash
PYTHONPATH=backend backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_distillation_pipeline \
  backend.tests.unit.test_document_distillation_scope_coverage \
  backend.tests.unit.test_document_distillation_api \
  backend.tests.unit.test_document_grounded_chat_service \
  backend.tests.unit.test_approved_source_grounding \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_knowledge_item_review_service \
  backend.tests.unit.test_document_distillation_repair_service -v
```

### 8.2 Frontend

Add deterministic tests for:

- one primary action for every remediation state;
- no activate action for pending/drifted/failed repairs;
- table evidence spot check is required before accept;
- old/new diff and evidence are visible without exposing technical IDs by default;
- no oversized button wall or duplicate save actions;
- covered/gap/not-found Chat states remain correctly labeled.

Run:

```bash
cd frontend
./node_modules/.bin/tsx src/lib/document-distillation-workbench.test.ts
./node_modules/.bin/tsx src/lib/document-distillation-scope.test.ts
./node_modules/.bin/tsx src/lib/document-distillation-repair.test.ts
./node_modules/.bin/tsc --noEmit
npm run build
```

### 8.3 Visual And Side-Effect Checks

- inspect `/document-distillation` at desktop and mobile widths;
- verify no overlap, horizontal overflow, nested-card clutter, or more than one primary action;
- run `git diff --check`;
- verify local-only run/source files are not tracked;
- compare persistent artifact hashes before/after read-only Chat evaluation;
- compare DB counts and rule/index tables before/after dry runs;
- scan committed outputs for source text, claims, paths, URLs, and secrets.

## 9. Hard Stop Conditions

Stop and report honestly if any condition occurs:

- retrieval holdout misses after formula freeze;
- case 101 is fixed with a disease-specific keyword or evaluator-specific branch;
- approved retrieval or its safety gate is weakened;
- an unsupported table is marked proven;
- table cells/rows are inferred only from flattened page text without `find_tables()` provenance;
- a table-derived item can be accepted without row/cell spot check;
- repair draft generation changes knowledge or review state;
- old approved knowledge is staled before replacement approval;
- a staged replacement collides with and upserts over the old item/capsules;
- a forged pending-activation quality flag bypasses the stale review guard;
- activation can leave both old and replacement items consumable for a correction;
- activation failure leaves partial writes;
- raw text appears in formal Chat citations;
- a repair carries over approval after claim/source-ref changes;
- any rule asset, rule collection, skill binding, or retrieval index is written;
- local-only source/raw/review content enters Git;
- the closeout calls engineering review clinical sign-off;
- the real table/source prerequisite is unavailable but the closeout claims Phase A passed.

## 10. Exit Criteria

Phase A is complete only when all are true:

1. previous retrieval regressions remain green;
2. case 101 is closed by a generic frozen context rule;
3. the new holdout meets its predeclared thresholds;
4. one real native-text clinical table passes row/cell fidelity and human PDF spot checks, or Phase A remains blocked;
5. selected-scope coverage is review-ready with no unexplained blocked node/table;
6. approved Chat answers use only approved, non-stale, evidence-complete knowledge;
7. omission, wrong-claim, and wrong-citation repair paths each pass end to end;
8. no repair requires full-document redistillation unless the structure itself is globally invalid;
9. old knowledge remains active until replacement approval and is staled atomically at activation;
10. the base and repair item/capsule identities are distinct, and base re-import preserves the activated overlay;
11. the same post-repair questions return the expected corrected statuses/citations;
12. UI tests, responsive screenshots, backend regressions, typecheck, and production build pass;
13. DB/rule/index and artifact side-effect reports are clean;
14. committed closeouts are source-safe and distinguish real-source proof from fixtures;
15. all three component gates are reported independently and pass before `single_document_internal_beta_ready=true`;
16. clinical sign-off remains separately reported and is not fabricated.

If retrieval or real table fidelity remains not-go, the implementation may still be committed as honest evidence, but Phase A itself is not complete and Phase B must not start.

## 11. What Comes Next

Only after Phase A passes:

- **Phase B:** multi-document scope, document/version lifecycle, conflicts, current-version selection, rollback/audit, and a thin support-only Skill consumption outlet;
- **Phase C:** bulk queue, retries/resume, operations, permissions/licensing/PHI, clinical sign-off workflow, monitoring, backup/recovery, and production rollout.

Do not open a separate `cycle-3` phase. Retrieval context compatibility is T1 inside Phase A.
