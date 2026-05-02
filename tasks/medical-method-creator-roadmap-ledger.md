# Medical Method Creator Roadmap Ledger

Last updated: 2026-05-02

Authoritative roadmap:

- `tasks/medical-method-creator-implementation-roadmap-v0.2-2026-05-01.md`
- `tasks/medical-method-creator-ui-ux-plan-2026-05-01.md`

Post-roadmap backlog:

- `tasks/medical-method-creator-post-roadmap-backlog-2026-05-03.md`

Historical discussion draft:

- `tasks/medical-method-creator-architecture-plan-2026-05-01.md`

## Current Phase

- active_phase: none
- next_phase: none
- last_review_date: 2026-05-03
- owner: project_owner_to_assign_before_phase7_task_breakdown
- status: post_roadmap_hardening_backlog_planned

## Phase Status

| Phase | Status | Entry Gate | Exit Gate | Blockers | Next Review |
|---|---|---|---|---|---|
| Phase 0: plan convergence | complete | - | v0.2.6 publish gate and field-key mapping accepted | no blocking review issues | complete |
| Phase 1: medication analysis MVP | complete | Phase 0 approved | medication analysis create→dry-run→publish + UI-1~UI-6 gates pass | no blocking review issues | complete |
| Phase 2: type openness view | complete | Phase 1 complete | draft-only/planned/candidate types visible | no blocking review issues | complete |
| Phase 3: minimal capability catalog | complete | Phase 2 complete | MVP capabilities cataloged with validator invariants in place | no blocking review issues | complete |
| Phase 4: LLM budget enforcement v1 | complete | stable audit task names | budget soft gate active for medication analysis | no blocking review issues | complete |
| Phase 5: second publishable type | complete | Phase 2/3 stable + Phase 4 budget soft gate | second non-QC type publishable | no blocking review issues | complete |
| Phase 6: hybrid method support | complete | two publishable types stable | insurance appeal-style hybrid method supported | no blocking review issues | complete |
| Phase 7: portable package | complete | runtime_bundle stable + demand-pull trigger | export/import/materialize/dry-run round trip | no blocking review issues | complete |
| Phase 8: registry-first full expansion | complete | multiple types stable | new type added mainly through registry+preset+contract+examples | no blocking review issues | complete |
| Phase 9: registry governance and release hardening | complete | Phase 8 complete | registry/capability governance UI with regression coverage | no blocking review issues | complete |

## Rules

1. Every implementation PR or task must name the active phase.
2. A phase cannot be marked complete unless its exit gate is satisfied.
3. Completing a phase requires setting the next active phase and next review date, unless the authoritative roadmap has no further phases; in that case set both to `none` and document the closure in the Decision Log.
4. Skipping or delaying a phase requires a written reason in this file.
5. Phase 7 remains tracked even though Portable Package is not part of Phase 1 MVP.
6. Changes to phase scope must update both this ledger and the authoritative roadmap.
7. Before Phase 1 starts, add an implementation PR template field named `Active Phase:` and require it in every Method Creator implementation PR.
8. Every implementation task must include a ledger check line: `Ledger updated: yes/no + reason`.
9. Phase 1 implementation tasks must declare whether they affect UI/UX. If yes, they must reference `tasks/medical-method-creator-ui-ux-plan-2026-05-01.md`.

## Decision Log

### 2026-05-01

- Accepted Claude's critique that the previous MVP was overloaded.
- Reframed the plan as a full roadmap with a narrow Phase 1.
- Chose `medication_analysis_case_review` as the first non-chart_qc publishable V2 method type.
- Kept `chart_qc_case_review` on the legacy-compatible path for Phase 1.
- Moved Portable Package out of Phase 1 and into Phase 7.
- Added explicit anti-forgetting ledger so later phases remain visible after Phase 1.

### 2026-05-01 v0.2.1 patch

