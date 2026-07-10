# Document Distillation v3c: End-to-End Build Pipeline Plan

- Date: 2026-07-10
- Status: writing plan, ready for review
- Branch: `codex/document-distillation-v3c-plan`
- Mainline: document upload -> ingestion -> strong-model distillation -> independent content review -> knowledge staging
- Primary audience: build-phase administrators and pharmacy knowledge maintainers

## 0. Executive Decision

v3c is one consolidated implementation cycle. It joins the two remaining input-side gaps left by v3b-2:

1. real document ingestion quality; and
2. automatic strong-model invocation.

It must finish a usable build-phase journey:

```text
upload an authorized document
  -> parse with the existing document pipeline
  -> measure ingestion quality
  -> split into auditable distillation units
  -> invoke a configured strong model
  -> preserve raw provider output and call audit
  -> obtain independent review suggestions
  -> require human content decisions
  -> validate the evidence contract
  -> import accepted drafts into existing pending knowledge staging
```

This is not another PPI repair round. PPI may be used once as a smoke source, but the primary real pilot must be non-PPI.

### 0.1 Phase-collapse rule

This plan is implemented on one branch, with one implementation review and one closeout. Do not split it into `v3c-0`, `v3c-1`, and `v3c-2` merely because the task list has internal checkpoints.

Splitting is allowed only if a P0 proves that one of these load-bearing contracts is technically impossible with the current system:

- the chosen real document cannot produce reliable page/source anchors;
- the DB model registry cannot resolve a usable build-phase model;
- source clearance blocks every real non-PPI pilot document; or
- the document cannot fit inside the declared unit/token budget without a materially different architecture.

If one of those conditions occurs, stop and report it as a blocker. Do not create a cosmetic micro-phase that avoids the failed contract.

### 0.2 First review closure

The first development-plan review identified one P0 and four P1 contract gaps. This revision closes them explicitly:

- document-distillation registry resolution and audit persistence are fail closed; settings fallback is forbidden;
- per-unit raw/receipts remain provenance truth, while the Workbench gains an explicit derived multi-unit artifact mode;
- parser output is treated as flat page text, and table/semantic blocks are never claimed as parser-proven without separate evidence;
- `run_state.json` is progress only; same-host mutation safety uses an advisory file lock plus deterministic ARQ job IDs, with no multi-node claim;
- document-distillation LLM audit rows use the six-month admin/build retention bucket.

### 0.3 What v3c is not

v3c does not:

- publish `rule_assets` or hard validators;
- bind knowledge to hospital runtime skills;
- ask the hospital 7B/27B model to distill documents;
- build bulk processing for hundreds of documents;
- build a new PDF/OCR engine;
- replace PostgreSQL/Qdrant or the existing file service;
- auto-approve medical knowledge without human action;
- ingest patient records or PHI;
- claim clinical signoff.

## 1. User Journey

The build-phase user should experience the following flow on `/document-distillation`.

### Step 1: Upload

The user selects one authorized PDF, DOCX, MD, or TXT document and records:

- source title;
- source document type;
- source authority;
- source-clearance status;
- OCR transmission authorization when OCR is selected;
- model transmission authorization for the resolved provider;
- parse strategy for PDF input;
- distillation model route;
- review mode: human-only or second-model suggestion plus human decision.

The UI must not ask for API keys, provider URLs, filesystem paths, prompt hashes, or receipt hashes.

### Step 2: Preflight

Before any paid model call, the system shows:

- file hash and page count;
- parse source mix and failed-page count;
- distillation unit count;
- estimated input tokens;
- configured unit/token caps;
- resolved distillation model alias;
- resolved reviewer model alias when second-model review is enabled;
- any blocking source-clearance or ingestion-quality issue;
- the resolved OCR/model provider identities that would receive source content.

### Step 3: Automatic distillation

The user starts the run with one primary action. The server queues a build-phase job and reports stage progress. The worker, not the browser, performs parsing and model calls.

### Step 4: Content review

The user reviews structured candidate items in a dense review console. Each item shows:

- candidate type and subject;
- claim or condition;
- evidence locator;
- source quote in an explicitly protected review-only detail surface;
- ingestion warnings;
- model review suggestion, if enabled;
- final human action: accept, revise, or reject.

The second model may suggest a decision, but it cannot write the human decision and cannot approve a DB knowledge item.

### Step 5: Knowledge staging

After every candidate has a human content decision and the pack passes the existing quality gates, the user may dry-run and explicitly apply the import.

Imported rows remain:

- `review_status='pending'`;
- `max_execution_class='support_only'` in this phase;
- without runtime projection;
- without rule publication;
- without skill binding.

The existing DB governance review remains a separate step labelled **knowledge signoff**, not confused with the earlier **content review**.

## 2. Verified Current Code Baseline

