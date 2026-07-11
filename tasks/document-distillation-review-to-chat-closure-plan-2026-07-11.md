# Document Distillation Review-to-Chat Closure Plan

**Date:** 2026-07-11
**Status:** writing plan for review
**Target:** one implementation branch, one review cycle, one merge
**Mainline:** medical document -> scoped distillation -> human review -> reviewed knowledge -> evidence-grounded Chat

## 0. Why This Is The Next Mainline Step

The platform can now take a real medical document, build a deterministic structure map, let the operator choose a scope, distill that scope with a strong model, account for every selected structure node, and produce a review-ready candidate set.

The current anti-seizure guideline run proves the engineering side of that path:

- run id: `scope-full-anti-seizure-adr-20260711-r7`
- scope mode: `full`
- 13 clinical questions detected
- 16 of 16 numbered recommendations accounted for
- 302 candidate items
- 0 bibliography-derived candidates
- 0 unaccounted nodes
- 0 structure or continuation blockers
- current stage: `awaiting_human_review`
- no knowledge staging, rule, retrieval-index, or skill-binding writes from that run

The remaining product uncertainty is no longer whether the pipeline can emit artifacts. It is whether reviewed distilled knowledge is useful to a doctor in a real question-and-answer flow, whether every answer remains tied to the original document, and whether the product can expose likely distillation omissions instead of silently hiding them.

This phase closes that loop. It is not a new governance program and it is not another distillation-algorithm phase.

## 1. One-Phase Objective

Deliver one coherent path:

```text
review-ready candidate set
  -> incremental human decisions
  -> accept-only staging sync
  -> explicit DB approval for a small pilot subset
  -> "Verify in Chat"
  -> single-document evidence-grounded answer
  -> original-source citations
  -> possible-distillation-gap signal
  -> feedback returned to the review workbench
  -> remediation case captured with exact item/source/block context
```

The implementation is successful only if a doctor can ask a question about one distilled document and see:

1. an answer supported only by approved distilled knowledge;
2. the exact reviewed knowledge items used;
3. source locators and original-document quotes;
4. a clear signal when the source document appears to contain relevant material that is absent from approved distilled knowledge;
5. a way to return correctness, citation, or omission feedback as an actionable remediation case with enough context for the next repair decision.

## 2. Non-Goals

This phase must not drift into adjacent work.

- No PPI repair or PPI corpus expansion.
- No new distillation prompt work unless the real Chat pilot exposes a systematic extraction defect.
- No PDF/OCR parser redesign.
- No multi-document or cross-library Chat.
- No hundred-document throughput or bulk orchestration.
- No validator/rule publication.
- No hard findings, clinical alerts, or automated prescribing decisions.
- No skill binding or runtime skill execution.
- No broad retrieval-index redesign.
- No complex multi-reviewer workflow, review-history platform, or governance dashboard.
- No generic case-management platform. The remediation records and actions in this phase exist only to repair distilled-document knowledge and grounded Chat answers.
- No model-executed knowledge remediation in this phase. Missing-knowledge redistillation, claim supersession, citation replacement, page-level structure repair, and answer-regression replay are selected later from real captured defects.
- No page-level reparse or OCR-repair subsystem; the current parser operates at whole-document scope.
- No large visual redesign of Chat or the distillation workbench.
- No claim that content acceptance equals clinical sign-off.

## 3. Current Code Facts To Reuse

### 3.1 Scope-driven review artifacts already exist

`backend/app/services/document_distillation_pipeline.py` already provides:

- `review_items_summary(...)`
- `protected_item_detail(...)`
- `save_human_content_decisions(...)`
- `validate_scope_run(...)`
- coverage-ledger and `review_ready` gates

The current `save_human_content_decisions(...)` requires the submitted decision IDs to equal the entire candidate set and writes one complete decision artifact. The frontend mirrors that behavior by refusing submission until every item has a decision. This all-or-nothing behavior is the first contract that must change.

### 3.2 Accept-only staging building blocks already exist

`backend/app/services/knowledge_item_service.py` already imports Workbench items, preserves review provenance, skips rejected/merge decisions, and contains accepted-only handling for the existing multi-unit artifact mode.

The new scope-driven path must not weaken the existing whole-run validation contract. It needs a dedicated accepted-subset staging contract that reuses the existing row validation and provenance logic.

### 3.3 Reviewed source-grounding gate already exists

`build_approved_source_grounding_candidates(...)` already fails closed unless:

- the collection is not stale or archived;
- the item is `approved`;
- the item is `support_only`;
- item and source-reference hashes are current;
- source refs are complete;
- referenced capsules exist and are approved;
- quote hashes match original capsule text;
- the runtime projection cannot emit a hard finding.

This function is the only allowed distilled-knowledge retrieval source for formal Chat answers in this phase.

### 3.4 Chat already has mature sessions and streaming

The existing Chat system already provides:

- owned sessions;
- model selection;
- message history;
- streaming responses;
- file and document context;
- evidence-capable message structures;
- authenticated reviewer-facing routes.

This phase must add a document-distillation context to the existing Chat. It must not create a second Chat product or fork the general session implementation.

## 4. Product Contract

### 4.1 Two entry points, one underlying context

This phase implements one primary entry point and one visible context surface.

#### Entry A: distillation workbench

When a scope-driven run has a staging collection and that collection contains at least one explicitly DB-approved consumable item, show:

> Verify in Chat

The action creates a new Chat session bound to the current distilled document and opens `/chat/{session_id}`.

The user never types a `run_id`, `collection_id`, `scope_hash`, or filesystem path.

#### Entry B: Chat context strip

The opened Chat session shows a compact persistent strip:

```text
Validating: Anti-seizure medication adverse reaction management guideline (2023)
Approved knowledge: 5 | Human-decided candidates: 14 / 302 | Scope: full
```