- Raised weak-model shared prompt threshold to 5000 and limited 1200 chars to V2 method-authored prompts.
- Replaced non-existent Phase 1 capabilities with aliases mapped to existing `extract_patient_facts` / `extract_clinical_facts_v1`.
- Changed finding `status` into derived status, avoiding a new persisted field in Phase 1.
- Removed `critical` from Phase 1 risk levels.
- Added Phase 1 review-type routing rules for generic and disease-specific medication review inputs.
- Froze `method_run_assertion` and `source_ref` first-version schemas in the roadmap.
- Added task_name/audit normalization as a Phase 1 prerequisite.
- Added demand-pull trigger conditions for Phase 7 Portable Package.

### 2026-05-01 v0.2.2 focused patch

- Aligned `derived_status` mapping with post-normalization finding types and reasoning outcome values.
- Aligned LLM budget `counted_tasks` with real audit `task_name` values.
- Kept pipeline node labels separate from LLM audit task names.
- Marked Phase 0 gate as pass-ready and Phase 1 as ready for implementation preparation.

### 2026-05-01 v0.2.3 UI/UX patch

- Added `tasks/medical-method-creator-ui-ux-plan-2026-05-01.md`.
- Made UI/UX a Phase 1 parallel gate rather than a post-implementation polish task.
- Added requirements for Skill Studio entry clarity, NL Authoring terminology, readiness summary, dry-run assertion view, weak-model explainability, and visual/responsive checks.
- Updated Phase 1 ledger to require backend and UI/UX preparation together.

### 2026-05-01 v0.2.4 backend/UI coupling patch

- Added UI-1 through UI-6 directly to Phase 1 implementation scope.
- Added `preview.method_readiness` and `dryrun.method_run_assertion` response extensions to Phase 1 scope.
- Added readiness warning codes and chart_qc-only warning cleanup to Phase 1 scope.
- Added explicit cleanup for hard-coded `chart_qc_case_review` dry-run disabled copy.
- Added selector grouping, legacy review type hiding, chart workbench advanced-new dialog copy, invalidation matrix, and visual de-decoration rules.
- Added a real `.github/pull_request_template.md` requirement to Phase 1 preparation.

### 2026-05-01 v0.2.5 enum/field alignment patch

- Unified `support_status` to six values: `existing_supported`, `v2_mvp_supported`, `draft_only`, `planned`, `planned_hybrid`, `candidate`.
- Defined `method_type`, `domain_variant`, `legacy_review_type`, and `applicable_review_type` transition rules.
- Defined `preview.warnings` as compatibility fallback and `method_readiness.warnings` as the Phase 1 primary UI source, with dedupe rules.
- Clarified `STUDIO_SHORTCUTS` labels for "新建临床方法" and "管理临床方法".
- Clarified visual check PR filling expectations for the three viewport fields.
- Clarified that `capability_chain` is grouped into no more than 6 user-readable steps, with raw capability ids reserved for advanced/debug views.

### 2026-05-01 v0.2.6 focused gate patch

- Replaced ambiguous `publish_allowed` boolean semantics with `publish_gate`, `publish_allowed_now`, and `publish_blocked_reason`.
- Required `nl-author` Phase 1 UI state to key on `method_type + domain_variant`, not legacy `applicable_review_type`.
- Required backend readiness warnings to avoid double-emitting the same 4 readiness codes in top-level `preview.warnings`.
- Added inline visual-check filling guidance to `.github/pull_request_template.md`.

### 2026-05-01 Phase 1 closeout candidate

- Completed the `medication_analysis_case_review` Phase 1 vertical: preview readiness, NL routing, persisted medication draft, dry-run `method_run_assertion`, approve gate, publish gate, and assertion UI.
- Kept `chart_qc_case_review` on the legacy-compatible path, including its existing approve/publish behavior.
- Prepared UI-1 through UI-6 closeout with Skill Studio entry clarity, NL Authoring terminology cleanup, readiness summary, dry-run assertion view, chart workbench maintenance positioning, and responsive visual checks.
- Kept Phase 1 in closing state until the closeout PR is reviewed and merged; Phase 2 remains pending and no Phase 2 implementation starts in the closeout PR.

### 2026-05-02 Phase 1 complete / Phase 2 activated

