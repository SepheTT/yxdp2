# Clinical Data Architecture Decision Ledger - 2026-05-19

This is a decision ledger, not an execution roadmap.

Current checkpoint:
- `tasks/clinical-data-architecture-execution-checkpoint-2026-05-19.md`

Purpose:
- Keep deferred architecture decisions visible without turning them into committed scope.
- Record why an item is deferred and what must be true before it can be activated.
- Prevent small bug fixes from expanding into a clinical data platform rewrite.

Status values:
- Now: current narrow diagnostic, design, or fix scope.
- Completed: narrow scope finished; revisit only if a new trigger appears.
- Deferred: keep the idea, but do not implement until activation triggers are met.
- Explicitly Not Now: do not start from current evidence; revisit only if assumptions change.

Operating rules:
- Every Deferred item must have activation triggers.
- Every Deferred item must list what not to do before those triggers.
- Current implementation plans may reference this ledger, but should not copy large sections from it.
- Before starting a new phase in this area, scan this ledger and activate only items whose triggers are met.

## Facts Contract Drift

Status: Completed

Decision:
Do a narrow blast-radius diagnostic for `generic_clinical_facts_contract_v1` drift. Do not use this as a reason to redesign facts extraction.

Why:
The contract declares fields such as `patient_facts.demographics`, `patient_facts.labs`, and `clinical_decision_facts.medication_profile`, while the current runtime evidence points to `patient_facts.lab_results`, `clinical_typing`, and `missing_critical_info`. The risk is contract/runtime mismatch, not missing future platform capability.

Next action:
- Find which skills, authoring flows, publish/readiness gates, exports, UI surfaces, and tests use `generic_clinical_facts_contract_v1`.
- Check whether the mismatch affects runtime behavior, publish/readiness claims, generated packages, or only documentation/display.
- Choose the smallest fix: align the contract to current runtime fields, or make validation/readiness block unproducible declared fields.

Do not do in this item:
- Do not add L1 fields just to satisfy the contract.
- Do not introduce canonical facts.
- Do not create HIS/LIS/PACS placeholders.
- Do not define a new clinical facts schema.

Completed on 2026-05-19:
- Aligned `generic_clinical_facts_contract_v1` to current runtime fact paths.
- Added a validator guard for `patient_facts.*` / `clinical_facts.*` contract paths that runtime does not support.
- Added a focused backfill script for persisted generic contract copies in `skill_versions`.
- Applied the backfill in the local development database; dry-run now reports 0 pending rows.

## KB Index Reliability

Status: Completed

Decision:
Diagnose and narrowly fix KB indexing failure visibility and consistency. Do not introduce an outbox unless deployment evidence justifies it.

Why:
`kb_chunks` is the KB business table and `retrieval_chunks`/Qdrant are retrieval indexes. The current risk is that indexing failure can be hidden or leave mismatched index state.

Next action:
- Inspect failure paths from `replace_document_chunks` to `index_kb_chunks`, `upsert_retrieval_chunks`, and Qdrant upsert.
- Make failures observable and testable.
- Add or improve a health check that compares `kb_chunks`, `retrieval_chunks`, and Qdrant index state.

Do not do in this item:
- Do not merge `kb_chunks` into `retrieval_chunks`.
- Do not add outbox/worker/dead-letter infrastructure without deployment evidence.
- Do not change case file reading semantics.

Completed on 2026-05-19:
- Made PG FTS indexing failures explicitly raisable for KB index writes.
- Made Qdrant upsert count visible and fail closed for configured KB indexing.
- Routed KB worker parse/reindex writes through the same checked `index_kb_chunks` path.
- Added focused tests for PG/Qdrant partial-write detection.
- Added a read-only KB index health script for `kb_chunks` / `retrieval_chunks` / Qdrant count checks.

## Case Retrieval Chunk Lifecycle

Status: Deferred

Decision:
Do not write GC yet. First measure actual `retrieval_chunks` case volume, growth, and retention dependencies.

Why:
`source_scope='case'` lifecycle is under-specified, but deleting case chunks before understanding evidence/report/inspection dependencies can break auditability.

