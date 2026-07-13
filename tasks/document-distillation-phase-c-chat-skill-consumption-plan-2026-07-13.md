# Phase C: Distilled Knowledge Consumption in Chat and Skill

## 0. Goal

Complete the MVP mainline:

> upload document -> distill -> review -> activate a version -> use it in Chat and Skill -> return source-grounded citations -> report and repair errors.

Phase C is the final planned feature phase for this MVP. It does not reopen retrieval research or document parsing.

## 1. Verified Baseline

Already built and reused:

- Chat can select a current distilled document, pins its exact version, answers from approved knowledge, displays citations, and captures remediation feedback.
- Phase B provides document/version lifecycle, current-version activation, superseded-session blocking, and version-bound repair.
- Skills already bind searchable `kb_documents` through the existing resource UI.
- Skill runtimes already consume those bindings through `search_skill_kb` and `pre_retrieve_kb`, with evidence-token and citation behavior.

The remaining mainline gap is narrow: an approved distilled document version is not yet publishable as a normal searchable KB document that an existing Skill can bind.

## 2. Chosen Design

Project each current distilled document version into the existing KB contract:

- one deterministic `kb_documents` row per `distilled_document_versions.version_id`;
- one deterministic KB/retrieval chunk per approved item and verified source reference;
- `source_channel = "distillation"` and `version_label` identify the projection;
- existing `skill_kb_bindings`, Skill resource UI, `search_skill_kb`, `pre_retrieve_kb`, retrieval stack, evidence tokens, Skill reasoning, and prompts remain unchanged.

Chat continues to read the approved collection directly. Skill reads the deterministic KB projection. Both are bound to the same immutable document version and the same approved evidence; neither can consume pending, rejected, stale, or raw-only content.

No new database table or parallel Skill retrieval engine is introduced.

## 3. Safety Contract

1. Only a `current` distilled version may be projected.
2. Every projected item must pass the existing approved source-grounding consumption gate.
3. Every projected chunk must retain deterministic item identity, document title, version, page/locator, quote hash, and approved claim/evidence text. Version and item identity are verified in the binding/data layer through deterministic `doc_id` and `chunk_id`; the existing Skill tool continues to expose title, page, content, and evidence token.
4. Raw structural blocks and unapproved capsules never enter the Skill KB projection.
5. Projection is deterministic and idempotent. Same version and content produce the same document/chunk IDs.
6. Content/hash drift for the same version fails closed; it never overwrites a searchable projection silently.
7. Projection/index failure leaves both the KB document and retrieval rows non-searchable and records a bounded error; partial rows are cleaned or remain unreachable.
8. When a version becomes superseded or archived, both `kb_documents.is_searchable` and its `retrieval_chunks.is_searchable` rows become false. Existing Skill bindings do not switch versions automatically.
9. Re-enabling a rolled-back version requires that exact version's projection to be complete and hash-valid.
10. Skill findings still obey the existing invariant: a non-`insufficient_info` finding without evidence is blocked.

## 4. Work

### T0. Projection contract and deterministic identity

- Define deterministic projected `doc_id` from `version_id`.
- Define deterministic chunk identity from `version_id + item_id + source_ref identity`.
- Extend `_replace_kb_chunk_rows(...)` to honor an explicitly supplied deterministic `chunk_id`, while preserving its existing index-based fallback for legacy callers.
- Use `distilled_document_versions.collection_content_hash` as the immutable source-content drift guard. Compute a projection hash from the ordered approved item/source-ref payload for reports and idempotency comparison; do not add a column.
- Add unit tests for stable IDs, idempotency, drift rejection, and exclusion of non-consumable items.

### T1. Projection service and admin action

- Add a service that reads the current version's collection and builds approved evidence chunks without reparsing the PDF.
- Reuse `_replace_kb_chunk_rows(..., skip_remote_index=True)` for `kb_chunks`, then call `upsert_retrieval_chunks(..., raise_on_error=True)` for PG FTS only.
- Do not call `_index_document_chunks(...)` because it reparses a source file. Do not call `index_kb_chunks(...)` because Phase C does not write Qdrant vectors.
- Mark `index_status=success` and `is_searchable=true` only after the expected PG FTS row count is written. On failure, set both false/failed, store a bounded `last_index_error_text`, and remove or disable partial retrieval rows.
- Add one admin endpoint/action: `Publish current version to Skill KB`.
- Default to dry-run; explicit apply performs the projection.
- Return counts and hashes only in committed reports; do not commit source excerpts.