The strip is informational and removable only by leaving the document-validation session. It must not become a large card or button cluster.

The general document picker and multi-document selection are deferred. The formal platform can later expose `Ask this document` from a document-library page using the same session context contract.

### 4.2 Development and formal-platform semantics

The implementation is both a development validation tool and the foundation of the formal platform, but the claims differ:

- Development pilot: validates one real distilled document and a small approved subset.
- Formal platform foundation: establishes persistent document-bound Chat sessions and reviewed-only retrieval.
- Not proven here: multi-document clinical generality, clinical sign-off, or hospital-wide library search.

No UI label may expose `run_id` as the document identity. The user-facing identity is the document title plus version/status metadata.

## 5. Decision 1: Incremental Human Review

### 5.1 Persist partial decisions

Replace the all-or-nothing content-decision write with an incremental upsert contract.

Required behavior:

- A request may contain one or more decisions; it does not need all 302 items.
- Decisions are keyed by `item_id`.
- Existing decisions not mentioned in the request remain unchanged.
- A later request may change an existing decision, subject to item/source hash drift guards.
- Every saved decision records reviewer, timestamp, expected item hash, expected source-ref hash, PDF spot-check state, and note.
- `accept` still requires `pdf_spot_check_passed=true`.
- A stale scope hash, distillation output hash, item hash, or source-ref hash fails before write.
- Partial save does not mark the run fully validated or `staging_ready`.
- Partial save does not call `write_state(..., stage="validating")`; the run remains `awaiting_human_review` until every candidate has a saved decision and the explicit complete-review validation is requested.
- The existing complete-run validation remains available and still requires a complete decision set.

The decision artifact becomes a durable map/list containing both progress metadata and the decisions currently made:

```json
{
  "candidate_count": 302,
  "decided_count": 14,
  "accepted_count": 9,
  "revise_count": 3,
  "rejected_count": 2,
  "pending_count": 288,
  "complete": false,
  "decisions": []
}
```

The schema version must change. The service exposes one normalized decision reader that accepts both the legacy complete artifact (`document_distillation_human_decisions/v3c`) and the new partial-progress artifact. Complete validation uses the normalized view and still requires decision IDs to equal the candidate set. Accepted-subset staging uses the same normalized view but reads only saved `accept` decisions.

### 5.2 Review UI

The workbench must:

- load previously saved decisions;
- save a decision immediately after the reviewer chooses `accept`, `revise`, or `reject`;
- debounce note edits and save them on blur; do not require all items or a page-level submit;
- preserve decisions after refresh;
- show `decided / total` and accepted/revise/reject/pending counts;
- group candidates by clinical question, numbered recommendation, or structure node;
- keep the existing item-detail and evidence spot-check surface;
- show a compact `saving / saved / retry` state near the current item and never imply a failed save succeeded;
- retain the current item and scroll position after save or refresh;
- provide `next unresolved` navigation so the reviewer does not repeatedly scan the full list;
- avoid a second row of oversized action buttons.

Decision controls are the primary interaction; there is no large `Save review progress` button because progress is persisted incrementally. The only stage-level primary action is `Validate complete review`, and it appears only when every candidate has a saved decision. Staging remains a clearly separate command.

No bulk accept-all action is allowed. A group-level action may be added only if it still requires explicit PDF/evidence confirmation for every accepted item.

## 6. Decision 2: Accepted-Subset Staging Sync

### 6.1 Do not weaken whole-run validation

The current `validate_scope_run(...)` whole-run quality gate remains unchanged: it proves that every candidate received a final human decision.

Partial progress uses a separate operation:

> Sync accepted items to staging

Its eligibility is item-level, not a claim that the entire run is complete.

This is a net-new dedicated staging path. It must not call the current `import_workbench_run_to_knowledge_staging(...)` entry unchanged because that function starts with `validate_pack(...)` and rejects any run whose whole-run `go_qualified` value is not true. The new path gates on `coverage.review_ready=true`, then reuses the existing item mapping, `validate_knowledge_item_row`, capsule/provenance validation, hash computation, and transaction helpers on the accepted subset only.

The generic importer remains unchanged for legacy complete-run imports. Shared lower-level row builders may be extracted only when doing so preserves existing behavior and tests.

### 6.2 Item-level staging gates

An item can be synchronized only if:

- the scope coverage ledger is `review_ready`;
- its saved human decision is `accept`;
- PDF spot check passed;
- item and source-ref hashes still match the distillation artifacts;
- all source refs pass provenance and quote-hash validation;
- it is mapped to `support_only`;
- no runtime projection or hard-finding capability is attached.

`pending`, `revise`, `reject`, `merge`, stale, and hash-drifted items are excluded and reported by ID/reason.

For scope-driven artifacts, accepted-only means exactly `action == "accept"`. The existing `accepted_only = artifact_mode == "multi_unit_v1"` condition does not cover `scope_driven_v1`; the dedicated path must not inherit the legacy branch where `revise` is accepted into staging as pending.

### 6.3 Idempotency and changed decisions

- The collection identity remains based on document/source/scope/distillation identity, not review counts.
- Repeated synchronization is idempotent.
- Newly accepted items are added as DB `pending` knowledge items.
- Existing DB review state is not overwritten by a routine sync.
- Decision-drift downgrade is net-new behavior; the current importer only preserves prior review status and does not implement this safety transition.
- If a previously synchronized item later changes from `accept` to `revise` or `reject`, the next synchronization must, in the same DB transaction as the accepted-subset upsert, mark the staged row `review_status=needs_revision` and `stale=true`, record `content_decision_changed_after_staging` in quality flags, and keep the row out of Chat consumption. It must not preserve `approved` merely because the DB review happened earlier.
- Repeating the same synchronization is idempotent: already downgraded rows remain downgraded, the reason is not duplicated, and no approved state is restored.
- No item is physically deleted as part of this phase.