- Confirmed the Phase 1 closeout PR merged to `main` with the medication analysis create→dry-run→publish vertical and UI-1 through UI-6 gates satisfied.
- Marked Phase 1 complete and moved the active phase to Phase 2: type openness view.
- Kept Phase 2 scope limited to task breakdown for registry/readiness-driven type openness; no Phase 3+ implementation is authorized by this ledger update.

### 2026-05-02 Phase 2 closeout candidate

- Added registry-driven type openness for draft-only, planned, planned_hybrid, and candidate method types.
- Opened non-MVP registered types for preview-only creation while keeping dry-run, approve, publish, runtime_bundle persistence, and DB schema unchanged.
- Added UI support-level display in NL Authoring so users can see which types are stable, MVP-supported, draft-only, planned, hybrid-planned, or candidate.
- Kept Phase 2 in closing state until the closeout PR is reviewed and merged; Phase 3 remains queued and no Phase 3 implementation starts in the Phase 2 closeout PR.

### 2026-05-02 Phase 2 complete / Phase 3 activated

- Confirmed the Phase 2 type openness PR merged to `main` with draft-only, planned, planned_hybrid, and candidate method types visible in NL Authoring.
- Confirmed non-MVP Phase 2 types remain preview-only: no dry-run, approve, publish, runtime_bundle persistence, or DB schema path was opened.
- Marked Phase 2 complete and moved the active phase to Phase 3: minimal capability catalog.
- Kept Phase 3 scope limited to MVP capability catalog visibility and validation; no Phase 4 budget enforcement or Phase 5 second publishable type is authorized by this ledger update.

### 2026-05-02 Phase 3 closeout candidate

- Added a minimal capability catalog for Phase 1 MVP runtime steps using Creator-facing display names while keeping `runtime_step` anchored to existing pipeline contracts.
- Wired preview readiness capability chains to rule-based recommendations with user-readable reasons and catalog validation.
- Added read-only NL Authoring display for catalog-backed capability labels without exposing raw capability ids to ordinary authors.
- Kept Phase 3 in closing state until the closeout PR is reviewed and merged; Phase 4 remains queued and no Phase 4 budget enforcement starts in the Phase 3 PR.

### 2026-05-02 Phase 3 complete / Phase 4 activated

- Confirmed the Phase 3 capability catalog PR merged to `main` with MVP runtime capabilities cataloged, rule-based recommendations in preview readiness, and validator invariants in place.
- Marked Phase 3 complete and moved the active phase to Phase 4: LLM budget enforcement v1.
- Kept Phase 4 first implementation scope limited to `llm_call_audit` aggregation and observability; no hard runtime kill switch, DB schema migration, or Phase 5 second publishable type is authorized by this ledger update.

### 2026-05-02 Phase 4 PR1 budget audit aggregation

- Added per-run LLM budget aggregation from `llm_call_audit` using the roadmap task-name categories and the shared logical-call / attempt / retry-inflation counting rules.
- Exposed dry-run actual budget summaries through `method_run_assertion` and kept preview estimates advisory only.
- Kept Phase 4 open after PR1; publish gate soft blocking and any runtime enforcement remain pending, with no hard kill switch or schema migration in this PR.

### 2026-05-02 Phase 4 PR2 budget soft gate

- Added the first Phase 4 soft gate by deriving `budget_exceeded` from the aggregated LLM budget categories for `medication_analysis_case_review`.
- Reused `method_run_assertion` as the single approve/publish decision point so medication analysis dry-run approval and publish are blocked when the soft budget is exceeded.
- Kept `chart_qc_case_review` on the existing gate with budget observation only, and kept hard runtime kill switch, DB schema migration, runtime_bundle changes, and Phase 5 second publishable type out of scope.

### 2026-05-02 Phase 4 complete / Phase 5 activated

- Confirmed the Phase 4 budget audit aggregation and budget soft gate PRs merged to `main` with CI passing and no blocking review issues.
- Marked Phase 4 complete with budget numbers reconciled through `method_run_assertion` and medication analysis approve/publish blocked by the soft gate when budget is exceeded.
- Kept runtime hard kill switch, DB schema migration, runtime_bundle changes, and Phase 5 second publishable type out of Phase 4.
- Moved the active phase to Phase 5: second publishable type.

