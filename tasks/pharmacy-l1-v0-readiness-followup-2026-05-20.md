# Pharmacy L1 v0 Readiness Follow-up - 2026-05-20

This is a narrow post-merge readiness follow-up for PR #332.

## Purpose

Make the merged Pharmacy L1 v0 substrate observable and guarded before building more pharmacy agents.

This is not a field-expansion plan.

## Scope

Already closed on `main`:
- Surface a compact `pharmacy_core_summary` in the case-processing structured-facts inspector.
- Add a runtime warning when final `patient_facts.pharmacy_core` drifts from top-level medication or lab facts.
- Keep the warning non-blocking; this is an observability guard, not a clinical validation gate.

Add now:
- Provide a repeatable proxy measurement script for existing `case_structured_facts.patient_facts_json`.
- Provide a synthetic no-PHI smoke script for the first Medication Order Safety v0 pilot package/runtime contract.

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

## Repeatable Local Checks

Proxy coverage measurement from existing structured facts:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/measure_pharmacy_l1_v0_proxy.py \
  --limit 250 \
  --output-prefix tasks/pharmacy-l1-v0-proxy-measurement-$(date +%F)
```

The measurement is aggregate-only. It intentionally omits case ids, drug names, lab names, quotes, filenames, and raw fact payloads.

Medication Order Safety v0 synthetic smoke:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_pilot_smoke.py \
  --output tasks/medication-order-safety-pilot-smoke-$(date +%F).json
```

The smoke uses synthetic no-PHI facts and patches the LLM call. It verifies the package/runtime contract for missing context, disallowed `pass`, missing renal context, and source-backed `issue` behavior.

Medication Order Safety v0 closure smoke:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_pilot_run_closure.py \
  --output-prefix tasks/medication-order-safety-run-closure-smoke-$(date +%F)
```

The closure smoke validates product registration, canonical package shape, contract-aware compile behavior, and synthetic fail-closed runtime behavior. Use `--execute-db` only when intentionally testing local draft skill creation; it deletes the created draft by default unless `--keep-created` is set.

Current local snapshots:
- `tasks/pharmacy-l1-v0-proxy-measurement-2026-05-20.{json,md}`
- `tasks/medication-order-safety-pilot-smoke-2026-05-20.json`
- `tasks/medication-order-safety-run-closure-smoke-2026-05-21.{json,md}`