### 6.4 Approval remains explicit

Content acceptance permits staging; it does not permit formal Chat consumption.

The existing DB review pack and review-apply path remains the explicit approval step. The pilot may approve a small, genuinely checked subset. Only DB `approved` items can be returned by `build_approved_source_grounding_candidates(...)`.

The workbench must expose this as a human-readable in-product action, not as a decision-pack or collection-ID operation:

> Approve for document Q&A

Only an authorized reviewer can use it. The approval surface shows the selected staged items, content-review decision, source/evidence status, and the statement `support-only; no hard finding`. It first produces a dry-run summary, then requires explicit confirmation before applying the existing DB review decision path. The UI constructs the decision pack and drift guards internally; the user never edits JSON or types a collection ID.

The action is disabled when evidence, item/source hashes, capsule status, or collection state fails the existing approval gates. A successful approval updates the visible `pending / approved / needs revision` counts and makes `Verify in Chat` available only when at least one item is consumable through `build_approved_source_grounding_candidates(...)`.

## 7. Decision 3: Persistent Document-Bound Chat Context

### 7.1 Session context

Add one additive, nullable document context to existing Chat sessions. Prefer an expand-only JSON column on `chat_sessions` rather than a new session system.

The presence of a validated `document_context_json.context_type == "distilled_document_validation"` is sufficient to identify this route. Do not add a new `session_type`; current `session_type` remains for existing chat/pinned-skill semantics.

Minimum context:

```json
{
  "context_type": "distilled_document_validation",
  "run_id": "scope-full-anti-seizure-adr-20260711-r7",
  "collection_id": "...",
  "source_id": "...",
  "source_title": "...",
  "source_doc_type": "guideline",
  "source_manifest_id": "...",
  "scope_hash": "...",
  "distillation_output_hash": "..."
}
```

Server rules:

- The context is created server-side from an authorized distillation run and collection.
- The client cannot submit arbitrary filesystem paths or substitute another collection ID.
- Session ownership and document visibility are enforced on every read and message.
- The context is immutable for the session. Asking another document creates another session.
- Archived/stale collections remain visible in history but cannot answer new questions.

### 7.2 API

Add a thin endpoint under the distillation router:

```text
POST /api/v1/document-distillation/runs/{run_id}/chat-session
```

Input:

```json
{ "collection_id": "..." }
```

The server validates the run/collection relationship, creates an owned Chat session with document context, and returns the normal Chat session response.

The endpoint does not perform staging or approval implicitly.

## 8. Decision 4: Dual Retrieval For Validation

The purpose of dual retrieval is to distinguish a supported answer from a possible distillation omission.

### 8.1 Channel A: approved distilled knowledge

Retrieve only through `build_approved_source_grounding_candidates(...)` scoped to the session collection.

These candidates may support the answer.

### 8.2 Channel B: original structural blocks

Search only role-homogeneous, in-scope structural blocks from the bound distillation run.

Requirements:

- bibliography, author, metadata, and explicitly excluded blocks never qualify;
- raw page-block parents cannot be returned as direct evidence;
- retrieval returns block ID, page/section locator, role, raw text hash, and the minimal matching excerpt;
- the search is scoped to one bound run and cannot search arbitrary local directories;
- first implementation may use deterministic lexical/BM25-style ranking over the run blocks; no new global vector index is required;
- original-block retrieval is a coverage diagnostic, not permission to bypass human approval.

### 8.3 Three result states

Every answer must classify itself as one of:

1. `covered_by_approved_knowledge`
   - approved distilled candidates support the answer;
   - answer claims cite those items and their original source refs.

2. `possible_distillation_gap`
   - no approved distilled candidate adequately supports an answer;
   - one or more relevant original structural blocks were found;
   - the system does not silently turn those raw blocks into a normal approved answer.

3. `not_found_in_document`
   - neither approved distilled knowledge nor original blocks provide sufficient evidence.

Pending candidates may be counted for diagnostics but must not be used in the formal answer. Admin validation UI may display that a related pending candidate exists, clearly labeled as unreviewed.

`possible_distillation_gap` is an explicitly heuristic diagnostic because Channel B uses bounded lexical/BM25-style matching rather than a proven semantic completeness oracle. It may contain false positives or false negatives. This does not weaken answer safety because raw-block matches never support a normal formal answer; they only trigger a feedback/remediation case for human follow-up. The UI and closeout must not report gap precision as proven.

## 9. Decision 5: Evidence-Grounded Chat Answer Contract

Document-validation sessions use a dedicated answer service inside the existing Chat turn flow. They must not rely on the general agent to decide whether to honor the document boundary.

In `backend/app/api/v1/chat.py`, the document-context branch must execute after session ownership/message persistence is established but before the global `feature_default_agent_chat` branch and before construction/execution of the general `_active_chat_tools` loop. A valid document-bound session returns its dedicated `StreamingResponse` from that branch. It must never call `_handle_default_agent_turn`, pinned-skill execution, or the generic tool-orchestration path.

Creating a document-bound session with pinned-skill fields is invalid. Existing pinned-skill sessions cannot acquire document context.

The service may call the selected Chat model to synthesize wording, but the inputs and outputs are constrained.

Minimum structured result:

```json
{
  "answer_status": "covered_by_approved_knowledge",
  "answer_markdown": "...",
  "knowledge_citations": [
    {
      "item_id": "...",
      "claim_text": "...",
      "review_status": "approved",
      "source_refs": [
        {
          "doc_id": "...",
          "page_no": 8,
          "section": "...",
          "quote_text": "...",
          "quote_hash": "sha256:..."
        }
      ]
    }
  ],
  "raw_block_matches": [],
  "limitations": []
}
```

