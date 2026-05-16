# 病历质控0516 Hybrid Package Plan

Date: 2026-05-16

## 0. Decision

Create a new skill, `病历质控0516`, as a package-backed Chart-QC clinical-case skill.

The intended architecture is hybrid:

- Formal QC: deterministic/package rules for document presence, section roles, timestamps, signatures, required fields, consent/procedure chains, order/report/nursing cross-checks, and evidence-binding structure.
- Semantic QC: keep LLM reasoning for content sufficiency, clinical rationale quality, narrative consistency, and other meaning-level judgments.

This uses `PPI 表格批量点评` as the package lifecycle reference, not as the runtime adapter reference.

Hard decisions before implementation:

- Use a new package id: `canonical-chart-qc-0516-package`.
- Do not supersede or mutate `canonical-chart-qc-0514-package` in this plan.
- PR1 must clone the current published `病历质控0514` runtime payload first; no semantic or deterministic behavior change is allowed in PR1.
- PR4 proves external API readiness only. Creating a live exposure requires a separate operator-approved action.

## 1. Current Code/DB Facts

Verified on 2026-05-16:

- `PPI 表格批量点评`
  - DB published skill: `59cbeef4-3b3a-431c-a314-eb18b4ef4d16`
  - Published version: `fabf4d12-42dc-4f3c-8070-d86215f13c80`
  - `runtime_adapter = clinical_table_batch`
  - `package_id = canonical-ppi-table-batch-package`
  - Repo package path: `backend/app/chart_platform/method_packages/ppi_table_batch_v1/`
  - This is the reference for package structure, checksums, canonical repo asset placement, UI package browsing, and publish provenance.

- `病历质控0514`
  - DB published skill: `6be6d766-3256-4128-9749-39808aaddf08`
  - Published version: `7ff2b03e-430f-4977-b6a4-20e56aafb7ae`
  - `runtime_adapter = clinical_case`
  - `capability_type = chart_qc`
  - `package_id = NULL` on the current published version
  - Current published runtime has 35 reasoning units, `max_parallel = 2`, and 10 units with `json_stability_contract`.
  - Current published method hash: `fed9007e2aa880559a7169685e184fee156425bb01955a498959a183d94da14d`

- Existing repo package `backend/app/chart_platform/method_packages/chart_qc_0514_v1/`
  - Exists, but is not equivalent to current published `病历质控0514`.
  - Its `source/reasoning_schema.json` is an older coarse schema with `units` rather than the current 35 `reasoning_units`.
  - Its compiled rule ids differ from the current published compiled rules.
  - It must not be directly republished over the current skill.

- External API readiness
  - Existing enabled profile: `chart_qc.clinical_case.single_pdf.v1`
  - Adapter: `case_review_pdf`
  - Input: exactly one PDF
  - Current `病历质控0514` published version already has explicit external interface metadata and readiness status `ready`.
  - Readiness payload must be rechecked before PR4 and should include `status=ready`, `contract_source=explicit`, `profile.materialization_status=present`, `blockers=[]`, and implemented adapter `case_review_pdf`.

## 2. Goals

1. Create a new `病历质控0516` skill without breaking or overwriting `病历质控0514`.
2. Make `病历质控0516` package-backed from the start.
3. Keep runtime shape as Chart-QC clinical-case:
   - `product_id = chart_qc_case_review`
   - `capability_type = chart_qc`
   - `runtime_adapter = clinical_case`
   - input = one PDF
4. Preserve the current stable operational improvements from `病历质控0514`:
   - `max_parallel = 2`
   - JSON stability contracts
   - segment/reasoning retry audit metadata behavior
   - progress/cancel semantics
5. Introduce a formal-vs-semantic split:
   - formal QC deterministic subset first
   - semantic QC LLM reasoning preserved
6. Keep external API compatibility with `chart_qc.clinical_case.single_pdf.v1`.

## 3. Non-Goals

- Do not convert Chart-QC to `clinical_table_batch`.
- Do not accept Excel/CSV for `病历质控0516`.
- Do not replace all semantic/meaning-level reasoning with scripts.
- Do not reuse `chart_qc_0514_v1` blindly as the source of truth.
- Do not enable `max_parallel = 3` or `max_parallel = 4`.
- Do not mutate the current published `病历质控0514` while creating `病历质控0516`.
- Do not claim full deterministic compliance coverage for all chart-QC rules in V1.