Activation triggers:
- Current case chunk volume or growth is measured and shown to be material.
- Retention rules are defined for run reports, evidence traces, inspector tabs, and Qdrant payloads.
- Delete/rebuild behavior is specified for both PostgreSQL FTS and Qdrant.

Next action when activated:
- Design a retention policy by run/case status and audit window.
- Add dry-run reporting before destructive cleanup.

Do not do before trigger:
- Do not delete by simple `case_version < max-N`.
- Do not delete PG rows without handling Qdrant points.
- Do not assume evidence references are already modeled.

Read-only measurement on 2026-05-19:
- Measurement report: `tasks/case-retrieval-chunks-lifecycle-measurement-2026-05-19.md`.
- Current local `retrieval_chunks` case volume is 9,991 rows and about 1.57M text chars.
- Qdrant has 10,422 `case` points, 431 more than PostgreSQL case rows.
- 248 rows reference missing `review_runs`; 176 rows reference missing `review_cases`.
- Conclusion: keep Deferred. Current volume does not justify destructive GC, and retention/Qdrant deletion semantics are not ready.

## Case File Reading for General Skills

Status: Deferred

Importance: High. This is an important boundary decision, not a minor backlog item.

Decision:
Do not unify `read_uploaded_file` around `retrieval_chunks`. If this becomes necessary, case full-text reading should use `pdf_page`, `case_document_sections`, or `files.inline_context` as the primary source.

Why:
`retrieval_chunks` is a retrieval index, not a faithful full-document store. It truncates chunk text and lacks stable `chunk_order`.

Activation triggers:
- A real product flow needs a general or clinical-event skill to read case documents.
- Access control and case isolation semantics are specified.
- The full-text source of truth is selected and verified.

Do not do before trigger:
- Do not use `retrieval_chunks` as the full-file read source.
- Do not expose cross-case file reads.
- Do not refactor general-agent tools for symmetry alone.

Review on 2026-05-19:
- Current `read_uploaded_file` is already available to general/default runtime when `runtime_file_ids` are passed.
- Current implementation reads KB-parsed uploads via `kb_documents`/`kb_chunks`, then falls back to `files.inline_context` for PDF files and direct inline extraction for non-PDF files.
- `clinical_event` routes through the general runner and can receive `input_files`; no code evidence found that it needs to auto-read an existing review case's files.
- Existing case runner paths read case files through `review_case_files`, `pdf_page`, `case_document_sections`, and case retrieval search.
- Conclusion: keep Deferred. Do not build a case-to-general full-text bridge until a concrete blocked product flow appears.

Strong guardrail:
- This item must not be restarted for architectural symmetry alone.
- If activated later, the first design question is the product flow and access boundary, not the storage implementation.
- `retrieval_chunks` remains disallowed as a full-text source even if a bridge is later built.

## L1 Patient Facts Field Expansion

Status: Completed for Pharmacy L1 v0; future field expansion Deferred

Decision:
Pharmacy L1 Core v0 was activated and implemented narrowly because upcoming pharmacy agents need a shared patient-fact substrate. This does not approve further L1 field expansion, extraction-prompt broadening, schemas, or database changes without a new explicit decision.

Why:
The previous decision remains true: do not add demographics, imaging results, medication phases, physical exam, or patient history as part of facts contract drift repair. However, broad pharmacy-agent work is now a real product trigger for designing the minimal medication-review L1 core.

Design artifact:
- `tasks/pharmacy-l1-core-v0-design-2026-05-19.md`
- `tasks/pharmacy-agent-fact-matrix-and-l1-field-backlog-2026-05-19.md`
- `tasks/pharmacy-l1-v0-implementation-gate-2026-05-19.md`
- `tasks/pharmacy-l1-v0-gate-measurement-2026-05-19.md`
- `tasks/pharmacy-l1-v0-readiness-followup-2026-05-20.md`