Post-generation guardrails must verify:

- every cited item came from the approved candidate set;
- every cited quote/hash matches the stored source ref and approved capsule;
- no uncited substantive claim is emitted as a document-backed conclusion;
- `possible_distillation_gap` never masquerades as an approved answer;
- support-only knowledge cannot produce a hard finding or patient-specific instruction;
- the answer states that it is document-grounded information, not clinical sign-off.

The normal Chat message history stores the user question and rendered answer. Evidence metadata is stored in message metadata using the existing evidence/message adaptation conventions, not only embedded as free-form Markdown.

## 10. Decision 6: Feedback Becomes An Actionable Remediation Case

Each document-validation answer exposes exactly four concise feedback commands:

- Correct
- Distilled knowledge is wrong
- Citation does not support the answer
- Relevant source content was missed

Optional fifth state:

- Question is outside this document

Persist feedback and remediation handoff state in one small additive `document_distillation_remediation_cases` table. Do not create a generic ticketing system and do not execute knowledge repair in this phase.

Minimum identity and audit fields:

- feedback ID
- chat session/message ID
- run ID and collection ID
- question hash
- answer status
- cited item IDs
- cited raw block IDs
- feedback type and note
- user and timestamp
- affected item IDs and source-ref hashes
- target structure-node and structural-block IDs
- original answer/citation metadata hashes
- triage type and confidence
- remediation status and selected action
- resolver, disposition note, and timestamps

State machine:

```text
reported
  -> triaged
  -> deferred_for_repair
```

Allowed alternatives are `dismissed` and `blocked`. Every transition is explicit and audited. `deferred_for_repair` means the defect has enough exact context for a later repair implementation; it does not mean a repair was generated or applied.

The distillation workbench shows unresolved feedback for the current run:

- incorrect/citation feedback links to the affected candidate item;
- omission feedback links to the raw structural block and creates a review task;
- feedback does not automatically mutate a decision, restage knowledge, or rerun distillation.
- no strong repair-model or independent repair-reviewer call is made in this phase;
- no approved item is suspended merely because a doctor submitted feedback.

### 10.1 Context captured for future repair

The case must capture enough deterministic context so a later repair implementation does not make the human rediscover the source:

- Bind the feedback to the exact run, collection, question, answer, item, source ref, structure node, and structural block.
- Recompute hashes and detect drift.
- Search and rank candidate source blocks inside the bound document.
- Exclude bibliography, author, metadata, raw page-parent, outside-scope, and unauthorized blocks.
- Preserve the immutable base run and full audit trail.

### 10.2 Deterministic triage before repair

The program first separates five failure classes:

1. `missing_knowledge`
2. `knowledge_claim_incorrect`
3. `citation_mismatch`
4. `source_structure_error`
5. `answer_synthesis_error`

The feedback type supplies the initial class, but deterministic facts must be attached:

- whether approved knowledge retrieval found an item;
- whether original-block retrieval found relevant blocks;
- whether cited quote hashes are valid;
- whether the cited block supports the same document/scope/version;
- whether the source structure is marked ambiguous or derived from OCR;
- whether the answer introduced claims absent from the retrieved knowledge.

The reviewer sees the feedback, evidence, and confidence, then confirms, dismisses, or blocks the class. There is no repair-generation action in this phase.

## 11. Deferred Repair Execution Contract (Not Implemented In This Phase)

The following subsections preserve the agreed future repair semantics so captured cases remain useful, but none of their model calls, amendment writes, supersession, citation replacement, page-level reparse, or regression replay is part of T0-T8 or the current exit criteria. A later plan must choose only the repair classes justified by real cases captured in this phase.

The base scope-driven run and its aggregate artifacts remain immutable. Every content repair creates an amendment associated with a remediation case.

Minimum amendment identity:

```json
{
  "artifact_mode": "document_distillation_remediation_v1",
  "remediation_case_id": "...",
  "parent_run_id": "scope-full-anti-seizure-adr-20260711-r7",
  "source_manifest_id": "...",
  "scope_hash": "...",
  "target_structure_node_ids": [],
  "target_structural_block_ids": [],
  "repair_model_id": "...",
  "independent_reviewer_model_id": "..."
}
```

The effective knowledge view is versioned composition, not mutation of the old run:

```text
base approved knowledge
  + approved amendment items
  - superseded or suspended old items
```

Current-phase persistence is deliberately small and expand-only:

- add nullable `chat_sessions.document_context_json` for the immutable document-bound Chat context;
- add `document_distillation_remediation_cases` for feedback, deterministic triage context, affected entities, and disposition;
- do not add a second knowledge table, second Chat table, generic workflow schema, or rule projection table.

`knowledge_items.supersedes_item_id`, amendment artifacts, repair-model receipts, and replacement-lineage constraints are deferred with repair execution. They must not be added speculatively in this phase.

All DDL follows the existing expand-only and idempotent `init_pg_tables()` pattern. Existing inserts remain valid because every new column is nullable or has a compatibility-safe default.

### 11.1 Missing knowledge

For `missing_knowledge`:

1. Reuse raw-block retrieval matches from the Chat answer.
2. Let the program expand only to the enclosing in-scope structure node and safe adjacent continuation blocks.
3. Build a targeted packet containing the doctor question, selected blocks, existing items in that node, and an explicit anti-duplication instruction.
4. Invoke the strong repair model only on those nodes.
5. Parse and validate proposed items using the existing scope-driven item/evidence contracts.
6. Run the independent reviewer model against the proposal and existing items.
7. Present the proposed items, exact source quotes, duplicate analysis, and reviewer suggestion to the human.
8. Only human-accepted proposals may follow the normal accepted-subset staging and DB approval path.

