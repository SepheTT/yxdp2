# Document Distillation v3b-2 Workbench MVP Plan

- Date: 2026-07-09
- Status: implementation reference
- Baseline for implementation: clean `origin/main` at `81d905b8` or newer.
- Current local note: the authoring worktree may be on another dirty branch. Development must start from a clean branch based on latest `origin/main`.

## 0. Mainline Check

This plan is about the mainline product:

`document -> build-phase distillation -> knowledge staging -> review -> approved source grounding -> future skill/RAG consumption`

It is not another PPI repair chain. PPI may be used only as a smoke sample. The primary proof in this phase must include non-PPI document runs.

This plan intentionally consolidates the next several small steps into one larger phase. The goal is to stop creating `v3b-1e`, `v3b-1f`, etc. for thin wrappers. v3b-2 should deliver one usable build-phase workbench slice:

1. Backend API around the existing operator.
2. Minimal admin workbench page.
3. Safe run status / next-action guidance.
4. Staging import / review / approved source-grounding from the same page.
5. At least two non-PPI workbench runs validated through the same path.
6. Redacted reports that prove the flow without committing source text.

## 1. First Principles

The user problem is not "we need more scripts." The user problem is:

> A build-phase operator needs one understandable place to turn a document excerpt into reviewed knowledge assets, without remembering which script to run, which file to paste, which hash to calculate, or whether a result is safe to consume.

Therefore the MVP must reduce operator choices, not expose every internal step as a giant button.

The UI should answer, in this order:

1. What is this run?
2. Is it safe to move forward?
3. What is the next required action?
4. What failed, if anything?
5. What reviewed knowledge can already be consumed?

Everything else is secondary detail.

## 2. Current Code Facts To Reuse

These facts are from `origin/main` and must be rechecked before implementation:

- `backend/app/services/document_distillation_operator.py`
  - `inspect_distillation_run(...)`
  - `run_operator_step(...)`
  - redacted import/review/source-grounding reports
- `scripts/document_distillation_operator.py`
  - CLI wrapper around the operator service
- `backend/app/services/document_distillation_workbench.py`
  - `validate_pack(...)`
  - receipt/hash/quote validation
- `backend/app/services/knowledge_item_service.py`
  - `import_workbench_run_to_knowledge_staging(...)`
  - `export_knowledge_item_reviewer_pack(...)`
  - `apply_knowledge_item_review_decisions(...)`
  - `build_approved_source_grounding_candidates(...)`
- `backend/app/main.py`
  - API routers registered via `app.include_router(..., prefix=settings.api_prefix)`
- Frontend examples:
  - `frontend/src/app/(admin)/rule-assets/page.tsx`
  - `frontend/src/app/(admin)/kb/page.tsx`
  - `frontend/src/lib/api.ts`

v3b-2 should wrap and coordinate these services. It must not fork their business logic.

## 3. Non-Goals

Do not build these in v3b-2:

- No raw PDF/OCR/MinerU ingestion claim.
- No bulk document queue.
- No automatic model/API distillation provider.
- No runtime hospital feature.
- No skill binding.
- No RAG indexing surface.
- No validator/rule publication.
- No hard finding from these assets.
- No clinical signoff claim.
- No new permanent DB tables unless a P0 is discovered during implementation.
- No PPI source repair or PPI-specific workflow.
- No UI that exposes every artifact as a large equal-weight action.

If one of these becomes necessary, stop and write down why it is required for the mainline. Do not silently expand scope.

## 4. Product Shape

### 4.1 Page

Add a build-phase admin page:

`frontend/src/app/(admin)/document-distillation/page.tsx`

Suggested navigation label:

`文档蒸馏工作台`

This is an internal build-phase tool, not a hospital runtime page.

### 4.2 Layout

The UI must be dense, calm, and operational. It should not look like a marketing page or a giant artifact-card surface.

Recommended layout:

- Top band: run selector, source type, current status, one primary next action.
- Main left: current action panel.
- Main right: blockers / quality gates / counts.
- Lower area: compact tabs for redacted reports, DB review pack, approved source-grounding, audit metadata.

Avoid:

- Multiple giant pill buttons.
- Equal visual weight for downloads, save, preview, import, review, query.
- Repeating the same status in three different places.
- Showing source text, quote excerpts, section titles, claim excerpts, or reviewer notes in committed or API-returned redacted payloads.

### 4.3 Action Model

The page should show exactly one primary action derived from `next_action`.

Examples:

- `准备运行`
- `等待粘贴模型输出`
- `封存输出`
- `解析输出`
- `生成审核包`
- `等待独立审核`
- `修复蒸馏质量问题`
- `导入 staging`
- `导出 DB 审核包`
- `应用审核决定`
- `查询已审核来源`

Secondary actions can exist as a compact menu or small icon buttons:

- refresh
- download redacted report
- copy command
- open local-only folder hint
- reset local draft state

The primary action must never be `import-staging` if `go_qualified=false`.

## 5. Backend API Plan

Add a new router:

`backend/app/api/v1/document_distillation.py`

Register it in:

`backend/app/main.py`

Suggested prefix under the existing API prefix:

`/document-distillation`

### 5.0 HTTP Security Boundary

The existing CLI operator accepts filesystem paths. That is acceptable for trusted local shell use, but it is not acceptable for an HTTP API.

The API must not expose `run_dir` as an arbitrary client-controlled filesystem path.

Required API path model:

- Client supplies a `run_id`, not a raw `run_dir`.
- `run_id` must match a conservative identifier pattern such as `[A-Za-z0-9._-]+`.
- The backend resolves it under one configured/constant workbench root, for example `storage/document-distillation-workbench/<run_id>`.
- The resolved path must be checked with `Path.resolve()` and must remain inside the workbench root.
- Reject absolute paths, path separators, `..`, symlinks escaping the root, and empty IDs.
- Do not pass user-provided paths directly into `inspect_distillation_run(...)` or `run_operator_step(...)`.

Existing local-only pilot runs may live under `tasks/*-local-only`. v3b-2 must choose one explicit compatibility policy before implementation:

- preferred: import or copy an existing pilot run into the new workbench root and then operate by `run_id`; or
- allowlist the exact legacy local-only pilot root as a second read-only migration source, then materialize it under the workbench root before any write.

Do not let the API directly operate on arbitrary `tasks/` paths just to reuse old runs.

For source manifests, model profiles, and review decision packs:

- Prefer JSON request bodies over arbitrary server filesystem paths.
- If a file path is ever accepted, it must go through the same allowlisted-root resolver.
- `decision_pack` must be a request body object, not a path supplied by the browser.

The new router must use the same internal/admin authentication posture as nearby admin routes. At minimum it must depend on the existing authenticated member/admin guard used by admin APIs; if the route can perform writes, unauthenticated and unauthorized requests must fail before path resolution or service execution.

### 5.1 Endpoints

Keep the endpoint surface small and operator-oriented.

`GET /document-distillation/runs/{run_id}/status`

- Inputs:
  - `run_id`
  - optional `collection_id`
- Calls `inspect_distillation_run(...)`.
- Read-only.
- Must not create or rewrite parsed artifacts.

`POST /document-distillation/runs/prepare`

- Inputs:
  - `run_id`
  - `source_manifest` JSON object, or an allowlisted local manifest reference resolved under the workbench root
  - optional `model_profile` JSON object, or an allowlisted local profile reference resolved under the workbench root
- Calls operator `prepare`.
- Writes only local workbench files.
- Must not call an LLM.

`POST /document-distillation/runs/seal`

- Inputs:
  - `run_id`
  - `model_or_agent`
  - `distiller_session_id`
  - `capture_method`
  - `post_edited`
- Calls operator `seal`.
- Computes receipt hashes from actual local files.
- Operator must not hand-compute hashes.

`POST /document-distillation/runs/parse`

- Calls operator `parse`.
- Parses already captured raw output.
- Must not synthesize raw model output.

`POST /document-distillation/runs/review-pack`

- Calls operator `review-pack`.
- Emits a redacted pack for an independent reviewer.
- Must not create reviewer decisions.

`POST /document-distillation/runs/validate`

- Calls operator `validate`.
- Returns quality gates and `go_qualified`.
- Must return `go_qualified=false` as a normal response, not as a server error, unless structural validation fails.

`POST /document-distillation/runs/import-staging`

- Calls operator `import-staging`.
- Default must be dry-run.
- Actual DB write requires explicit `apply=true`.
- Must call `validate_pack`; must not trust summaries.

`POST /document-distillation/runs/export-db-review-pack`

- Requires `collection_id`.
- Read-only.
- Returns redacted DB review pack.

`POST /document-distillation/runs/apply-review`

- Requires explicit `decision_pack` request body.
- Default dry-run.
- Actual DB write requires `apply=true`.
- Must preserve existing drift guards from the service.

`GET /document-distillation/runs/source-grounding`

- Requires `collection_id`.
- Read-only.
- Calls approved source-grounding gate.
- Returns only redacted, hash-based source metadata.

### 5.2 Error Contract

Do not leak Python exception strings as the primary API contract. Map known service failures to stable HTTP status and error codes:

- `invalid_run_id` -> 400
- `run_path_forbidden` -> 403
- `source_manifest_required` -> 400
- `decision_pack_required` -> 400
- `collection_id_required` -> 400
- `workbench_pack_not_go_qualified` -> 409 for import attempts
- `receipt_invalid` / `raw_output_hash_mismatch` / `source_packet_hash_mismatch` -> 409
- `reviewer_not_independent` -> 409
- `not_found` -> 404
- unexpected exceptions -> 500 with a redacted message