## 4. Target Package Layout

Proposed canonical package:

`backend/app/chart_platform/method_packages/chart_qc_0516_v1/`

Required files:

- `SKILL.md`
- `skill.pkg.json`
- `checksums.json`
- `source/skill_config.json`
- `source/input_contract.json`
- `source/parser_preset.json`
- `source/section_schema.json`
- `source/facts_contract.json`
- `source/rule_pack.json`
- `source/reasoning_schema.json`
- `source/report_template.json`
- `source/known_limits.md`
- `compiled/compiled_dsl.json`
- `compiled/runtime_bundle.json`
- `compiled/authoring_bundle.json`
- `compiled/launch_contract.json`
- `dependencies/capabilities.json`
- `dependencies/runtime_dependencies.json`
- `dependencies/kb_dependencies.json`
- `dependencies/package_dependency_report.json`
- `examples/chart_qc_0516_sample_001.input.json`
- `expected_outputs/chart_qc_0516_sample_001.expected.json`
- `signoff/clinical_signoff.json`

The source of truth for V1 should be generated from the current published `病历质控0514` payload, then adjusted into a package-backed `0516` identity. Use `skill_versions` source columns such as `reasoning_schema_json`, `runtime_bundle_json`, `authoring_bundle_json`, `compiled_dsl_json`, and `launch_contract_json`; do not generate PR1 from a service-layer intermediate projection. Do not start from the stale `chart_qc_0514_v1` package without a field-by-field diff.

PR1 examples and expected outputs may be PHI-free stubs. If they are stubs, `SKILL.md` must label them as stubs and say real PHI-bearing examples are deferred. This package intentionally follows the current PPI package structure and does not introduce a separate `_TermsLock-v1.md` artifact in PR1.

## 5. Formal QC V1 Scope

Formal deterministic rules may include:

- Required document/section existence.
- Required section role mapping.
- Timestamp presence and order checks.
- Admission record timeliness.
- First progress note timeliness.
- Attending/superior physician round note presence.
- Surgery/anesthesia/consent chain presence and ordering.
- Order/report/nursing record existence cross-checks.
- Required field completeness for structured/pattern-detectable fields.
- Evidence quote existence and location binding.

Formal deterministic rules must not infer clinical meaning beyond explicitly extracted structured facts and document evidence.

## 6. Semantic QC V1 Scope

Keep LLM reasoning for:

- Diagnosis basis sufficiency.
- Differential diagnosis adequacy.
- Treatment-plan narrative quality.
- Content that may be present but clinically empty/template-like.
- Cross-document semantic consistency where deterministic fields are insufficient.
- Any judgment requiring medical language understanding rather than timestamp/section/field checks.

LLM output must remain evidence-backed. PR1/PR2/PR3 must preserve the current JSON stability contract version `2026-05-15-v1`; any stricter successor belongs to PR5+ after the package-backed baseline is stable.

## 7. PR Plan

### PR1: Package Skeleton And Snapshot Export

Create `chart_qc_0516_v1` package skeleton from the current published `病历质控0514` version.

Acceptance:

- New package files exist under `backend/app/chart_platform/method_packages/chart_qc_0516_v1/`.
- `skill_packages` has a row for `canonical-chart-qc-0516-package` with `bundle_root_path` pointing at the new package directory.
- `canonical-chart-qc-0516-package` does not already exist before PR1 execution.
- `skill.pkg.json` declares `product_id = chart_qc_case_review` and `runtime_adapter = clinical_case`.
- `source/reasoning_schema.json` preserves the current 35 reasoning units and `max_parallel = 2`.
- JSON stability contract units are preserved.
- `compiled/runtime_bundle.json` and `compiled/authoring_bundle.json` are internally consistent.
- `checksums.json` covers package files.
- `dependencies/kb_dependencies.json` references only DB-visible KB documents or explicitly records that no production KB dependency is frozen in PR1.

Validation:

- JSON schema/load smoke for all package JSON files.
- Diff report against current published `病历质控0514` runtime payload using these equivalence dimensions:
  - `reasoning_schema.reasoning_units` count is 35.
  - `reasoning_schema.reasoning_units[*].unit_id` set is identical.
  - `reasoning_schema.max_parallel = 2`.
  - JSON stability contract unit ids and contract payloads are identical.
  - `compiled_dsl.rules` set is semantically equivalent by stable rule id, `emits_finding`, and `severity`.
  - `section_schema`, `parser_preset`, `facts_contract`, `launch_contract`, `runtime_bundle`, and `authoring_bundle` are hash-compared or have an explained semantic diff.
  - Existing retry/audit/progress/cancel metadata fields are preserved where present in the published payload.