No whole-document parsing or redistillation occurs. If the target nodes cannot be determined safely, the case becomes `blocked` rather than widening silently to the full document.

The original structural coverage ledger remains an audit of the original run. A separate remediation ledger records targeted nodes, calls, proposals, decisions, and effective added items; it must not rewrite history to pretend the base run originally contained the missing knowledge.

### 11.2 Incorrect distilled claim

For `knowledge_claim_incorrect`:

1. The program loads the current item, all approved capsules, source blocks, and feedback context.
2. The repair model proposes a corrected claim and a field-level before/after diff.
3. The independent reviewer model checks whether the correction remains within source scope and whether it duplicates or contradicts another approved item.
4. After an authorized human confirms the defect, the old DB item is immediately marked `review_status=needs_revision`, `stale=true`, and excluded from Chat.
5. The corrected candidate carries `supersedes_item_id=<old_item_id>` and receives a new item/version identity; the old row is never overwritten or deleted.
6. Human review, staging, and DB approval are repeated before the replacement becomes consumable.

Historic Chat answers keep their original item/version references and show that the cited knowledge was later superseded or suspended.

### 11.3 Citation mismatch

For `citation_mismatch`:

1. The program validates the current claim and citation, then searches only the same authorized document/scope for candidate supporting blocks.
2. The repair model ranks at most three exact candidate passages and explains the support relationship.
3. The UI shows old citation, proposed citations, page/section locator, and raw-text context.
4. The human selects a candidate passage or rejects all candidates.
5. The program runs the existing exact normalized-span match, maps the unique match back to raw offsets, copies the original raw substring, and computes `quote_hash`; the user and model never hand-author the hash.
6. A new evidence capsule and new item version are created. Even when `claim_text` is unchanged, changed evidence invalidates the old approval.
7. The replacement repeats human review and DB approval before consumption.

If no exact supporting passage exists, the system must reclassify the case as `knowledge_claim_incorrect` or `blocked`; it must not search broadly for a convenient quote to preserve the old claim.

### 11.4 Source parsing or structure error

For `source_structure_error`:

1. Identify the affected page IDs, raw page blocks, structural blocks, and dependent items.
2. Retry only the affected pages using the already authorized parse strategy, or capture an explicit human structure correction when deterministic boundaries remain ambiguous.
3. Produce a new structure-map amendment and list every changed block hash.
4. Mark all dependent staged/approved items `needs_revision + stale` before they can be used again.
5. Redistill only the changed structure nodes and their safe continuation children.
6. Review and approve replacement items normally.

The implementation must not silently widen a page-level correction into a whole-document reparse. If dependency boundaries cannot be established, stop the case as `blocked` and state that a new full document version is required.

### 11.5 Answer synthesis error

For `answer_synthesis_error`:

- Do not mutate distilled knowledge or evidence.
- Store the question, retrieved approved items, model answer, expected correction, and citation validation result as a regression case.
- Add a deterministic replay command/test for the document-grounded answer service.
- Repair prompt, structured generation, or post-validation logic and replay the case.
- Mark the remediation resolved only after the corrected answer passes citation and answer-status gates.

### 11.6 Human confirmation remains the publication boundary

The UI may provide a fast-review queue when:

- repair and reviewer models agree;
- exact quote and hash checks pass;
- no duplicate or contradiction is found;
- no approved item must be suspended.

This reduces review effort but does not auto-approve. Conflicts, ambiguous spans, OCR-derived evidence, or proposed suspension always enter focused human review.

## 12. Security, Licensing, And Redaction

- Chat access follows normal authenticated session ownership.
- Admin-only run artifacts and pending candidates are never exposed to unauthorized members.
- Formal answer retrieval uses DB-approved knowledge only.
- Raw source excerpts are returned only to users authorized for the source document.
- `local_only` source material remains local and is never copied into committed reports.
- API responses must not expose run directories, absolute paths, provider secrets, raw model receipts, or descriptive source text outside authorized answer/evidence payloads.
- Logs and committed closeouts contain IDs, hashes, counts, and status only; no source quote, claim excerpt, descriptive section title, absolute path, or API base.
- Chat context cannot be changed by editing query parameters after session creation.

## 13. API Surface

Prefer additive endpoints and existing envelopes.

### Distillation review

```text
GET   /api/v1/document-distillation/runs/{run_id}/review-progress
PATCH /api/v1/document-distillation/runs/{run_id}/content-decisions
POST  /api/v1/document-distillation/runs/{run_id}/sync-accepted-staging
POST  /api/v1/document-distillation/runs/{run_id}/chat-session
GET   /api/v1/document-distillation/runs/{run_id}/chat-feedback
GET   /api/v1/document-distillation/runs/{run_id}/remediation-cases
PATCH /api/v1/document-distillation/runs/{run_id}/remediation-cases/{case_id}
```

The current complete-decision endpoint may remain as a compatibility wrapper, but routine UI behavior uses incremental save.

### Chat

Use existing session and message endpoints. The server detects immutable `document_context_json` and routes the turn through the dedicated document-grounded answer service.

Add:

```text
POST /api/v1/chat/sessions/{session_id}/messages/{message_id}/document-feedback
```

Do not add a second Chat message endpoint.

The remediation PATCH only confirms/dismisses/blocks the captured triage and adds a disposition note. It does not invoke a model, mutate knowledge, write an amendment, or reparse source pages.

## 14. UI Scope

### 14.1 UX principles

The UI must reduce cognitive load rather than expose backend state directly.