| Capability | Current code | Current reality | v3c action |
|---|---|---|---|
| Admin Workbench | `backend/app/api/v1/document_distillation.py`, `frontend/src/app/(admin)/document-distillation/page.tsx` | Admin-only API/UI, one primary action, manual capture, dry-run defaults | Extend; do not replace |
| File upload | `backend/app/services/upload_service.py::save_uploaded_files` | Streaming upload, SHA-256, atomic rename, size checks, DB file record | Reuse for source upload |
| PDF routing | `backend/app/parsing/pdf_router.py::parse_pdf_routed` | Supports `fast`, `vlm_ocr`, `force_vlm_ocr`; all current paths expose flat page dictionaries with `page_no`, `text`, and `source`, not semantic/table blocks | Reuse at page/text level; do not overclaim structure |
| Long OCR worker pattern | `backend/app/kb_worker.py::KBWorkerSettings` | Separate ARQ queue, long timeout, DB/job status pattern | Reuse pattern, not queue |
| Model registry | `backend/app/services/llm_registry_service.py` | Provider/model/task routing and encrypted keys already exist | Add task routes only |
| Audited chat call | `backend/app/llm/registry_runtime.py::post_chat_completion` | Resolves provider, retries, records provider/model/token audit, but registry-true non-clinical resolution can currently fall back to settings and non-clinical audit write failures are not fatal | Refactor through a sibling receipt-returning entry and make document distillation fail closed |
| LLM audit schema | `backend/app/core/database_pg.py::llm_call_audit` | `source_kind` CHECK does not include document distillation | Expand CHECK safely |
| Workbench parsing | `backend/app/services/document_distillation_workbench.py` | Parses one captured raw file with one raw receipt and applies anti-fake-green gates | Keep legacy mode; add an explicit multi-unit validated-artifact mode |
| Staging import | `backend/app/services/knowledge_item_service.py::import_workbench_run_to_knowledge_staging` | Validated pack -> pending/support-only knowledge rows; currently derives collection identity from one raw-output hash | Reuse staging behavior but extend provenance loading for multi-unit output |
| Review apply | `apply_knowledge_item_review_decisions` | Drift-guarded DB governance decisions | Reuse for later knowledge signoff |

### 2.1 Gaps v3c must actually close

- No Workbench endpoint currently uploads a real document through the canonical file service.
- No service turns `ParseResult.pages` into a deterministic source packet and ingestion-quality report.
- No Workbench path invokes a configured model automatically.
- No document-distillation-specific ARQ worker or durable file-state progress exists.
- The current UI requires manual JSON and raw-output handling.
- The current reviewer flow does not provide a structured item-by-item content review surface.
- The audit source-kind contract cannot represent document distillation honestly.
- Registry-true document-distillation calls are not currently fail closed: route resolution can fall back to bootstrap settings and audit failures can be non-fatal.
- Existing Workbench validation/import expects one raw file and one receipt, while v3c produces multiple unit calls.
- Current parsers do not expose semantic blocks or reliable table structure beyond flat per-page text.

### 2.2 Why automation is justified now

The preceding distillation-0 runs already performed the required manual prototype step: externally captured model output and independent review were exercised on PPI and a non-PPI anti-seizure guideline. That evidence was enough to justify automating the mechanics, but not enough to claim broad document generality or raw-PDF ingestion quality. v3c automates the proven task shape while measuring those remaining gaps explicitly.

## 3. Architecture Decisions

### 3.1 Build-time and hospital-runtime boundary

Automatic distillation runs only in the build platform.

- Strong build model: parses narrative into candidate knowledge.
- Optional second build model: produces review suggestions only.
- Human build user: owns final content decisions and DB signoff.
- Hospital runtime model: consumes only approved published assets later; it does not upload, distill, classify, compile, or register new knowledge.

### 3.2 Canonical source storage

The uploaded source must be stored by `save_uploaded_files(...)` and referenced by `source_file_id`. The browser must never submit a server path.

The Workbench run directory remains an ignored, build-local state machine under:

```text
storage/document-distillation-workbench/<run_id>/
```

It may contain source packets, prompts, raw provider output, review files, and run state. It must remain ignored by Git even when source clearance is `cleared`.

No source binary or verbatim source text is committed by default. Committed closeout artifacts contain hashes, counts, model aliases, metrics, and non-verbatim notes only.

### 3.3 Source clearance

Every run manifest must include exactly one of:

- `cleared`: authorized for this build workflow;
- `local_only`: allowed to run locally, but source/raw artifacts cannot be committed or exported;
- `blocked`: no parsing or model call allowed.

PHI-bearing documents are forbidden in v3c regardless of clearance label.

Source clearance does not itself authorize sending document text or page images to an external service. The run manifest also records:

- `ocr_transmission_authorized`: required before `vlm_ocr` or `force_vlm_ocr` sends page content to the configured OCR service;
- `model_transmission_authorized`: explicit approval to send source units to the resolved distillation/reviewer provider identities.

The preflight must show the resolved OCR and model provider display names before the user gives this authorization. If the provider resolution changes after authorization, the authorization becomes stale and the run is blocked until reconfirmed.

### 3.4 No new run table

v3c uses the existing `files` table plus an atomic file-state machine in the ignored Workbench directory. It does not add a document-distillation run table.

The only required schema evolution is to allow `source_kind='document_distillation'` in `llm_call_audit` so model calls are not mislabelled as `review_run`, `general_run`, or `admin_test`.

The existing CHECK must be replaced idempotently in one transaction and covered by fresh-DB and rerun tests.

Document-distillation audit rows belong to the six-month admin/build retention bucket. `purge_llm_call_audit_retention(...)` must delete `document_distillation` rows together with `admin_test`, `sandbox`, and `unknown`, and its tests must cover both deletion after six months and retention before the boundary.

### 3.5 Dedicated worker queue

Do not place OCR plus multiple strong-model calls on the KB ingest queue or the clinical review queue.

Add a dedicated ARQ worker:

```text
queue: arq:document_distillation
worker: app.document_distillation_worker.DocumentDistillationWorkerSettings
default max_jobs: 1
job timeout: sufficient for one real guideline with OCR and segmented calls
```

Register it in the canonical local-stack start/status/stop scripts. The worker receives only `run_id`; it resolves all source/model configuration server-side.

### 3.6 State machine

`run_state.json` is written atomically and contains no source text:

```text
prepared
  -> queued
  -> parsing
  -> ingestion_gate
  -> unitizing
  -> distilling
  -> reviewer_suggestion | awaiting_human_review
  -> validating
  -> staging_ready

terminal: blocked | failed | completed
```

Required state fields:

- `schema_version`
- `run_id`
- `job_id`
- `attempt_no`
- `stage`
- `status`
- `completed_units`
- `total_units`
- `progress_percent`
- `stage_input_hash`
- `stage_output_hash`
- `error_code`
- `retryable`
- `created_at`
- `updated_at`

Status responses may expose these fields but never source text, prompt text, raw output, claims, quotes, reviewer notes, provider keys, or server paths.

`run_state.json` is a progress record, not a concurrency lock. v3c is a single-host build tool. It supports multiple readers, but only one mutating operator/job per `run_id` at a time.

### 3.7 Retry and idempotency

- Same source hash + parse strategy + prompt version + model IDs reuses completed deterministic stages.
- Every LLM unit has an immutable attempt directory and receipt.
- A retry starts at the first failed stage and does not overwrite a successful raw attempt.
- Changed source, parse strategy, prompt version, or selected model creates a new pipeline attempt.
- Mutating run operations hold an OS-level advisory lock on `<run_dir>/run.lock` while reading and writing state.
- Enqueue uses deterministic ARQ `_job_id = document-distillation:<run_id>:<attempt_no>`; the API checks ARQ job status and treats queued/deferred/in-progress as active.
- The worker verifies that its `job_id` and `attempt_no` still match `run_state.json` before every state transition.
- Status/start reconciliation checks ARQ for queued/running states; a missing terminal job becomes `orphaned_job`, clears the active marker under the file lock, and is retryable rather than remaining stuck.
- Atomic rename protects state-file integrity; the file lock plus deterministic ARQ ID protects same-host duplicate enqueue.
- v3c does not claim multi-node or non-shared-filesystem safety. That requires a DB-backed run record in v3e.
- v3c does not implement in-flight cancellation. The UI may show that cancellation is unavailable; it must not fake it.

## 4. Ingestion Contract

### 4.1 Supported source types

v3c supports one source document per run:

- PDF
- DOCX
- Markdown
- plain text

Other formats accepted by the general upload service are rejected by the distillation endpoint until separately validated.

### 4.2 Parse routing

- PDF uses `parse_pdf_routed(...)` with the selected, server-validated strategy.
- DOCX/MD/TXT use the existing non-PDF parser via the same router.
- Current DOCX/non-PDF parsing produces approximate block locators and may report a synthetic single page; v3c must not claim original-page fidelity for those formats.
- `force_vlm_ocr` fails closed if OCR is unavailable.
- A failed parse never falls through to model invocation.
- v3c does not index the source into KB/Qdrant as a side effect.

### 4.3 Source packet generation

Add a deterministic source-packet builder from `ParseResult.pages`.

The page object is the parser-owned source of truth. Current parsers expose flat page text, not semantic PDF blocks. The packet builder may deterministically split page text for prompt sizing, but it must label the result as heuristic segmentation rather than recovered document structure.

Each packet block must contain:

- source document ID and title;
- page number;
- deterministic paragraph/block ID;
- stable locator;
- `block_kind='text_segment'` by default;
- optional `block_kind='table_like_text_candidate'` only when a declared text pattern such as contiguous Markdown-table rows or tab-delimited rows is detected;
- `segmentation_method` and `structure_confidence`;
- exact normalized text;
- block hash.

The packet builder must preserve page boundaries. It must never invent missing text, headings, rows, table cells, or page numbers. It must not label headings/lists/tables as parser-proven structure because the parser does not provide that contract.

### 4.4 Distillation units

The complete packet is split into deterministic page-bound units:

- target: approximately 12,000 characters;
- hard maximum: 20,000 characters;
- do not split a contiguous text region already detected as a `table_like_text_candidate`; undetected flattened tables have no no-split guarantee;
- preserve all block IDs and page locators;
- deterministic `unit_id = sha256(source_file_sha256 + ordered_block_hashes + prompt_version)`.

Default pilot limits:

- maximum 32 units per run;
- maximum estimated 180,000 input tokens across distillation and reviewer-suggestion calls;
- maximum 2,500 output tokens per distillation unit.

The limits must be server settings with conservative defaults. Exceeding a hard limit returns `budget_limit_exceeded` before model invocation. v3c does not add a browser-side override that can bypass the server cap.

### 4.5 Ingestion quality report

`ingestion_quality_report.json` records:

- parse strategy and parse sources;
- total pages and OCR pages;
- failed/skipped pages;
- packet block count;
- page-anchor coverage;
- normalized packet-to-parse reconstruction rate;
- table-like text-candidate count and detection method;
- `table_structure_proven`, default false;
- representative hard-shape status;
- human PDF spot-check decisions;
- `raw_pdf_ingestion_proven`.

Deterministic gates before model invocation:

- `parse_status != failed`;
- packet block count > 0;
- page-anchor coverage = 1.0 for PDF;
- packet-to-parse reconstruction rate = 1.0;
- no packet block references a page absent from `ParseResult.pages`.

For a real-PDF evidence closeout, every accepted item in the pilot must have its final cited locator spot-checked against the original PDF. Any wrong page or wrong quote blocks the evidence claim for that item.

`raw_pdf_ingestion_proven=true` means page/quote fidelity was measured for the tested PDF. It does not imply table-structure fidelity. `table_structure_proven=true` requires separately spot-checking detected rows/cells against the PDF; otherwise the closeout must report it as false.

## 5. Model Invocation Contract

### 5.1 Model selection

Reuse the existing DB model registry and encrypted provider credentials.

Add task routes:

- `document_distillation_extract`
- `document_distillation_review`

The Workbench UI may select an enabled registry `model_id`, or use the configured task route. It must never accept a provider URL, API key, or arbitrary unregistered model name.