Current design decisions:
- Use controlled dual-write: keep current top-level `patient_facts_v2` fields for existing generic consumers while adding `patient_facts.pharmacy_core.*` for pharmacy-specific consumers after a dedicated pharmacy contract exists.
- Use the pharmacy agent fact matrix as the long-term upper-bound map; do not treat every matrix row as L1 v0 scope.
- The user confirmed the L1 v0 field contract candidate on 2026-05-19: `patient_basics`, `encounter_context`, `medication_orders`, `key_labs`, and limited pharmacy `missingness`.
- Do not mutate `generic_clinical_facts_contract_v1` into a pharmacy contract.
- Create a dedicated `pharmacy_l1_core_v0_contract` if implementation is approved.
- Use contract-aware path policy, not a global `pharmacy_core` whitelist: `patient_facts.pharmacy_core.*` is accepted only for skills that explicitly declare `pharmacy_l1_core_v0_contract`; validator/compiler APIs can treat multiple active contract ids as a union, but full mixed-contract authoring/persistence is not claimed in v0 while draft/version metadata still carries a single contract id.
- Define the final `pharmacy_core` projection point at the end of `extract_patient_facts`, after medication/lab normalization and before assigning `state["patient_facts"]`; persistence must remain a save operation, not a hidden transformation step.
- Post-extraction mutators must not change only one side of the dual-write pair.
- Track potential mutators such as `backend/app/nlp/medical_ner.py::enrich_patient_facts_with_ner`, which mutates `patient_facts["medications"]`.
- Do not persist L2-like `risk_context` signals in L1.
- Do not persist `medication_reconciliation` aggregate buckets in v0; derive views from `medication_orders[].phase/status` when needed.
- Keep `key_labs` as a flat evidence-backed list, not renal/hepatic/coagulation/infection buckets.
- Do not introduce `evidence_status`; v0 evidence support is determined by usable `source_refs`.
- A consumer must treat empty item-level `source_refs` as unsupported for evidence-bound conclusions and return `insufficient_info` or retrieve/cite raw evidence before making a non-`insufficient_info` finding.
- Keep v0 missingness limited to age, sex, weight, renal-function lab, and medication order core fields unless a launch target proves another missingness item is necessary.

Activation triggers:
- A target skill or product flow explicitly depends on the missing fields. This trigger is now met by the upcoming pharmacy-agent roadmap.
- First-class launch-target pharmacy agents are named from the matrix/backlog, and non-launch axes are explicitly left out of v0.
- A real sample set exists for regression testing.
- Clinical/pharmacist signoff is not an implementation or merge hard gate for Pharmacy L1 v0 by user decision on 2026-05-19; this does not certify clinical correctness.

Do not do before implementation confirmation:
- Do not broaden prompts opportunistically.
- Do not rename existing fields without compatibility.
- Do not imply full clinical completeness from partial fields.
- Do not add database columns for L1 fields.
- Do not introduce canonical facts shadow, HIS/LIS/PACS placeholders, MPI, raw payload storage, or a long-term `clinical_fact` table.
- Do not add `pharmacy_core.*` requirements to the generic clinical facts contract.
- Do not start extraction changes before the contract-aware validator plan is explicit.
- Do not start extraction changes before the final projection point and post-extraction mutator policy are explicit.
- Do not start extraction changes before measuring current `patient_facts_json` size distribution and expected growth.

Measurement note:
- Local `patient_facts_json` size distribution was measured on 2026-05-19.
- p95 is 91,051 bytes across 250 ready rows, so implementation must avoid unbounded evidence/quote duplication.
- Proxy projection growth after `pharmacy_core` was measured on 2026-05-19.
- Proxy result: added p95 is 33,439-45,542 bytes and projected total p95 is 118,110-129,309 bytes, depending on compact evidence-anchor scenario.
- The largest growth driver is lab volume, so `key_labs` must remain a selected medication-safety fact list rather than an unbounded copy of every `lab_results` row.
- Existing structured-data proxy measurement was completed on 2026-05-19.
- Proxy result: current data supports medication-order direction but does not already provide age/sex/weight, and renal-lab candidate coverage is 54/250 cases.
- Because representative deidentified PDFs are not currently available, the structured-data proxy is accepted as the pre-implementation extractability basis for narrow v0.
- Actual implementation projection was rerun locally on 2026-05-19 after P0 fixes against 252 current local ready structured-facts rows: added p95 is 29,587 bytes, projected total p95 is 110,349 bytes, selected `key_labs` p95 is 27 items per case, and consistency error cases are 0.
- True PDF extractability is not claimed; re-run with representative deidentified PDFs before clinical rollout or whenever such samples become available.