- Use progressive disclosure: show the current task first and technical audit detail only on demand.
- Preserve one clear primary command per workflow state.
- Use familiar compact controls: segmented status filters, checkboxes for selection, menus for issue types, icon buttons with tooltips for secondary utilities, and text buttons only for clear commands.
- Never ask the user to type `run_id`, `collection_id`, item hashes, decision-pack JSON, filesystem paths, or model-provider credentials.
- Keep the existing operational density. Do not add a hero, marketing copy, oversized pill buttons, nested cards, or duplicate save/action clusters.
- Persist context across refresh: selected item, filters, group expansion, review progress, and remediation case.
- Every asynchronous action has visible pending, success, and recoverable error states; no optimistic state may remain after a failed backend write.
- Keyboard focus, labels, contrast, responsive layout, and screen-reader names must remain usable on laptop and wide desktop. Mobile may stack panes but cannot hide review decisions or evidence state.

### 14.2 Role-based experience

#### Doctor/member

- Can open a document-bound Chat session authorized for that source.
- Can ask questions, inspect citations, and submit answer feedback.
- Cannot see pending candidates, repair-model drafts, run paths, audit receipts, staging controls, or approval controls.

#### Knowledge reviewer/admin

- Can review candidates incrementally, sync accepted items, approve a checked subset for Q&A, and process remediation cases.
- Sees model suggestions as suggestions, never as applied decisions.
- Must explicitly confirm suspension, replacement, approval, and reactivation.

### 14.3 Distillation workbench layout

Reuse `/document-distillation`; do not create separate pages for every state.

#### Header and workflow strip

- Keep the compact `Upload -> Preflight -> Scope -> Distill -> Content review -> Staging -> Approval` strip.
- Show document title, scope, overall candidate counts, and current state.
- Keep run/collection IDs in an expandable audit detail, not in the primary UI.

#### Candidate review workspace

Use a stable master-detail layout:

- left: grouped candidate list with clinical-question/recommendation headings, status dots, and compact filters;
- center/right: selected claim, structured fields, exact source evidence, page/section locator, and PDF spot-check control;
- sticky progress summary: decided, accepted, revise, reject, pending;
- decision control: compact `Accept / Revise / Reject` segmented action plus note;
- save indicator: `Saving`, `Saved`, or `Retry`;
- navigation: previous, next, and next unresolved.

Do not render 302 independent action rows at once. Virtualize or paginate the list if necessary while preserving grouping and saved state.

#### Staging and approval

After at least one accepted item exists, show one secondary command `Sync accepted to staging`. It opens a concise confirmation sheet with included/skipped counts and reasons, supports dry-run first, and never implies that staging equals approval.

After staging, authorized reviewers see a separate `Approve for document Q&A` workspace:

- default filter: staged and pending items from this document;
- item rows show claim, source locator, content-review result, evidence status, and `support-only` badge;
- selection uses checkboxes and a restrained batch command;
- confirmation sheet states selected count, zero hard-finding capability, and approval consequences;
- apply is explicit and reports approved, blocked, and unchanged items separately;
- the UI internally supplies drift guards and never exposes decision-pack JSON.

`Verify in Chat` appears only after the backend confirms at least one consumable DB-approved item. It is the single next-step primary action for that state.

### 14.4 Document-bound Chat

Reuse `/chat/{session_id}` and the existing Chat view.

#### Context strip

Show one compact, persistent strip above the conversation:

```text
Validating: Anti-seizure medication adverse reaction management guideline (2023)
Approved knowledge 5 | Reviewed candidates 14/302 | Full scope
```

The title is the document identity. Technical IDs remain in optional audit detail. The context cannot be switched inside the session; asking another document starts another session.

#### Answer presentation

- Render the answer as normal readable Chat text.
- Use numbered inline citations; selecting one opens an evidence drawer with the approved knowledge item, exact quote, page/section locator, and review status.
- Show `covered`, `possible gap`, or `not found in document` as a small status line, not a large banner unless the answer is blocked.
- `possible_distillation_gap` must clearly state that raw source text was found but no approved distilled knowledge supports a normal answer.
- Never display pending candidate text as if it were approved. Admin-only audit detail may say a related pending candidate exists without using it in the answer.

#### Feedback interaction

Avoid five adjacent feedback buttons. Use:

- one familiar `Correct` icon/action;
- one `Report issue` menu containing `Knowledge is wrong`, `Citation mismatch`, `Content was missed`, `Answer synthesis issue`, and `Outside this document`;
- a short optional note field only after an issue type is selected.

Submission confirms that feedback was recorded and that knowledge will not be changed automatically.

### 14.5 Remediation case queue

Keep remediation inside the distillation workbench as a second tab/view, not a generic ticketing product.

- compact tabs/counts for missing knowledge, incorrect claim, citation mismatch, structure error, and answer synthesis error;
- filters for disposition, source question, and affected item;
- each row shows the doctor question summary, affected knowledge/source, state, and age;
- selecting a row opens the case without navigating away from the document.

#### Case detail

Use a compact master-detail view with:

1. Report and deterministic program findings.
2. Original item/answer/source evidence.
3. Captured target structure/block IDs and hash/provenance status.
4. Reviewer disposition: confirm for later repair, dismiss, or block, with a note.

The UI explicitly states `Repair execution is not part of this release`. It contains no repair-model action, citation replacement, page retry, knowledge suspension, staging, approval, or reactivation control. This keeps captured defects actionable without pretending the five repair systems already exist.

### 14.6 UI red lines

- No raw JSON editors for routine operation.
- No large cluster of Download, Save, Show Result, Import, Approve, and Chat buttons.
- No automatic accept/approve based on model agreement.
- No silent navigation from review to Chat before DB approval.
- No modal that contains the entire 302-item review workflow.
- No source quotes in committed UI snapshots or closeout artifacts.

## 15. Implementation Tasks

### T0 - Baseline and fixtures