### 2026-05-02 Phase 5 followup_plan publishable candidate

- Selected `followup_plan` as the second non-QC publishable type because the roadmap lists it as the first recommended Phase 5 candidate and it does not require hybrid scripts, artifact schemas, policy KB, or Portable Package support.
- Opened `followup_plan` through the existing V2 clinical-case runtime, generic clinical facts contract, `method_run_assertion`, and Phase 4 budget soft gate rather than adding a parallel runtime.
- Kept `personalized_medication_plan`, `insurance_audit`, `insurance_appeal`, `clinical_pathway_review`, and `custom_clinical_method` in preview-only/planned/candidate states.
- Kept DB schema, runtime_bundle persistence, hard runtime kill switch, and Phase 6 hybrid method support out of this Phase 5 PR.

### 2026-05-02 Phase 5 complete / Phase 6 activated

- Confirmed the Phase 5 `followup_plan` PR merged to `main` with CI passing and no blocking review issues.
- Marked Phase 5 complete after `followup_plan` became the second non-QC publishable type with preview, persist, dry-run assertion, approve, publish, budget soft gate, and V1 fallback safety covered.
- Kept `chart_qc_case_review` on the existing gate and kept `medication_analysis_case_review` on the Phase 4 budget soft gate with knowledge-evidence requirements unchanged.
- Moved the active phase to Phase 6: hybrid method support.
- Phase 6 should start by deciding the hybrid runtime contract for `insurance_appeal` and should not begin with DB schema, runtime_bundle persistence, Portable Package, or hard runtime kill-switch work.
- Phase 6 kickoff should also track the Phase 5 follow-ups: document `V2_RUNNER_CAPABILITY_ALLOWLIST` deployment expectations for `clinical_method`; derive frontend method-run-assertion metadata from backend registry payloads; move knowledge-evidence requirements into registry metadata; clarify legacy direct `review_types` API support for `followup_plan`; and add user-facing labels for `followup_plan` in legacy review displays.

### 2026-05-02 Phase 6 PR1 hybrid contract candidate

- Started Phase 6 with a contract-only `insurance_appeal` hybrid method slice rather than opening dry-run, approve, publish, DB schema, runtime_bundle persistence, or Portable Package paths.
- Defined the first `hybrid_method_bundle` contract shape around script compatibility scanning, policy/reference dependencies, and artifact outputs for appeal letter, evidence appendix, and structured findings.
- Kept `insurance_appeal` at `planned_hybrid` with `publish_gate=never`; the UI may explain the contract, but authors still cannot trial-run or publish it in PR1.
- Kept Phase 6 follow-up work for later PRs: actual script sandbox execution, policy KB dependency gate, artifact persistence schema, method-run assertion for hybrid outputs, and publish gate activation.

### 2026-05-02 Phase 6 PR2 hybrid gate groundwork candidate

- Confirmed the Phase 6 PR1 hybrid contract visibility slice merged to `main`.
- Added a label-rich hybrid gate readiness model for script compatibility scanning, policy-evidence dependency checks, and artifact-output completeness while keeping it read-only.
- Kept `insurance_appeal` at `planned_hybrid` with `publish_gate=never`; PR2 still does not open dry-run, approve, publish, DB schema, runtime_bundle persistence, script sandbox execution, or Portable Package paths.
- Added readiness/API/UI coverage for the gate groundwork, including validator-to-readiness warning wiring and responsive hybrid-panel checks across desktop, tablet, and mobile viewports.

### 2026-05-02 Phase 6 PR3 hybrid dry-run assertion candidate

