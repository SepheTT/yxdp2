# Medical Method Creator Phase 1 Entry

Date: 2026-05-01

Status: lightweight entry point for Phase 1 task breakdown and implementation

## Start Here

This repository has a full Medical Method Creator plan, but Phase 1 must stay narrow.

Current active work:

```text
Phase 1: medication_analysis_case_review MVP
```

Phase 0 is complete. Phase 1 is in task breakdown / implementation preparation.

## Read Order

Read these files in order before changing code:

1. `tasks/medical-method-creator-roadmap-ledger.md`
2. `tasks/medical-method-creator-implementation-roadmap-v0.2-2026-05-01.md`
3. `tasks/medical-method-creator-ui-ux-plan-2026-05-01.md`
4. `tasks/medical-method-creator-phase1-handoff.md`
5. `.github/pull_request_template.md`

Optional background:

- `tasks/medical-method-creator-architecture-plan-2026-05-01.md`
- `tasks/portable-method-package-offline-deployment-plan-2026-05-01.md`

## Phase 1 Goal

Build one complete publishable vertical slice:

```text
Create medication analysis Method
→ preview method_readiness
→ persist V2 draft/runtime_bundle
→ run dry-run
→ produce method_run_assertion
→ approve/publish when evidence and assertion gates pass
```

UI work is part of Phase 1, not a later cleanup.

## First Implementation Tracks

Recommended first tracks:

1. Backend response contract:
   - `preview.method_readiness`
   - `dryrun.method_run_assertion`
   - readiness warning codes

2. UI entry cleanup:
   - Skill Studio clinical card
   - chart workbench positioning
   - obvious chart_qc-only copy cleanup

3. NL Authoring migration:
   - use `method_type + domain_variant` as the primary UI state
   - keep `applicable_review_type` only as a legacy alias

## Do Not Start Yet

Do not implement these in Phase 1:

- all medical method types
- portable package import/export
- hard LLM budget kill switch
- full capability marketplace UI
- insurance appeal hybrid runtime
- registry-first full expansion

## Required PR Discipline

Every implementation PR must:

- name the active phase
- state whether the ledger changed
- reference the UI/UX plan if UI is affected
- explain chart_qc compatibility impact
- report tests or dry-run validation

Use `.github/pull_request_template.md`.