- Record current `origin/main`, DB counts, and the reviewed anti-seizure run.
- Preserve the existing run as local-only input.
- Build small deterministic test fixtures covering accepted, pending, revise, reject, stale, bad hash, bibliography block, and raw-source gap cases.

### T1 - Incremental decision service and API

- Version the decision artifact.
- Implement hash-guarded partial upsert and legacy read compatibility.
- Add review-progress summary.
- Keep partial saves in `awaiting_human_review`; do not transition to `validating` until explicit complete validation.
- Keep full-run validation strict.

### T2 - Review UI progress persistence

- Load saved decisions.
- Save each decision immediately and notes on debounce/blur without requiring completion.
- Add explicit saving/saved/retry feedback and preserve item/scroll/filter state.
- Group candidates and show progress counts with next-unresolved navigation.
- Preserve existing evidence detail and PDF spot check.
- Keep exactly one stage-level primary action and no bulk accept-all.

### T3 - Accepted-subset staging sync

- Implement a dedicated scope-driven accepted-subset path gated by `coverage.review_ready`, not the current whole-run `go_qualified` importer entry.
- Reuse existing item/capsule mapping and provenance validators through lower-level helpers without changing legacy importer behavior.
- Add dry-run and explicit apply.
- Import only accepted items as DB `pending + support_only`.
- Treat scope-driven `revise` as skipped, never as a pending staged item.
- Implement accepted-to-revise/reject downgrade as net-new, atomic, idempotent logic in the same transaction as accepted upserts.
- Prove zero rule, skill, hard-finding, and retrieval-index writes.

### T4 - Pilot DB approval

- Export the existing DB review pack for a genuinely checked subset.
- Add the in-product `Approve for document Q&A` selection, dry-run, confirmation, and apply flow.
- Construct decision packs and drift guards server-side; expose no collection ID or raw JSON to the reviewer.
- Apply explicit approval only to the selected checked subset.
- Keep all other items pending or absent from staging.
- Record that this is engineering/content validation, not clinical sign-off.

### T5 - Document-bound Chat session

- Add the nullable session context and expand-only DDL.
- Add server-created `Verify in Chat` session endpoint.
- Add the workbench command and Chat context strip.
- Enforce ownership, run/collection relationship, and immutable context.
- Make the command available only after the reviewed-consumption gate returns at least one item.
- Insert the document-context turn branch before the global default-agent branch and generic tool loop; prove it never calls `_handle_default_agent_turn` or `_active_chat_tools`.

### T6 - Dual retrieval and grounded answer service

- Reuse approved source-grounding candidates.
- Add run-scoped structural-block retrieval.
- Implement the three answer states.
- Implement structured generation and citation post-validation.
- Integrate with the existing message stream and evidence metadata.

### T7 - Feedback loop

- Persist answer feedback directly as remediation cases with exact run/item/source/block/hash context.
- Add one `Correct` action and one compact issue menu instead of a button row.
- Surface unresolved cases in the distillation workbench and allow confirm-for-later-repair, dismiss, or block dispositions.
- Do not auto-mutate review decisions.

### T8 - End-to-end pilot

Using the anti-seizure guideline:

1. save a partial human decision set;
2. stage only accepted items;
3. approve a small checked subset in DB;
4. open `Verify in Chat`;
5. ask at least three covered questions;
6. ask at least two questions where raw text is relevant but approved knowledge is absent;
7. ask one out-of-document question;
8. submit each major feedback type;
9. verify every feedback type creates a correctly bound remediation case;
10. confirm, dismiss, and block sample cases without mutating knowledge or invoking a repair model;
11. verify pending/rejected/stale/bad-hash items never support a formal answer.

### T9 - Closeout

Produce a redacted JSON and Markdown closeout containing:

- candidate/decision/staging/approval counts;
- Chat question counts by answer status;
- citation validation counts;
- possible-gap counts;
- feedback counts;
- remediation-case counts by type and disposition;
- repair-model, amendment, supersession, citation-replacement, page-reparse, and answer-replay counts, all of which must remain zero in this phase;
- DB side-effect counts;
- explicit does-not-prove statements;
- no source text, claim excerpts, descriptive section titles, absolute paths, API bases, or secrets.

## 16. Test Gates

### Backend unit and integration tests

Must prove:

- partial decisions persist and merge without deleting prior decisions;
- accept without PDF spot check fails;
- stale item/source/scope hashes fail before write;
- full-run validation remains incomplete until every item is decided;
- accepted-subset sync imports only accepted items;
- revise/reject/pending never enter the consumable set;
- changing a staged accepted item to revise/reject removes it from consumption fail-closed;
- staging is idempotent and preserves explicit DB review state;
- no rule assets, rule collections, skill bindings, hard findings, or retrieval-index writes occur;
- Chat session context cannot be forged or changed;
- unauthorized users cannot access the run, raw blocks, or Chat session;
- approved candidate retrieval excludes pending/rejected/stale/bad-hash/unapproved-capsule items;
- bibliography and raw page-parent blocks never appear as evidence;
- covered answers cite only approved items and validated original quotes;
- raw-only matches produce `possible_distillation_gap`, not a normal approved answer;
- no-evidence questions produce `not_found_in_document`;
- support-only knowledge cannot emit hard findings or patient-specific directives;
- feedback persists and does not mutate knowledge automatically;
- feedback creates a remediation case bound to the exact run/question/answer/item/source/block hashes;
- remediation-case confirm/dismiss/block transitions invoke no model, amendment, source reparse, knowledge mutation, staging, approval, or reactivation;
- document-bound sessions return through the dedicated branch before `_handle_default_agent_turn` and generic `_active_chat_tools` execution;
- the dedicated staging path gates on `coverage.review_ready`, not whole-run `go_qualified`, while complete validation still requires all decisions;
- scope-driven `revise` decisions never enter staging;
- accept-to-revise/reject downgrade and accepted upserts commit atomically and remain idempotent;
- transaction rollback leaves no partial rows.