- Confirmed the Phase 6 PR2 hybrid gate groundwork slice merged to `main`.
- Opened `insurance_appeal` for NL-authored draft persistence and authoring dry-run while keeping `publish_gate=never` and backend publish validation fail-closed.
- Added a hybrid `method_run_assertion` path that checks 病例证据, policy evidence, static hybrid contract issues, and required appeal artifacts (`appeal_letter`, `evidence_appendix`, `structured_findings`) before allowing dry-run approval.
- Added the `insurance_appeal_v1` default report template and hybrid runtime pipeline artifact persistence step without adding DB schema, runtime_bundle persistence, script sandbox execution, Portable Package support, or a production publish gate.
- Known PR3 simplification: policy evidence is approximated by auditable KB evidence links until PR4 introduces a policy-KB scoped marker/query; `insurance_appeal` publish must remain closed until that scope is real.

### 2026-05-02 Phase 6 PR4 policy KB scope candidate

- Confirmed the Phase 6 PR3 hybrid dry-run assertion slice merged to `main`.
- Replaced the PR3 policy-evidence approximation with a policy-KB scoped query that only counts evidence linked to KB documents marked by policy-like `doc_type` or `kb_tier`.
- Tightened hybrid artifact completeness so only final artifact statuses count as present, and runtime-persisted successful document outputs are stored as completed artifacts.
- Kept `insurance_appeal` publish closed while making the dry-run assertion wording consistently refer to 医保政策依据 now that the scoped query is real.

### 2026-05-02 Phase 6 PR5 hybrid polish candidate

- Confirmed the Phase 6 PR4 policy-KB scope slice merged to `main`.
- Limited hybrid artifact approval checks to artifacts from the active case-skill attempt, matching the runtime artifact read path and preventing superseded attempts from satisfying the gate.
- Added policy-scope regression coverage for `kb_tier='policy'`, direct `kb_chunk_id`, and `source_chunk_id` evidence links.
- Kept `insurance_appeal` publish closed while aligning admin/UI wording on 医保政策依据 and updating the stale KB upload metadata schema to allow `doc_type='policy'`.

### 2026-05-02 Phase 6 closeout / Phase 7 activated

- Confirmed the Phase 6 PR5 hybrid polish slice merged to `main` with regression and chart-qc CI passing.
- Closed the remaining Phase 6 review carryovers: policy doc-type alias coverage, user-facing artifact status labels, unknown hybrid gate status fallback wording, and documentation of the retained KB upload metadata schema.
- Marked Phase 6 complete after the `insurance_appeal` hybrid path reached preview, persistence, dry-run assertion, approval, scoped policy evidence checks, active-attempt artifact checks, and publish fail-closed coverage.
- Activated Phase 7 for Portable Package planning; Phase 7 should start with package schema / manifest contract work before import/materialize runtime behavior.

### 2026-05-02 Phase 7 PR1 portable package contract candidate

- Added the first Portable Package contract slice for `skill.pkg.json`, package file checksums, package hash computation, and required Medical Method package files.
- Kept PR1 pure and schema-only: no export endpoint, import/materialize behavior, DB schema, publish gate, runtime bundle persistence changes, or Phase 8 registry expansion.
- Established the v1 manifest/checksum validators that later Phase 7 PRs must reuse for export, import dependency checks, and round-trip validation.

### 2026-05-02 Phase 7 PR2 portable package export candidate

- Added a service-layer exporter that builds a contract-valid portable Medical Method package file set and `.skill.zip` bytes from an existing skill/version.
- Included source JSON, compiled runtime/authoring bundles, dependency manifests, generated `SKILL.md`, `skill.pkg.json`, and `checksums.json`.
- Kept PR2 out of HTTP/API, local import/materialize, DB schema, publish gate, and Phase 8 scope; later PRs must wire this service into admin export and import flows.

### 2026-05-02 Phase 7 PR3 portable package import/materialize candidate

- Extended local package import to detect `portable-skill-package/v1` manifests and record the portable validation report in package compatibility metadata.
- Materialized valid portable method packages back into draft skill versions with runtime bundle, authoring bundle, reasoning schema, facts/report contracts, launch/compiled artifacts, source doc ids, method version, and method compile hash restored.
- Kept imported portable packages unpublished with dry-run approval cleared; publish still requires the existing target-environment dry-run and publish gates.

### 2026-05-02 Phase 7 PR4 export API and round-trip regression candidate