Completed implementation note:
- PR #332 merged the narrow Pharmacy L1 v0 substrate: dedicated pharmacy facts contract, contract-aware path validation, final `pharmacy_core` projection, NER post-projection mutation guard, focused tests, and gate documentation.
- The 2026-05-20 readiness follow-up keeps this substrate observable through the case-processing inspector and adds a non-blocking runtime consistency warning.
- Future L1 v0.x/v1 fields still require the matrix promotion rules. Do not treat the existence of `pharmacy_core` as approval to add more fields opportunistically.

## Canonical Facts Shadow

Status: Deferred

Decision:
Canonical facts, if introduced, must be additive shadow first. Do not replace `patient_facts_json`.

Why:
Canonical facts may be the right long-term direction, but current problems can be addressed without creating a new fact source. Introducing it too early risks schema churn.

Activation triggers:
- Facts contract drift is resolved or clearly scoped.
- There is at least one real structured-input need, such as table batch, HIS, LIS, or a manual event payload.
- A minimal canonical field set has clinical and engineering review.

Next action when activated:
- Define a V0 shadow schema and projector.
- Write both canonical shadow output and legacy `patient_facts_json`.
- Compare projection output with current legacy output before any read-path switch.

Do not do before trigger:
- Do not create a long-term `clinical_fact` table.
- Do not replace existing `patient_facts_json`.
- Do not backfill historical cases unless there is a clear consumer.

## HIS/LIS/PACS and MPI

Status: Explicitly Not Now

Decision:
Do not build HIS/LIS/PACS producers, MPI, raw payload storage, CDC, or long-term clinical fact tables from assumptions.

Why:
External clinical-system integration depends on a real deployment site, vendor interfaces, sample payloads, network/compliance constraints, and privacy decisions.

Activation triggers:
- A specific hospital/site and vendor interface are identified.
- Real interface documents or payload samples are available.
- PII, consent, audit, encryption, and retention requirements are agreed.

Do not do before trigger:
- Do not change `patient_id_masked` into a foreign key.
- Do not store raw external payloads without encryption and access-audit design.
- Do not add placeholder producer classes that no real interface uses.

## New Clinical Facts Schema

Status: Deferred

Decision:
Do not define a new broad clinical facts schema as part of the current cleanup.

Why:
A real schema must model medication orders, labs, imaging, diagnoses, procedures, timing, provenance, confidence, correction/versioning, and evidence anchors. That is clinical data modeling, not a narrow contract fix.

Activation triggers:
- Canonical shadow is activated.
- Real consumer queries are known.
- Clinical review ownership exists.

Do not do before trigger:
- Do not collapse all facts into generic `value`.
- Do not define code systems without source data.
- Do not claim source-independent facts unless provenance/evidence anchors are preserved.

## L2 Clinical Typing Rewrite

Status: Deferred

Decision:
Do not rewrite L2 into specialty registries, ICD-first typing, or LLM-as-judge yet.

Why:
The current L2 is narrow and stroke-biased, but the right replacement depends on the chosen fact model, clinical ownership, and target skills.

Activation triggers:
- A target non-stroke skill is blocked by current `clinical_typing`.
- Clinical ownership exists for typing rules or coding mappings.
- The team chooses between coded-fact first, registry fallback, and LLM-as-judge responsibilities.

Do not do before trigger:
- Do not create broad specialty registries without clinical signoff.
- Do not treat ICD-10 as sufficient for therapy context or missing-critical-info.
- Do not make L2 consume canonical facts until canonical shadow exists.

## L3/L4 Persistence and Caching

Status: Deferred

Decision:
Do not add persistence tables for `extension_facts` or cached `derived_views` yet.

Why:
Current L3/L4 are low-cost deterministic derivations and the cache keys are not fully specified. Persistence without correct hashes risks stale clinical state.

Activation triggers:
- L3/L4 computation cost or debugging need is proven material.
- Inputs and invalidation keys are defined, including facts contract, registry, section schema, source facts, builder version, and relevant skill config.

Do not do before trigger:
- Do not persist L3/L4 by only `case_id + case_version`.
- Do not assume L4 consumes L3 unless the implementation changes.
- Do not add tables just for observability if logging or inspector output is enough.