The server must resolve a submitted `model_id` through the registry to its actual provider/model identity. It must pass an explicit `source_context={source_kind: 'document_distillation', source_id: run_id, run_id, unit_id, stage}` to the audited call path instead of relying on `infer_source_context(...)`, which currently interprets a generic `run_id` as a clinical review run.

Preflight pins the registry config version, task-routing version, provider ID/fingerprint, model ID, and model name for each selected role (distiller and optional reviewer) for the whole attempt. Every unit uses its role's pinned target; task routing is not re-resolved per unit. v3c must either add `document_distillation` to the registry run-context/pinned-resolution path or provide an equivalent dedicated snapshot resolver. A mid-run registry change never silently switches models. The source-transmission authorization is bound to the pinned provider/model/config snapshots.

Automatic mode requires `MODEL_REGISTRY_ENABLED=true`. If the route/provider/key cannot be resolved, the run is blocked with a stable code before any raw artifact is labelled as a real automatic run.

This requires an explicit code change. Current registry-true non-clinical calls may fall back to bootstrap settings when provider/task resolution fails. v3c must add `document_distillation` to the fail-closed source-kind set in the registry resolver. For this source kind:

- provider/task/model resolution failure raises; it never falls back to `settings.llm_model_name`, `settings.llm_api_base`, or `settings.llm_api_key`;
- `target.resolved` is mandatory;
- every call attempt must write `llm_call_audit`;
- an audit write failure raises `AuditWriteFailed` and makes the unit fail;
- no response can be labelled `automatic_real_model_run=true` unless registry resolution and audit persistence both succeeded.

Use separate, semantically named source-kind sets/helpers so the strict policy cannot drift between `resolve_chat_completion_target(...)`, `record_llm_call_with_policy(...)`, and `record_chat_completion_attempt(...)`. At minimum, distinguish registry-resolution fail-closed kinds, audit-fatal kinds, and run-context-pinning kinds; do not replace every current `{"review_run", "qc_run"}` literal with one universal set. Updating only one of the two audit layers is insufficient because the outer attempt recorder currently has its own clinical-only exception policy.

The explicit-model override branch in `resolve_chat_completion_target(...)` has different semantics. A browser-selected `model_id` for `document_distillation` must continue through explicit registered-model resolution and then be pinned for the attempt; it must not be silently replaced by task-route resolution. Therefore `document_distillation` belongs in the fail-closed, audit-fatal, and chosen pinning policy sets, but it must remain allowed by the explicit-model override gate currently guarded near `registry_runtime.py:215`. Tests must prove that a submitted enabled `model_id` resolves to that model, remains pinned across all units, and is not ignored after the source-kind policy refactor.

Manual capture remains supported as an explicit fallback, but a manual run cannot be reported as automatic-model throughput proof.

### 5.2 Raw response before parsing

`post_chat_completion(...)` currently returns only provider data; its logical call ID, request hash, and resolved identity are internal local variables. Do not pretend an outer wrapper can recover them.

Refactor the shared internal call loop and add a sibling entry such as `post_chat_completion_with_receipt(...)`. The legacy `post_chat_completion(...)` keeps its existing return shape, while the new sibling returns provider data plus a typed call receipt containing:

- the untouched provider response;
- assistant content;
- logical call ID;
- request hash;
- resolved provider/model IDs and aliases;
- config/task-routing version;
- prompt/completion token usage;
- elapsed time and retry count.

Existing callers must remain unchanged.

The exact assistant content is written before parsing to:

```text
attempts/<attempt_no>/units/<unit_id>/raw_model_output.md
attempts/<attempt_no>/units/<unit_id>/model_receipt.json
```

`model_receipt.json` includes prompt hash, packet-unit hash, raw-output hash, capture time, and LLM audit identity. Hashes are computed by code from actual files; the model and browser never supply them.

Before a unit is marked complete, the pipeline must query `llm_call_audit` and verify that the receipt's logical call ID maps to at least one matching attempt row with:

- `source_kind='document_distillation'`;
- the current `run_id` and unit metadata;
- matching task name, provider ID, model ID, and request hash;
- a successful provider status for the final attempt.

Missing or mismatched audit rows produce `llm_audit_missing_or_mismatch` and block the run.

### 5.3 Prompt and output schema

Add a versioned prompt at:

```text
backend/app/llm/prompts/tasks/document_distillation_extract.md
```

The model returns candidate items only. Each candidate must include:

- candidate item type;
- subject fields;
- claim text;
- condition expression when applicable;
- required facts;
- proposed usage outlets;
- source block IDs;
- uncertainty/conflict flags;
- no final clinical approval field.

The parser resolves source block IDs back to server-owned source refs and recomputes quote hashes. It does not trust model-provided quote text, quote hash, page number, or document identity.

### 5.4 Multi-unit aggregation

Per-unit raw files and per-unit model receipts are the only raw-model provenance truth. v3c must not concatenate unit outputs and call the result a new raw model output.

Aggregation is deterministic first:

- exact stable-key duplicates are grouped;
- identical claims with different source refs are merged without losing refs;
- conflicting claims are retained and marked `conflict_pending`;
- no LLM may silently choose a winner;
- cross-unit provenance remains visible.

An optional synthesis pass may suggest duplicate groups, but it cannot delete or merge items without human confirmation.

The pipeline writes these derived artifacts:

```text
aggregate_artifact.json
aggregate_receipt.json
knowledge_item_drafts.json
evidence_capsule_drafts.json
usage_routing_report.json
reviewer_pack.json
```

`aggregate_receipt.json` is explicitly labelled `artifact_kind='derived_multi_unit_aggregate'`. It contains the ordered unit IDs, raw-output hashes, model-receipt hashes, and:

```text
distillation_output_hash = sha256(canonical_json(sorted(unit provenance entries)))
```