- Added a portable package download endpoint for a specific skill version, guarded by the existing skill export policy and returning `.skill.zip` bytes plus the package hash header.
- Added service-level round-trip coverage for export → local import → materialize draft, including the target-environment unpublished/dry-run-reset invariants.
- Kept publish behavior unchanged; imported packages still depend on target-environment dry-run approval and existing publish gates before any production publish.

### 2026-05-02 Phase 7 complete / Phase 8 activated

- Confirmed the Phase 7 Portable Package slices cover the v1 package contract, export service, import/materialize draft path, export endpoint, and export → import → materialize regression.
- Closed the stacked review blockers before closeout: portable export now reads the real `kb_documents` schema fields for dependency metadata, and Phase 7 portable package tests are part of the Case Platform V1/V1.5 regression module list.
- Marked Phase 7 complete with the target-environment safety invariant intact: imported packages materialize as drafts, clear dry-run approval, and rely on existing publish gates.
- Activated Phase 8 for registry-first expansion; Phase 8 should start with a small type-addition plan that proves new types can be added mainly through registry, presets, contracts, examples, and regression coverage.

### 2026-05-02 Phase 8 PR1 registry-first expansion planning

- Selected `stroke_medication_review` as the first Phase 8 registry-first pilot because it already exists as a medication-analysis domain variant and can prove expansion without introducing a new runtime pipeline.
- PR1 is planning-only: no registry behavior changes, DB schema, runtime bundle changes, publish gate changes, capability admin UI, type registry admin UI, or new Phase 8 method type activation.
- Planned PR2 scope: make `stroke_medication_review` persistable and publishable through existing `medication_analysis_case_review` method type, facts contract, method-run assertion, budget soft gate, and publish-gate paths.
- Planned PR3 scope: add stroke-focused golden examples and regression coverage proving the new domain variant is enabled mostly through registry, preset, contract, examples, and tests.
- Planned closeout scope: mark Phase 8 complete only after the registry-first pilot reaches preview → persist → dry-run → approve → publish with chart_qc, medication_analysis, followup_plan, insurance_appeal, and Portable Package regressions intact.

### 2026-05-02 Phase 8 PR2 stroke registry-first pilot

- Opened `stroke_medication_review` as the first registry-first domain-variant pilot: it now remains `method_type=medication_analysis_case_review` while persisting and publishing with `applicable_review_type=stroke_medication_review`.
- Reused the existing medication-analysis facts contract, section/report presets, V2 capability chain, method-run assertion, knowledge-evidence requirement, LLM budget soft gate, approve path, and publish gate.
- Kept `pneumonia_medication_review`, `ppi_medication_review`, and `antibiotic_medication_review` as preview-only domain variants pending later Phase 8 slices.
- Scope intentionally excludes new DB schema, runtime bundle changes, new capability admin/type-registry UI, hard runtime kill switches, or any Phase 9 work.

### 2026-05-02 Phase 8 PR3 stroke golden regression candidate

- Added a ready synthetic stroke secondary-prevention NL Authoring fixture that exercises the registry-first pilot with onset/imaging, antiplatelet, statin, atrial-fibrillation, bleeding-risk, and evidence-binding signals.
- Added regression coverage proving the golden stroke prompt routes to `method_type=medication_analysis_case_review` while persisting as `applicable_review_type=stroke_medication_review`, reusing the medication-analysis presets and assertion gates.
- Closed the PR2 review P3 UX follow-up by giving `domain_variant_registry_pilot` a dedicated readiness warning copy and frontend warning-code type.
- Kept Phase 8 PR3 out of DB schema, runtime bundle changes, new capability/admin UI, new method activation beyond stroke, and Phase 9 work.

### 2026-05-02 Phase 8 complete / roadmap closed

