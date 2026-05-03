# Medical Method Creator Phase 1 Handoff

Date: 2026-05-01

Status: handoff note for a new worktree or a new AI coding session

## Current Decision Version

Use the v0.2.6 plan.

Authoritative files:

- `tasks/medical-method-creator-implementation-roadmap-v0.2-2026-05-01.md`
- `tasks/medical-method-creator-ui-ux-plan-2026-05-01.md`
- `tasks/medical-method-creator-roadmap-ledger.md`

The older architecture file is retained as discussion history. If it conflicts with the v0.2.6 roadmap, follow the roadmap.

## Current Phase

```text
Phase 1: medication_analysis_case_review MVP
```

The goal is not to open every medical type. The goal is to prove one non-chart_qc vertical slice end to end.

## Key Decisions Already Made

1. `chart_qc_case_review` remains on its existing stable path.
2. `medication_analysis_case_review` is the only Phase 1 V2 publishable method type.
3. Stroke, pneumonia, PPI, and antibiotic medication reviews are Phase 1 `domain_variant`s under medication analysis, not independent publishable method types.
4. `method_type + domain_variant` is the Phase 1 UI primary key.
5. `applicable_review_type` is a legacy preview alias only.
6. `publish_gate` is type-level policy:
   - `existing_gate`
   - `after_dryrun`
   - `never`
7. Current publish availability must use:
   - `publish_allowed_now`
   - `publish_blocked_reason`
8. `method_readiness.warnings` is the Phase 1 UI primary warning source.
9. The four readiness warning codes must not be duplicated into top-level `preview.warnings`.
10. `capability_chain` must be grouped into no more than 6 user-readable steps.

## First Backend Slice

Start with the smallest backend contract work that unblocks UI:

1. Add/derive `preview.method_readiness`.
2. Add/derive `dryrun.method_run_assertion`.
3. Emit readiness warning codes:
   - `method_type_not_publishable`
   - `domain_variant_not_optimized`
   - `facts_contract_missing`
   - `weak_model_risk`
4. Stop showing chart_qc-only unsupported wording for medication analysis.
5. Keep existing chart_qc approve/publish gate unchanged.

## First UI Slice

UI can start in parallel where it does not depend on new backend fields:

1. `/skill-studio`
   - primary action: new clinical method
   - secondary action: manage existing methods

2. chart workbench
   - position it as advanced maintenance/debugging
   - explain that the default `chart_qc_inpatient_v1` preset is a chart_qc advanced template

3. NL Authoring visible copy
   - remove chart_qc-only guidance
   - rename review type language to method type + domain variant
   - remove PR2-era authoring copy

UI-3 and UI-4 should wait for backend response fields unless implemented with explicit mock fixtures.

## Regression Guardrails

Do not break:

- existing chart_qc skill creation
- existing chart_qc dry-run approve path
- runtime bundle dual-read fallback
- evidence guardrail for non-`insufficient_info` findings
- LLM audit task_name accounting

## Good First Task Cards

Suggested first task cards:

1. Backend: implement `method_readiness` response contract for NL preview.
2. Backend: implement `method_run_assertion` response contract for medication analysis dry-run.
3. UI: Skill Studio entry correction and chart workbench positioning.
4. UI: NL Authoring terminology cleanup and selector method_type/domain_variant state migration.

## Out Of Scope For Phase 1

- full medical type registry expansion
- second publishable type
- insurance appeal hybrid runtime
- portable zip export/import
- hard budget enforcement
- full capability catalog management UI

## Suggested New Worktree Prompt

```text
Please read tasks/medical-method-creator-phase1-entry.md first.
Then read the v0.2.6 roadmap, UI/UX plan, and roadmap ledger.
The goal is Phase 1 implementation preparation for medication_analysis_case_review only.
Do not reopen architecture debate unless code proves a blocker.
Do not implement Phase 2-8.
```