### T2. Version lifecycle integration

- Mark both the old projected KB document and its PG `retrieval_chunks` rows non-searchable when that version is superseded or archived.
- Never auto-rebind a Skill to a newer document version.
- On rollback, validate and re-enable only the exact restored version projection.
- Keep lifecycle DB changes transactional; PG FTS failure must not advertise a searchable document.

### T3. Reuse existing Skill binding and runtime

- Make successfully projected documents visible in the existing Skill reference-document picker, with a small `蒸馏版本` and version badge.
- Bind/unbind through the existing `skill_kb_bindings` APIs.
- Do not add or change a Skill tool. Existing `search_skill_kb` and `pre_retrieve_kb` retrieve the projection through the normal KB binding path.
- Confirm existing title/page output, evidence-token minting, and report citations work without special-case prompt instructions or changes to Skill reasoning.

### T4. Minimal UI completion

- Add one compact `发布到技能知识库` action to the existing document-distillation/version surface.
- Show only projection state: not published, publishing, searchable, failed, or superseded.
- Reuse the existing Skill resource panel for selection; do not create a new page or button wall.
- Chat UI remains unchanged except for fixes required by the end-to-end test.

### T5. One real end-to-end acceptance

Using the existing non-PPI anti-seizure document:

1. confirm its current version and approved knowledge;
2. dry-run, then apply the Skill KB projection;
3. bind the projected version to a test Skill through the normal binding path;
4. run the Skill and verify its result includes the expected document title, page locator, and evidence token; separately verify the bound `doc_id -> version_id` and projected `chunk_id -> item/source_ref` mappings at the binding/data layer;
5. verify a resulting non-insufficient finding cannot survive without that evidence;
6. ask the same source question in document Chat and verify its citation resolves to the same document version;
7. supersede the document version and verify both the normal readable-doc resolver and a runtime path supplied with explicit `bound_doc_ids` reject the old projection and never switch to the new version;
8. verify remediation feedback and repair behavior remain unchanged.

The acceptance report must be source-safe and contain IDs, counts, statuses, and hashes only.

## 5. Tests

- Projection includes approved, support-only, non-stale, evidence-complete items only.
- Pending/rejected/stale items, unapproved capsules, bad quote hashes, and raw blocks are excluded.
- Same projection twice is idempotent; changed content for the same version fails closed.
- PG FTS failure leaves the document and retrieval rows non-searchable; Phase C writes no Qdrant vectors.
- Existing Skill binding APIs can bind the projected document without a new binding type.
- `search_skill_kb` and `pre_retrieve_kb` return projected evidence through their existing title/page/content contract.
- Existing evidence tokens bind the returned evidence content, while deterministic doc/chunk mappings prove version and item identity at the data layer.
- Superseded/archived projections are unreadable through both normal resolution and explicit `bound_doc_ids`, and are never auto-rebound.
- Chat document grounding, version pinning, citations, and remediation regressions stay green.
- No rule asset, rule collection, Skill logic, source JSON, or raw distillation artifact is modified.

## 6. Non-Goals

- No semantic-retrieval accuracy cycle or unseen holdout.
- No new embedding service, vector database, GraphRAG, or retrieval framework.
- No PDF/OCR/table parser work and no custom PDF engine.
- No multi-document synthesis or automatic cross-document reasoning.
- No automatic clinical approval, hard-finding promotion, or rule publication.
- No hospital deployment, bulk ingestion, or performance program.
- No new Chat page, Skill page, database table, or parallel evidence model.

Accuracy evaluation remains required before broader clinical or production claims, but it requires explicit user approval and is not a Phase C blocker.

## 7. Exit

Phase C is complete when one activated, approved non-PPI document version can be:

- used in Chat with evidence citations;
- explicitly bound to a Skill through the existing UI;
- retrieved by the existing Skill runtime with evidence tokens and source locators;
- invalidated fail-closed when its version is no longer current;
- reported for correction without automatic knowledge mutation.

After this exit, the document-distillation MVP is feature-complete for internal use. The next activity is user acceptance and targeted fixes, not another automatically created feature phase.