- Confirmed the Phase 8 stroke registry-first pilot reached the planned closeout gate: preview, persist, dry-run, approve, publish, budget soft gate, knowledge-evidence assertion, and publish-gate coverage all run through existing medication-analysis infrastructure while persisting as `stroke_medication_review`.
- Confirmed the Phase 8 golden regression PR added a ready synthetic stroke secondary-prevention fixture and moved the skill-normalizer / Phase 8 / NL Authoring regression modules into the Case Platform regression script.
- Marked Phase 8 complete with chart_qc, medication_analysis, followup_plan, insurance_appeal, and Portable Package paths left intact.
- At Phase 8 closeout, the authoritative roadmap had no Phase 9. Remaining full-expansion ideas such as additional domain variants, capability admin UI, and type registry admin UI were future backlog and required a new roadmap/ledger activation before implementation could start.

### 2026-05-02 Phase 9 registry governance planning candidate

- Activated Phase 9 after the original Phase 0-8 roadmap completed, using a new roadmap entry rather than extending Phase 8 by stealth.
- Selected read-only registry/capability governance and release hardening as the next phase because method type registry, capability catalog, readiness, method-run assertion, and Portable Package metadata are now central enough to need admin audit surfaces.
- Planned Phase 9 PRs: PR1 planning/activation, PR2 Type Registry governance UI, PR3 Capability Catalog governance UI, and PR4 release hardening / docs / closeout.
- Scope intentionally excludes mutable registry editing, new domain variant activation, DB schema changes, runtime bundle mutation, sandbox execution, hard runtime kill switches, and changes to chart_qc, medication_analysis, followup_plan, insurance_appeal, or Portable Package behavior.

### 2026-05-02 Phase 9 PR2 type registry governance candidate

- Added an admin-only, read-only Type Registry governance surface for auditing support status, publish gates, draft persistence, method-run assertion, knowledge-evidence requirements, facts contracts, capability type, phase, and next action.
- Extended the existing method-types payload with `knowledge_evidence_required` as read-only metadata so the governance view can show evidence requirements without duplicating backend registry logic.
- Kept ordinary NL Authoring author flows unchanged; raw registry identifiers are shown only on the admin governance route.
- Scope intentionally excludes mutable registry editing, new domain variant activation, DB schema changes, runtime behavior changes, publish gate changes, capability governance, and Phase 10 work.

### 2026-05-02 Phase 9 PR3 capability catalog governance candidate

- Added an admin-only, read-only Capability Catalog governance surface for auditing capability IDs, runtime steps, applicable method types, inputs/outputs, evidence behavior, weak-model notes, and catalog validation status.
- Extended the existing capabilities payload with `validation_status` and `validation_issues` as read-only metadata derived from the backend catalog validator.
- Linked Type Registry and Capability Catalog governance surfaces together while keeping ordinary NL Authoring author flows unchanged.
- Scope intentionally excludes capability editing, registry mutation, new domain variant activation, DB schema changes, runtime behavior changes, publish gate changes, and Phase 10 work.

### 2026-05-02 Phase 9 complete / registry governance closed

- Confirmed Phase 9 delivered read-only admin governance for Method Type Registry and Capability Catalog without adding mutable editors, new domain variants, DB schema changes, runtime behavior changes, publish gate bypasses, sandbox execution, Portable Package changes, or Phase 10 work.
- Kept governance metadata sourced from existing backend registries and validators: `knowledge_evidence_required` for method types plus `validation_status` / `validation_issues` for capabilities.
- Added release hardening by keeping skill-normalizer and capability catalog backend tests in the Case Platform regression script and adding desktop/tablet/mobile Playwright smoke coverage for both governance surfaces.
- Marked Phase 9 complete with ordinary NL Authoring author flows unchanged; any future writable registry/admin work requires a new roadmap and ledger activation.

### 2026-05-03 Post-roadmap hardening backlog planning

- Added `tasks/medical-method-creator-post-roadmap-backlog-2026-05-03.md` to track small post-closeout hardening items without activating Phase 10 or reopening Phase 9.
- Initial backlog items are limited to structured capability catalog validation issues, mobile horizontal-scroll hints for governance tables, raw-status fallback wording, and optional review artifact status labels.
- Kept `active_phase` and `next_phase` as `none`; this backlog does not authorize mutable registry/capability editors, new domain variants, DB schema changes, runtime behavior changes, publish-gate changes, sandbox execution, Portable Package behavior changes, or new phase work.