It also contains a pipeline-generated `distillation_session_id`, the resolved distiller identity set, and `unit_call_set_hash`. Every unit receipt carries the same `distillation_session_id`.

It is not passed to `validate_raw_receipt(...)` and is never described as a provider raw receipt.

Add a common Workbench loader/validator with two explicit modes:

1. `legacy_single_raw_v1`: existing raw file + `validate_raw_receipt(...)` behavior remains unchanged.
2. `multi_unit_v1`: validates every per-unit raw/receipt/audit mapping, validates the derived aggregate hash, then loads the standard draft/reviewer artifacts.

`validate_pack(...)` and `import_workbench_run_to_knowledge_staging(...)` must consume this common validated-artifact contract. For multi-unit runs, collection identity uses `distillation_output_hash`, not a synthetic single `raw_output_hash`.

The decision loader also branches explicitly by artifact mode. Legacy decisions retain the current single `distiller_session_id` check. Multi-unit decisions bind to `distillation_session_id`, `unit_call_set_hash`, `distillation_output_hash`, item hash, and source-refs hash. A changed/retried unit invalidates affected prior decisions instead of silently carrying them forward.

Quote traceability remains source-packet based: every accepted source ref must resolve to a packet block and exact normalized packet text. Aggregation cannot weaken that gate.

### 5.5 Mock-mode rule

Mock output may be used in unit tests, but any run with mock provenance must be labelled:

- `automatic_real_model_run=false`
- `go_qualified=false`
- `blocking_reason=mock_model_not_evidence`

No fixture or mock run may satisfy the real-pilot exit gate.

## 6. Independent Review Contract

### 6.1 Two review levels

The UI and reports must distinguish:

1. **Content review:** Does this candidate faithfully represent the source and evidence?
2. **Knowledge signoff:** May the imported staging row become approved knowledge for consumers?

Content review happens before staging. Knowledge signoff happens after staging through the existing DB governance path.

### 6.2 Automated suggestion boundary

If second-model suggestions are enabled:

- reviewer `model_id` must differ from distiller `model_id`;
- resolved reviewer provider/model identity must differ from the resolved distiller provider/model identity, so duplicate registry rows cannot fake independence;
- use task `document_distillation_review`;
- store a separate raw output and receipt;
- give the reviewer candidates plus source refs, but not hidden expected decisions;
- suggestion actions are `accept`, `revise`, or `reject`;
- suggestions never write human decisions or DB review status.

If no independent reviewer model is configured, the run proceeds to human content review without a model suggestion.

### 6.3 Human decision requirement

Every candidate included in a go-qualified pack must have a human content decision. The API stores structured decisions with:

- candidate ID;
- action;
- expected item hash;
- expected source-refs hash;
- reviewer user ID;
- decision timestamp;
- optional note stored locally and excluded from committed summaries.

Changed candidate or evidence hashes invalidate the decision.

### 6.4 Review-only source detail

General status, list, report, and source-grounding endpoints remain hash/locator-only.

A separate admin-only evidence-detail endpoint may return the exact local source quote needed for review. It must:

- require `source_clearance_status != blocked`;
- require admin authorization before resolving files;
- resolve only within the Workbench run;
- return a typed minimal payload;
- set `Cache-Control: no-store`;
- never include provider credentials or server paths;
- never be reused by committed report generation;
- have explicit tests that list/status endpoints still contain no source text.

## 7. API Contract

Extend the existing `/api/v1/document-distillation` router rather than introducing a second product surface.

### 7.1 New endpoints

```text
POST /runs/{run_id}/source
  multipart upload + source metadata + clearance + transmission authorizations + parse strategy

POST /runs/{run_id}/preflight
  parse or reuse parse; return ingestion metrics, unit count, token estimate, resolved model metadata

POST /runs/{run_id}/start
  enqueue automatic pipeline; no browser-side provider credentials

POST /runs/{run_id}/retry
  resume first failed stage with a new attempt number

GET /runs/{run_id}/review-items
  compact candidate list, hashes, warnings, suggestion summary; no source quote

GET /runs/{run_id}/review-items/{item_id}/evidence
  protected no-store source detail

PUT /runs/{run_id}/content-decisions/{item_id}
  save human content decision with drift guards
```

### 7.2 Existing endpoints retained

- status
- validate
- import-staging
- export-db-review-pack
- apply-review
- source-grounding

Prepare/seal/manual-capture endpoints remain available for fallback and diagnostics.

### 7.3 Stable error codes

At minimum:

- `source_clearance_blocked`
- `ocr_transmission_not_authorized`
- `model_transmission_not_authorized`
- `transmission_authorization_stale`
- `phi_input_not_allowed`
- `unsupported_distillation_source_type`
- `parse_failed`
- `ingestion_quality_blocked`
- `model_route_not_configured`
- `model_provider_unavailable`
- `budget_limit_exceeded`
- `distillation_job_already_active`
- `raw_output_invalid`
- `reviewer_model_not_independent`
- `human_content_decisions_incomplete`
- `decision_drift_detected`
- `workbench_pack_not_go_qualified`

Error responses never include server paths, prompt/source text, provider response bodies, API bases, or keys.

## 8. UI Contract

The Workbench remains an operational console, not a marketing page and not a wall of buttons.

### 8.1 Layout

- Compact top row: run ID, source, status, one primary action.
- Five-stage progress strip: upload, ingestion, distillation, content review, staging.
- Source/model settings in a restrained side panel or drawer.
- Dense review list with one selected-item detail area.
- Secondary commands use small icon/text controls.
- No nested cards, oversized pills, hero copy, duplicate save actions, or giant result buttons.

### 8.2 One-primary-action rule

There is exactly one `data-testid="primary-action"`. Its meaning follows server state:

```text
no source -> upload
source uploaded -> preflight
preflight passed -> start distillation
job active -> refresh/view progress
awaiting human review -> review next candidate
decisions complete -> validate
validated -> dry-run staging import
staged -> knowledge signoff
approved support available -> source-grounding query
blocked/failed -> inspect blocker or retry
```

### 8.3 Model controls

The UI reads enabled models/task routes from the existing LLM registry API. It shows model alias and provider display name only. Credentials remain exclusively in the existing admin settings surface.

### 8.4 Review ergonomics

- Do not require users to edit raw JSON for routine review.
- Show one candidate at a time with keyboard-safe action controls.
- Keep claim, evidence, warning, and model suggestion visually distinct.
- Label model output as a suggestion.
- Label the human content decision separately from DB knowledge signoff.

## 9. Implementation Tasks

### T0. Baseline and contract freeze

- Re-run v3b-2 API/frontend tests and production build.
- Record current `rule_assets`, `rule_collections`, and knowledge-staging counts for the pilot DB.
- Freeze prompt schema, run-state schema, unit schema, and quality thresholds before real measurement.
- Verify `storage/document-distillation-workbench/` remains ignored and untracked.

Exit: baseline report exists; no code claim relies on local-only files absent from the worktree.

### T1. LLM audit and registry integration

Files likely touched:

- `backend/app/core/database_pg.py`
- `backend/app/services/llm_registry_service.py`
- `backend/app/llm/registry_runtime.py`
- `backend/app/llm/model_router.py`
- registry tests

Work:

- add `document_distillation` to the LLM audit source-kind contract;
- add an idempotent existing-DB migration test;
- add document distillation to the registry-true fail-closed resolver set so route/provider failures cannot fall back to settings;
- make document-distillation audit writes fatal and require a persisted audit match before unit completion;
- introduce separate named policy sets/helpers for fail-closed resolution, fatal audit persistence, and optional run-context pinning; do not collapse the explicit-model override gate into those sets;
- add document-distillation rows to the six-month admin/build retention bucket and test both sides of the cutoff;
- add `document_distillation_extract` and `document_distillation_review` task-route support;
- resolve browser-selected `model_id` server-side, preserve the explicit-model selection branch, and pass explicit document-distillation source context;
- pin one registry config/task-route/provider/model snapshot per attempt and prove units cannot silently switch after a registry update;
- refactor the shared call loop and add a sibling receipt-returning entry without changing existing callers;
- verify each automatic call writes provider/model/request/token audit.

Exit: a real or provider-test call can be attributed to a Workbench `run_id` and unit without mislabelling it as a clinical review run; route failure, settings fallback, or audit failure blocks the call before it can become a successful automatic unit.

### T2. Canonical source upload and run manifest

Files likely touched:

- `backend/app/api/v1/document_distillation.py`
- `backend/app/services/upload_service.py` only if a reusable helper is missing
- new `backend/app/services/document_distillation_pipeline.py`
- API tests

Work:

- add multipart source upload through `save_uploaded_files`;
- restrict source types to PDF/DOCX/MD/TXT;
- require clearance and no-PHI attestation;
- require separate OCR/model transmission authorizations before content leaves the server;
- write the manifest atomically with file ID/hash, not client paths;
- preserve v3b-2 run-ID containment and Git-ignore defenses.

Exit: an admin can upload a non-PPI document and receive a source-hash-backed run without creating a KB document or retrieval index.

### T3. Ingestion and source-packet pipeline

Files likely touched:

- `backend/app/services/document_distillation_pipeline.py`
- existing parsing modules only through imports
- ingestion tests with deterministic parser fixtures

Work:

- call `parse_pdf_routed`/non-PDF routing;
- write parse artifacts, page-grounded heuristic source packet, ingestion report, and unit manifest;
- enforce deterministic gates and server token/unit limits;
- preserve page boundaries and contiguous text patterns where available, while marking table/semantic structure as heuristic unless separately proven;
- block, rather than invent, unsupported or missing structure.

Exit: a real PDF reaches `preflight_passed` with measurable page/locator fidelity, or produces an honest blocker before any model call.

### T4. Automatic segmented distillation

Files likely touched:

- `backend/app/services/document_distillation_pipeline.py`
- `backend/app/llm/prompts/tasks/document_distillation_extract.md`
- `backend/app/services/document_distillation_workbench.py` only for additive reuse hooks
- model-call tests

Work:

- invoke the registered strong model per unit;
- implement the synchronous, directly testable pipeline functions before any ARQ wrapper;
- persist raw output before parsing;
- seal code-computed receipts;
- require registry-resolved identity and matching persisted audit per unit;
- parse candidates and resolve source block IDs server-side;
- aggregate deterministically without losing conflicts or provenance;
- write a derived aggregate receipt and expose a `multi_unit_v1` validated-artifact loader without manufacturing a synthetic raw receipt;
- make mock mode impossible to report as real evidence.

Exit: the run contains real provider raw output, matching receipts, LLM audit rows, and evidence-grounded candidate items.

### T5. Independent reviewer suggestion and human content review

Files likely touched:

- `backend/app/llm/prompts/tasks/document_distillation_review.md`
- `backend/app/services/document_distillation_pipeline.py`
- document-distillation API
- review tests

Work:

- optionally call a distinct reviewer model;
- keep reviewer-suggestion and human-decision logic synchronous/testable in the service layer; the later worker only orchestrates it;
- reject same-model automated review;
- expose structured review items and protected evidence details;
- persist human decisions with drift guards;
- bind multi-unit decisions to the aggregate output hash and unit call-set hash;
- require complete human decisions before go qualification.

Exit: no distiller can score its own output, model suggestions cannot approve DB knowledge, and every imported candidate has a human content decision.