### Frontend tests

Must prove:

- saved decisions reload after refresh;
- the UI does not require 302 decisions before saving progress;
- individual decision save shows saving/saved/error states and failed writes remain retryable;
- current item, grouping, filters, and next-unresolved navigation survive refresh;
- review progress counts are correct;
- only one primary review action is visible;
- no bulk accept-all or oversized action cluster is rendered;
- staging dry-run separates included/skipped counts and does not imply approval;
- approval UI accepts a selected checked subset, hides decision-pack JSON/technical IDs, and reports blocked items;
- `Verify in Chat` is unavailable before at least one DB-approved consumable item exists;
- Chat displays the bound document context;
- possible-gap output cannot be styled as a normal supported answer;
- citations expose locator/evidence details without exposing filesystem paths;
- Chat uses one correct action plus one issue menu rather than five primary buttons;
- feedback actions submit the correct type and confirm that no automatic mutation occurred;
- remediation queue exposes the five defect classes, captured source context, and confirm/dismiss/block disposition only;
- no repair-model, citation-replacement, page-retry, supersession, staging, or approval control is rendered from a remediation case;
- doctor/member views cannot render pending candidates, remediation drafts, staging, or approval controls;
- laptop and mobile-width layouts keep evidence and decision status reachable without overlap;
- no Run ID or collection ID is required from the doctor.

### Visual and interaction acceptance

Use Playwright against the running local stack with authenticated reviewer/admin fixtures. Capture and inspect at least:

- workbench candidate review at 1440x900 and 1280x800;
- approval confirmation at 1280x800;
- document-bound Chat with covered, possible-gap, and citation drawer states at 1440x900;
- remediation queue and captured-case detail at 1440x900;
- stacked review and Chat layouts at 390x844.

The visual gate fails if:

- controls or text overlap;
- the current primary action is ambiguous or more than one element is marked primary;
- routine operation requires horizontal page scrolling;
- decision/evidence state is hidden below unrelated decoration;
- technical IDs dominate the first viewport;
- feedback, staging, approval, and Chat commands appear as one undifferentiated button row;
- mobile stacking separates a decision from the evidence it governs without a clear return path.

### Required regression suites

At minimum run:

```bash
PYTHONPATH=backend backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_distillation_pipeline \
  backend.tests.unit.test_document_distillation_scope_coverage \
  backend.tests.unit.test_document_distillation_api \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_approved_source_grounding \
  -v

cd frontend
./node_modules/.bin/tsx src/lib/document-distillation-workbench.test.ts
./node_modules/.bin/tsx src/lib/document-distillation-scope.test.ts
./node_modules/.bin/tsc --noEmit
npm run build
```

Add focused tests for partial review, dedicated Chat routing, document context, grounded answers, raw-gap detection, feedback capture, and remediation-case disposition.

## 17. Stop Conditions

Stop implementation and return to review if any of the following becomes necessary:

- using pending or unreviewed knowledge to make the Chat demo work;
- treating raw-block retrieval as approved knowledge;
- weakening `build_approved_source_grounding_candidates(...)`;
- silently marking all 302 items reviewed;
- publishing a rule or enabling a hard finding;
- introducing a second Chat/session stack;
- requiring arbitrary filesystem paths from the browser;
- exposing local-only source text in committed artifacts;
- invoking a repair model, writing an amendment, superseding knowledge, replacing a citation, replaying answer regression, or reparsing source pages from a remediation case in this phase;
- changing the distillation prompt to hide an answer-quality problem before the feedback is measured;
- expanding into multi-document retrieval, bulk orchestration, or a broad governance platform.

## 18. Exit Criteria

The phase is complete only when all are true:

1. A reviewer can save a partial decision set and resume later.
2. Decisions persist incrementally with visible save/error state, and the platform reports partial progress honestly without claiming all candidates were reviewed.
3. Only human-accepted items can be synchronized to staging.
4. An authorized reviewer can approve a selected staging subset for document Q&A entirely through the UI without decision-pack JSON or technical IDs.
5. Only explicitly DB-approved, non-stale, evidence-complete items can support a formal Chat answer.
6. The workbench can open a document-bound Chat without asking the user for technical IDs.
7. Chat answers are scoped to one distilled document and include validated original-document citations.
8. Raw-source-only evidence produces a possible-distillation-gap result rather than an unsupported normal answer.
9. Chat uses a compact context/citation/feedback interaction without a button wall, and doctors cannot see admin-only review state.
10. Every feedback type creates a remediation case bound to the correct run and evidence/item/block context.
11. A reviewer can confirm for later repair, dismiss, or block a case without triggering any repair or knowledge mutation.
12. Pending, revise, reject, stale, bad-hash, bibliography, and unapproved-capsule paths all fail closed.
13. No repair model, amendment, supersession, citation replacement, page-level reparse, answer replay, rule, skill, hard finding, or global retrieval-index write occurs.
14. The real anti-seizure pilot passes with a genuinely reviewed small subset and captured sample defect cases.
15. The closeout states that the pilot validates one document, gap detection is heuristic, repair execution is deferred, and clinical sign-off/cross-document generality are not proven.

## 19. What Comes After This Phase

Do not pre-plan many small phases. After this closure, choose the next investment from measured evidence:

- If answers are correct but important information is repeatedly missing: improve distillation coverage/prompting based on recorded gap feedback.
- If one-document behavior is good: run a broader non-PPI document-family pilot.
- If ingestion errors dominate: run the real PDF/table ingestion-quality spike.
- If doctor usage is strong: add the formal document-library `Ask this document` entry and later topic/multi-document context.

No next phase should be opened merely because another feature can be imagined.