`validate` may return `go_qualified=false` as a normal 200 response. `import-staging` must reject a non-qualified pack with a stable error code and no writes.

### 5.3 Response Contract

All responses should be wrapped in the existing API envelope style used by nearby APIs.

For status responses, include:

- `source_id`
- `source_doc_type`
- `run_id`
- `collection_id`
- `next_action`
- `blocking_reasons`
- `quality_summary`
- `db_summary`
- `redaction_policy`

Do not include:

- `quote_text`
- `quote_excerpt`
- `claim_text`
- `claim_excerpt`
- descriptive `section`
- raw model output
- reviewer free-text notes from local-only files

Allowed locator fields:

- `doc_id`
- `doc_title`
- `page_no`
- `source_chunk_id`
- `quote_hash`
- `section_hash`
- stable IDs

## 6. Frontend MVP

### 6.1 Minimal UI Contract

The page is a workbench, not a result gallery.

One primary action, not many giant buttons.

Suggested components:

- `RunHeader`
  - source id
  - source doc type
  - collection id
  - status badge
- `NextActionPanel`
  - one primary button
  - concise explanation
  - blocking reasons if any
- `QualityPanel`
  - go/no-go
  - accepted/revise/reject counts
  - hard gate failures
  - representativeness status
- `StagingPanel`
  - collection exists
  - items by review status
  - source-grounding ready
- `ReportsTabs`
  - quality report
  - import report
  - DB review pack
  - source-grounding report
  - provenance attestations

### 6.2 Visual Rules

Use compact controls:

- One primary button.
- Secondary icon buttons with tooltips.
- Tables for repeated items.
- Badges for statuses.
- Small cards for metrics only.

Do not use:

- oversized rounded pill downloads
- duplicate "save / saved / show result" clusters
- file cards as the primary interface
- hero-style layout
- explanatory product copy inside the app

This is operational software. It should feel closer to a review console than a chat artifact result.

### 6.3 Error Language

Failures should be shown as:

- what failed
- whether it blocks progress
- how to fix it

Example:

`审核未独立：reviewer_session_id 与 distiller_session_id 相同。请使用独立会话重新审核。`

Not:

`部分步骤失败，请查看执行过程。`

## 7. Broader-Run Requirement

v3b-2 must not only wrap the existing anti-seizure run. It should prove that the workbench is not PPI-specific.

Minimum:

- At least two non-PPI workbench runs through the same API/UI path.
- One may be the existing anti-seizure guideline run, but it must be materialized under the v3b-2 workbench root or copied through the explicit legacy-run migration policy in §5.0.
- At least one additional non-PPI source should be a different document shape if licensing permits.

Preferred source mix:

- drug label
- guideline/consensus
- local policy

PPI may be run as an optional smoke only. It cannot be the primary proof.

If licensing or PHI prevents adding another real source, v3b-2 must exit with:

- `broader_run_status=blocked_by_source_clearance`
- no claim of broader generality

## 8. Build Tasks

### T0. Clean Baseline

Start from a clean branch off latest `origin/main`.

Verify:

- `backend/app/services/document_distillation_operator.py` exists.
- `scripts/document_distillation_operator.py` exists.
- v3b-1d tests pass.
- No unrelated dirty files are included.

Exit:

- branch created from latest `origin/main`
- current diff only includes v3b-2 files

### T1. Backend API Wrapper

Add `backend/app/api/v1/document_distillation.py`.

Register router in `backend/app/main.py`.

Wrap existing service functions only. Do not duplicate business logic.

Exit:

- router uses the existing internal/admin authentication dependency before any file path resolution
- API uses `run_id` plus a safe workbench-root resolver; it rejects absolute paths, `..`, path separators, symlink escapes, and empty IDs
- request bodies are used for manifest/profile/decision data unless a path is explicitly resolved under the workbench root
- status endpoint read-only
- dry-run default for staging import and review apply
- `apply=true` required for writes
- known service failures map to stable API error codes
- redaction policy enforced at response boundary

### T2. Frontend API Client

Add typed methods to `frontend/src/lib/api.ts`.

Exit:

- types for status, action result, quality report, import report, review pack summary, source-grounding result
- no raw/source text types exposed to page components

### T3. Admin Workbench Page

Add `frontend/src/app/(admin)/document-distillation/page.tsx`.

Add the reachable admin navigation entry for `文档蒸馏工作台` wherever the current admin navigation is defined. The page must remain behind the same authenticated admin/member boundary as nearby admin tools.

Implement:

- run selector / run id input
- status loading
- one primary next-action button
- compact reports tabs
- clear blocker display
- dry-run/apply distinction

Do not implement:

- model provider invocation
- file upload for raw PDFs
- bulk queue
- runtime skill connection

