# Pharmacy L1 v0 Readiness Follow-up - 2026-05-20

This is a narrow post-merge readiness follow-up for PR #332.

## Purpose

Make the merged Pharmacy L1 v0 substrate observable and guarded before building more pharmacy agents.

This is not a field-expansion plan.

## Scope

Do now:
- Surface a compact `pharmacy_core_summary` in the case-processing structured-facts inspector.
- Add a runtime warning when final `patient_facts.pharmacy_core` drifts from top-level medication or lab facts.
- Keep the warning non-blocking; this is an observability guard, not a clinical validation gate.

Do not do:
- Do not add new Pharmacy L1 fields.
- Do not add canonical facts, HIS/LIS/PACS, MPI, raw payload storage, or a `clinical_fact` table.
- Do not implement PPI five-dimensional judgment in L1.
- Do not add `evidence_status`.
- Do not change the existing `pharmacy_l1_core_v0_contract` shape.

## Follow-up Backlog

Keep these as later activation items:
- Studio/frontend contract selection or backend inference for pharmacy contract ids.
- Full multi-contract authoring/persistence once draft/version metadata can carry multiple contract ids.
- Stable deterministic ids for medication/lab items if cross-run diffs become a product need.
- Representative deidentified PDF extractability measurement when samples are available.
- The first real pharmacy-agent intake using `tasks/pharmacy-agent-fact-matrix-and-l1-field-backlog-2026-05-19.md`.