- Method hash policy:
  - It is acceptable for package-generated `method_compile_hash` to differ from current bare hash `fed9007e2aa880559a7169685e184fee156425bb01955a498959a183d94da14d`.
  - If it differs, PR1 must explain whether the difference is serialization/provenance-only or semantic.
  - Prefer `sha256:<hex>` format for the new package-backed version unless current publish gates require the legacy bare-hex format.
  - If publish gates reject `sha256:<hex>`, open a P1 follow-up to fix or document the gate behavior; do not silently fall back to bare hex without review.
- Confirm old `chart_qc_0514_v1` is not used as a replacement source without explicit diff.

### PR2: Formal QC Deterministic Subset

Add a deterministic formal-QC subset inside the package and runtime bundle.

Prerequisite:

- Before code changes, add a short architecture note under `tasks/` choosing the deterministic execution point.
- The note must choose one of:
  - a new graph node before LLM reasoning,
  - `run_reasoning_units` short-circuit for units marked deterministic,
  - a prescription-review-style deterministic engine adapted for Chart-QC.
- The note must explain how deterministic findings are merged with LLM findings and how evidence requirements stay fail-closed.

Acceptance:

- Formal rules are explicitly marked deterministic.
- Formal rules only use structured facts, section metadata, timestamps, and evidence references.
- Semantic LLM units remain unchanged except for wiring/merge fields.
- Deterministic findings use the same finding/evidence/report schema as LLM findings.

Validation:

- Unit tests for at least:
  - missing required section
  - late admission record
  - missing consent before surgery/procedure
  - order/report/nursing evidence chain missing
- No semantic unit is removed in this PR.

### PR3: Create And Publish `病历质控0516`

Materialize a new skill from the package.

Acceptance:

- New skill name: `病历质控0516`
- New skill id is distinct from `病历质控0514`.
- Skill row has:
  - `capability_type = chart_qc`
  - `skill_scope = case`
  - `execution_profile = medical_strict`
- Published skill_version row has:
  - `package_id = canonical-chart-qc-0516-package`
  - `runtime_adapter = clinical_case`
  - `runtime_mode = default`
  - `is_published = 1`
- Package manifest has:
  - `product_id = chart_qc_case_review`
  - `method_type = chart_qc_case_review`
  - `runtime_adapter = clinical_case`
- Package files are visible through the package UI.
- `病历质控0514` remains unchanged and runnable.

Validation:

- Package detail page shows package content.
- Skill workbench routes to the chart/clinical-case editor, not table-batch.
- Publish readiness passes.
- Local DB query proves the published version is package-backed:
  - `SELECT DISTINCT runtime_mode FROM skill_versions WHERE skill_id = '6be6d766-3256-4128-9749-39808aaddf08';` before PR3, to confirm the 0514 baseline uses `default` or to update this plan if it does not.
  - `SELECT s.capability_type, s.skill_scope, s.execution_profile FROM skills s WHERE s.skill_id = <0516_skill_id>;`
  - `SELECT package_id, runtime_adapter, runtime_mode, is_published FROM skill_versions WHERE skill_version_id = <0516_version_id>;`
  - `SELECT package_id, bundle_root_path, import_status FROM skill_packages WHERE package_id = 'canonical-chart-qc-0516-package';`

### PR4: Flow Smoke And External API Readiness

Run flow validation and external readiness against `病历质控0516`.

Acceptance:

- Full PDF flow succeeds on a real or approved synthetic case.
- Cancel flow converges to `cancelled`.
- External readiness returns `ready` for `chart_qc.clinical_case.single_pdf.v1` with:
  - `contract_source = explicit`
  - `profile.materialization_status = present`
  - `blockers = []`
  - implemented `case_review_pdf` adapter
- API contract accepts exactly one PDF.
- Readiness payload includes the resolved `skill_id`, resolved `skill_version_id`, file policy, and contract fields that a later operator-approved exposure must pin to.
- No live external exposure is created in PR4.

Validation:

- `scripts/chart_qc_flow_validation.py --chart-qc-skill-id <0516_skill_id>` for full/cancel/cross-skill smoke where applicable.
- External readiness endpoint check, including `contract_source`, `profile.materialization_status`, `blockers`, and adapter implementation status.
- Optional external facade validation/dry-run only if it does not create a live exposure.

## 8. API Plan

`病历质控0516` should be API-openable through the existing Chart-QC profile:

- Profile: `chart_qc.clinical_case.single_pdf.v1`
- Adapter: `case_review_pdf`
- Caller supplied:
  - `input.case_name`
  - `input.patient_id_masked`
  - `input.patient_context`
  - one PDF file
- Admin fixed:
  - `skill_id`
  - `skill_version_id`
  - `selected_skill_ids`
  - `kb_doc_ids`

For Chart-QC clinical-case exposure, `selected_skill_ids` should normally equal `[skill_id]` or an explicitly documented empty equivalent; do not expand this into a multi-skill PPI-style configuration surface without a concrete need.

For external users, expose a stable version rather than "latest published". If the skill is updated later, create a new exposure or explicit version migration.

API safety requirements before exposure:

- Version pinning:
  - Exposure must pin `skill_version_id`.
  - Do not bind external callers to "latest published".
  - Version migration must be a separate operator action with an audit note.
- Tenant binding:
  - Exposure must be bound to a concrete `tenant_id` unless explicitly approved as global.
  - API keys are tenant-scoped.
- KB freezing:
  - `kb_doc_ids` must be fixed in the exposure runtime options.
  - Changing `kb_doc_ids` after exposure creation requires operator approval and an audit note.
- Quota and in-flight control:
  - Define per-tenant max in-flight Chart-QC runs before exposure goes live.
  - Define rate limit or queue limit appropriate for 10-20 minute PDF runs.
  - Use recent validation pack wall-clock data, such as the PR #314 full-flow duration around 15 minutes, as the initial sizing anchor rather than inventing limits from zero.
- Timeout and cancel:
  - External caller documentation must state request timeout expectations.
  - Cancel endpoint must be available and documented.
  - Cancel semantics remain best-effort while active OCR/LLM calls are running.
- PHI/PII boundary:
  - Request logs must not persist local file paths or raw PDF text outside approved artifacts.
  - API response examples must use masked patient identifiers.
  - Retention/audit policy for uploaded PDFs and generated artifacts must be named before production exposure.

## 9. Safety Gates

- Do not publish if package diff drops any current JSON stability contract from `病历质控0514`.
- Do not publish if `max_parallel` changes from 2.
- Do not publish if current published `病历质控0514` behavior cannot be reproduced at package snapshot level.
- Do not publish if deterministic formal rules emit findings without evidence.
- Do not publish if semantic LLM units lose their diagnostics/retry/audit metadata.
- Do not expose API if external readiness is not `ready`.
- Do not expose API if package provenance is missing or stale.
- Do not expose API unless all exposure controls are documented:
  - `tenant_id`
  - pinned `skill_version_id`
  - fixed `kb_doc_ids`
  - rate/in-flight limit
  - timeout/cancel note
  - PHI retention policy

## 10. Open Questions For Review

Closed before implementation:

- `canonical-chart-qc-0516-package` is a new package id.
- PR1 initially clones all 35 current `病历质控0514` reasoning units.
- PR4 proves readiness only; external exposure creation is left to an operator-approved action.

Still open for PR2 review:

1. Should formal deterministic findings be tagged with a dedicated `checker_type=formal_qc` for UI filtering?
2. Which current 8 compiled aggregate rules should own the deterministic formal subset?
3. Which deterministic execution point should the PR2 architecture note choose? This question is closed by the PR2 prerequisite architecture note before PR2 code begins.

## 11. Recommended First Step

Start with PR1 only.

Do not implement the deterministic subset until the package snapshot has been reviewed and proven equivalent to the current `病历质控0514` published runtime payload.

## 12. 0514 Coexistence And Sunset

`病历质控0514` remains the baseline until `病历质控0516` passes package snapshot equivalence, flow smoke, and external readiness.

Rules:

- Do not auto-rebind historical `review_runs` or `case_skill_runs` from 0514 to 0516.
- Do not delete or unpublish 0514 in this plan.
- If 0516 becomes the preferred skill, create a separate deprecation plan for 0514 with:
  - UI labeling changes,
  - external exposure migration notes,
  - historical run readback verification,
  - operator rollback procedure.