### T6. Dedicated asynchronous worker and progress

Files likely touched:

- new `backend/app/document_distillation_worker.py`
- pipeline enqueue helper
- `scripts/dev/start-local-stack.sh`
- `scripts/dev/status-local-stack.sh`
- `scripts/dev/stop-local-stack.sh`
- worker tests

Work:

- create the dedicated ARQ queue/worker;
- write atomic stage progress;
- prevent duplicate active jobs with a run-file advisory lock plus deterministic ARQ `_job_id` and job-status checks;
- implement retry/resume from the first failed stage;
- keep all parsing/model/review business logic in the synchronous pipeline service; the worker is an asynchronous wrapper only;
- add canonical local-stack process management and health reporting.

Exit: long OCR/model calls do not block API requests, clinical review workers, or KB indexing workers.

### T7. API coordination and security

- add source/preflight/start/retry/review endpoints;
- keep admin authorization before path/file resolution;
- keep stable error mapping;
- keep status/list/report responses recursively free of source text;
- add no-store protected evidence detail;
- prove no provider key or server path reaches responses.

Exit: API tests cover happy path plus traversal, clearance, PHI, mock, missing route, budget, same-model review, drift, and response-redaction failures.

### T8. Workbench product flow

- replace routine JSON editing with upload/model/preflight controls;
- add compact stage progress;
- add dense content-review console;
- preserve exactly one primary action;
- distinguish model suggestion, human content review, and DB knowledge signoff;
- keep dry-run/apply language accurate;
- retain advanced raw JSON only as an explicitly secondary diagnostic view, if kept at all.

Exit: a build user can finish the complete journey without remembering scripts, filesystem paths, hashes, or JSON schemas.

### T9. Existing staging and signoff integration

- reuse Workbench validation and staging importer;
- teach the common Workbench validator/importer to load `legacy_single_raw_v1` and `multi_unit_v1` explicitly;
- use `distillation_output_hash` as multi-unit collection provenance instead of a fabricated raw-output hash;
- import only human-accepted content-review candidates;
- keep all new staging rows pending/support-only;
- preserve idempotency and review-status carryover rules;
- expose existing DB review pack and apply flow from the same Workbench;
- assert zero rule-asset/rule-collection/skill-binding writes.

Exit: approved source-grounding becomes available only after explicit DB knowledge signoff, never from model suggestion alone.

### T10. Real pilot and closeout

Primary real source:

- a cleared non-PPI medical document; the already supplied anti-seizure adverse-reaction guideline is the preferred candidate;
- keep the source binary and verbatim outputs untracked even when use is cleared.

Evidence requirements:

- `LLM_MOCK_MODE=false`;
- `MODEL_REGISTRY_ENABLED=true`;
- real provider/model audit rows;
- at least one hard document shape: table-like content, multi-condition logic, exception, footnote, or cross-reference;
- table-like content counts only as a text-pattern candidate unless row/cell fidelity is separately spot-checked; another hard shape may satisfy the representative-shape gate;
- human content decisions for all candidates;
- PDF spot-check of accepted evidence locators;
- committed redacted closeout only.

A second cleared non-PPI document of a different shape should be run if available. If unavailable, set `cross_document_generality=not_proven`; do not block the engineering code merge and do not claim generality.

Exit: the closeout says exactly what was measured and what remains unproven.

## 10. Test and Verification Matrix

### 10.1 Unit tests

- source manifest and state schemas;
- source type and clearance validation;
- deterministic packet/unit IDs;
- page-anchor coverage and reconstruction metrics;
- unit/token budget gates;
- raw receipt hash recomputation;
- output parser rejects unknown source block IDs;
- deterministic aggregation and conflict preservation;
- legacy single-raw and multi-unit validated-artifact modes;
- derived aggregate hash changes when any unit receipt changes;
- aggregate artifacts are never accepted as raw provider receipts;
- same-model reviewer rejection;
- human decision drift rejection;
- mock provenance cannot go-qualified.

### 10.2 API tests

- admin-only access before source/file resolution;
- upload writes through canonical file service;
- invalid `run_id`, path traversal, and symlink escape remain blocked;
- blocked clearance and PHI attestation fail before parsing;
- OCR/model provider transmission without current explicit authorization fails before content is sent;
- source/status/list responses contain no verbatim source text;
- evidence-detail requires admin and returns `Cache-Control: no-store`;
- start is idempotent while a job is active;
- concurrent start calls for one run enqueue at most one deterministic ARQ job;
- stable error codes for parser/model/budget/review failures;
- dry-run remains default for DB-changing operations.

### 10.3 Worker tests

- complete stage transition sequence;
- parser failure prevents model calls;
- model failure keeps raw/audit history and marks retryable state;
- orphaned queued/running state is detected and becomes retryable;
- retry resumes without overwriting successful attempts;
- duplicate enqueue is rejected;
- state transitions require the current attempt/job identity and hold the run-file lock;
- unit progress is monotonic;
- clinical review and KB worker queues are untouched.

### 10.4 DB integration tests

- new LLM audit source-kind constraint works on fresh and existing schemas;
- task routes resolve through the registry;
- an explicitly selected enabled `model_id` resolves to that exact registered model rather than being replaced by the task route;
- all units in one attempt use the pinned registry/model snapshot even if registry configuration changes mid-run;
- document-distillation route failure does not call bootstrap settings;
- document-distillation audit write failure is fatal;
- real-call receipt maps to `llm_call_audit`;
- every successful unit receipt joins to matching source/task/provider/model/request audit rows;
- document-distillation audit rows follow the six-month retention bucket;
- staging import remains pending/support-only;
- repeated import is idempotent;
- zero `rule_assets` and `rule_collections` changes;
- no skill binding or retrieval index is created.