Exit:

- page can drive at least status, validate, import dry-run, export review pack, apply review dry-run, source-grounding query
- actual writes require explicit apply control
- page is reachable from the admin navigation
- page does not allow arbitrary filesystem paths; it works with `run_id` and server-defined workbench root semantics

### T4. Redaction Hardening

Ensure all API and UI surfaces remove:

- raw model output
- source packet text
- quote text
- quote excerpt
- claim text
- claim excerpt
- descriptive section text
- reviewer notes that quote source text

Keep:

- quote hash
- section hash
- source ids
- page/source chunk locators
- counts
- status
- blocking reasons

Exit:

- backend tests fail if any forbidden field appears
- frontend does not render forbidden fields even if accidentally returned

### T5. Broader Runs

Run at least two non-PPI sources through the API/workbench path.

T5 is a validation and closeout task. It must not block landing the T1-T4 API/UI code when source clearance prevents an additional real non-PPI document. If source clearance blocks the second non-PPI run, the closeout must say so explicitly and must not claim broader generality.

For each:

- prepare a new workbench packet or migrate a known legacy local-only packet into the v3b-2 workbench root
- capture raw output through independent distillation session
- independent review
- validate
- dry-run import
- apply import only if explicitly decided during development
- approved source-grounding query only after review apply

Committed report must be redacted.

Exit:

- at least two non-PPI run summaries
- report the actual source family and document shape for each run
- report whether each run was newly prepared or migrated from a legacy local-only pilot directory
- no committed source text
- no claim of raw PDF ingestion
- no claim of clinical signoff

### T6. Tests

Backend:

- unauthenticated/unauthorized requests are rejected before service execution
- invalid `run_id`, absolute path input, `..`, path separators, and symlink escape attempts are rejected
- API status does not create parsed artifacts.
- `go_qualified=false` returns remediation action, never import action.
- import-staging dry-run writes nothing.
- import-staging apply writes only when explicitly requested.
- apply-review requires decision pack.
- source-grounding endpoint returns only approved/support-only source-grounding candidates.
- source-grounding response contains `quote_hash`/`section_hash`, not quote/section text.

Frontend:

- exactly one element marked as the primary action is visible for the current status.
- secondary actions are rendered as compact/menu/icon actions, not additional primary-action elements.
- blocked status shows actionable reason.
- redacted payload with forbidden source fields is not displayed.
- admin navigation contains the workbench entry.

Integration/smoke:

- one non-PPI run can be inspected through the page/API.
- one approved source-grounding query can be shown without hard finding or rule asset writes.

## 9. Red Lines

Stop if any of these happen:

- The API accepts arbitrary filesystem paths from HTTP clients.
- An unauthenticated or unauthorized request can inspect or mutate a workbench run.
- The API or UI exposes source text, quote excerpts, claim excerpts, or descriptive section text.
- The page presents pending/support-only material as a hard finding.
- A write happens without explicit apply.
- The UI encourages import when `go_qualified=false`.
- The implementation creates new rule assets.
- The implementation binds anything to a runtime skill.
- The work drifts into PPI repair.
- The work drifts into raw PDF/OCR.
- A broader-run result is claimed without a non-PPI source.
- A committed report contains local-only raw model output or source packet content.

## 10. Exit Criteria

v3b-2 is complete when:

- Backend API exists and wraps existing operator services.
- Minimal admin page exists and can drive the build-phase flow.
- UI shows one primary next action, not a wall of actions.
- At least two non-PPI runs are validated through the same path, or the closeout explicitly states why source clearance blocked that.
- DB writes are dry-run by default and explicit apply only.
- Reviewed source-grounding can be queried from the workbench without source text leakage.
- No rule assets, runtime skill binding, RAG indexing, PDF/OCR, or clinical signoff is introduced.
- Tests cover redaction, next-action failure routing, dry-run/write boundaries, and UI action hierarchy.

## 11. What This Proves

If successful, v3b-2 proves:

- There is a usable build-phase entrypoint for document distillation.
- A human/developer no longer needs to remember the script chain.
- Existing anti-fake-green gates survive an API/UI wrapper.
- Reviewed knowledge can be consumed as source-grounding support.
- The flow is not PPI-only.

It does not prove:

- raw PDF ingestion quality
- automated model-provider throughput
- bulk document processing
- clinical correctness
- runtime skill integration
- validator/rule publication

## 12. After v3b-2

Only after v3b-2 should we choose one of these larger next axes:

1. `ingestion-0`: real PDF/table extraction quality spike.
2. `workbench-api-0`: automatic model invocation and throughput spike.
3. `v3b-3`: skill/RAG consumer integration for approved source-grounding.
4. `bulk-0`: multi-document queue and triage.

Do not start another micro-phase unless a P0 blocks v3b-2.