### 10.5 Frontend tests

- exactly one primary action;
- correct action for every pipeline stage;
- no import action before go qualification;
- no DB approval from model suggestion;
- compact review list and selected-item flow;
- model dropdown contains registry metadata only;
- source detail is not copied into generic result JSON;
- failure states show stable short codes, not paths or raw provider errors.
- UI does not claim multi-node concurrency or cancellation support.

### 10.6 Required regression commands

At minimum:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend \
  python3 -m unittest backend.tests.unit.test_document_distillation_api -v

PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend \
  python3 -m unittest backend.tests.unit.test_document_distillation_pipeline -v

PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend \
  python3 -m unittest backend.tests.unit.test_document_distillation_worker -v

PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend \
  python3 -m unittest backend.tests.unit.test_knowledge_item_import_service -v

cd frontend && npx tsx src/lib/document-distillation-workbench.test.ts
./frontend/node_modules/.bin/tsc -p frontend/tsconfig.json --noEmit --pretty false
cd frontend && npm run build
git diff --check
```

Run any affected model-registry, PDF-router, upload-service, and local-stack tests as part of the final regression set.

## 11. Go / No-Go Gates

Thresholds are declared before the real pilot. They cannot be relaxed after seeing results and still support a Go claim.

### 11.1 Hard ingestion gates

- real source clearance is `cleared` or `local_only`, never `blocked`;
- PHI attestation is false;
- parse status is not failed;
- PDF page-anchor coverage = 1.0;
- packet-to-parse reconstruction rate = 1.0;
- all accepted-item final evidence locators pass PDF spot-check;
- no accepted item cites a failed or missing page.

### 11.2 Hard model/audit gates

- real pilot uses non-mock provider calls;
- every distillation unit has a valid raw-output hash and receipt;
- every unit receipt is runtime-verified against matching `llm_call_audit` attempt rows;
- route/provider resolution failure cannot fall back to bootstrap settings;
- audit persistence failure is fatal;
- every call has provider/model/request/token audit;
- all units complete or the run is blocked;
- no script or test fixture manufactures the real-pilot raw answer;
- automatic reviewer model ID differs from distiller model ID;
- automatic reviewer resolved provider/model identity differs from the distiller identity.
- per-unit raw/model receipts remain the provenance truth; a derived aggregate is never labelled provider raw output.

### 11.3 Hard evidence/review gates

- accepted non-archival items missing a verified source ref = 0;
- wrong/missing evidence accepted count = 0;
- bibliography-only evidence accepted count = 0;
- support-only hard-finding violation count = 0;
- every imported candidate has a human content decision;
- model suggestions create zero DB approvals;
- changed candidate/evidence hashes invalidate old decisions.

### 11.4 Hard staging/safety gates

- all imported items are pending/support-only;
- runtime projection and capability match remain empty;
- rule assets written = 0;
- rule collections written = 0;
- skill bindings written = 0;
- retrieval indexes written = 0;
- source/raw artifacts tracked by Git = 0;
- committed reports contain no source quote, claim text, prompt text, reviewer note, server path, API base, or provider key.
- a deterministic closeout sanitizer test scans committed outputs and fails on forbidden field names, known source-text sentinels, absolute-path patterns, or API-base values.

### 11.5 Product gates

- user completes upload through staging without shell commands;
- exactly one primary action is visible;
- progress reports the real worker stage;
- content review and knowledge signoff are visibly distinct;
- model selection comes from the DB registry;
- failure states explain the next repair action with stable codes.

### 11.6 Quality thresholds retained from the measured Workbench contract

- accepted candidate rate >= 0.40;
- unsupported claim rate <= 0.20;
- excerpt representativeness = adequate;
- any hard-gate failure makes the run non-go-qualified regardless of the aggregate rates.

## 12. Stop Conditions

Stop implementation or real-pilot claims if:

- source clearance is unknown;
- the selected input contains PHI;
- the current OCR/model provider has not been explicitly authorized to receive the source;
- automatic mode cannot resolve a DB-registered model;
- the parser cannot produce page-addressable evidence;
- token/unit estimates exceed hard limits;
- raw provider output is unavailable or post-edited;
- automated review uses the same model as distillation;
- a human decision is missing or stale;
- a proposed shortcut would write executable/rule/runtime assets.

Do not respond to a stop condition by weakening the gate.

## 13. Exit Report

The closeout must report:

- source family and document shape;
- clearance and PHI status;
- parse strategy and ingestion metrics;
- unit count and estimated/actual tokens;
- provider/model aliases and audit row counts;
- raw/receipt hash validation;
- candidate/review decision counts;
- evidence hard-gate counts;
- staging rows and statuses;
- rule/runtime/index side-effect counts;
- UI/build/test results;
- `real_pdf_ingestion_proven`;
- `table_structure_proven`;
- `automatic_model_invocation_proven`;
- `independent_review_mechanics_proven`;
- `cross_document_generality`;
- explicit does-not-prove list.

The closeout generator must run a deterministic redaction validator before writing any committed summary. Manual inspection alone is not an acceptance gate.

## 14. What Remains After v3c

Do not create more input-pipeline micro-phases after v3c unless a P0 forces it.

The remaining mainline is intentionally reduced to two larger stages:

1. **v3d consumer integration:** make approved source-grounding discoverable through generic RAG/chat/skill consumers with clear consumer contracts and no hard-finding leakage.
2. **v3e scale and governance:** multi-document queue, triage, version comparison, throughput/cost controls, reviewer workload, and production operations.

Rule compilation, disease-specific skill behavior, and hospital runtime deployment remain separate consumer/product decisions. They are not allowed to pull v3c back into PPI-only work.
