You are a senior backend engineer. In worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-rc` (branch `feat/phase3-report-contract-v03`, based on main 561d89b7f), upgrade the **step 3 report contract to match skill draft v0.3**. The user has already agreed: facts carry only IDs, the host fills in the original text, there is a per-drug review ledger, and generated output degrades instead of failing outright. Authorised.

# Background

- Read `tasks/patient-record-platform/phase3-step6a-report.md`, item 1 of the issues section. The current `patient_record_result_contract.py` (`report_prompt`/`validate_report`) only accepts encounter_ref/facts/issues/gaps. Facts must copy `raw_fields` and `assertion` verbatim, and there is no ledger. The development package from step 6a (`tasks/patient-record-platform/skills/inpatient-medication-review/`, including `references/output_contract.md` and `.schema.json`) follows v0.3 and conflicts with the current contract.
- Read `tasks/patient-record-platform/skill-inpatient-medication-review-draft.md` (v0.3) and the step 3 delivery record `phase3-step3-report-gate-report.md`.
- Evidence from the two 27B trials: when the model had to copy the original text verbatim, it rewrote it often, so facts were marked unverified. When it only cited IDs, validity was high. Without a ledger you cannot tell "not checked" from "nothing found".

# Changes (only for runs bound to a patient record; other skills unchanged)

1. **facts carry IDs only**: each fact is `{fact_id, dimension, record_refs:[{source_ref, subrange?}]}`. `source_ref` must be a citable receipt actually delivered in this run (the step 1/3 rules stay as they are). **The host fills in** the literal excerpt, page number, unit, quality and handwriting flags, and the original-page link from the receipt. `raw_fields`/`assertion` become optional. If the model supplies them, they are still checked against the delivered original text (the old behaviour); if they don't match, mark them unverified instead of blocking the whole fact. The issue prose mention check still compares against the host-filled original text.
2. **ledger**: new `ledger:[{entry_id, verdict, reason}]`, where `verdict ∈ no_concern | issue:<issue_id> | not_checked`. The host collects every orders/discharge-medication drug entry actually returned to the model by `patient_record_medication_list` in this run (`entry_id`) and checks:
   - every entry has exactly one row;
   - no unknown entry_id;
   - `issue:<id>` points to an existing issue;
   - a `no_concern` row has a non-empty `reason`.

   Missing entries are listed in gaps and the report is marked partial. **Do not fail the whole report.** If the medication list tool was never called in this run, the ledger is N/A and gaps should say "未取用药清单".
3. **Degrade instead of failing**: if the model wraps the output in exactly one layer of object (for example `{"contract_shape": {...}}` or `{"report": {...}}`) and the inner object matches the contract, unwrap it once and record the warning `wrapped_output_unwrapped`. Anything else malformed stays failed.
4. **report_prompt**: update the injected contract description so it matches the above. The example must not use a sample name as the outer key. State explicitly: "最外层直接是报告字段".
5. **Rendering**: in the frontend "已核实原文事实" section, show the host-filled original text and page link. Add a "逐药检查台账" table with three groups: no concern / see issue / not checked, and show missing entries at the top in red.
6. Compatibility: the step-3 format with full `raw_fields`/`assertion` facts is still accepted (no ledger counts as N/A). The step-6a package needs no change.

# Tests (offline)

- ID-only facts are filled from receipts; a fact without a receipt is blocked.
- Model-written `raw_fields` that don't match → unverified, not blocking.
- ledger: exact coverage, missing entry, unknown entry, issue pointing to a non-existent issue, empty reason, N/A when the tool was not called.
- One-layer wrapper is unwrapped with a warning; multiple layers or other malformed input fails.
- The mention check runs against the filled-in text.
- The old format stays compatible; non-patient-record skills are unaffected.
- Frontend: ledger table and missing-entry notice.
- Set `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test` (it is now defaulted in bootstrap too). From `backend/` run `-p 'test_patient_record*.py'` and `-p 'test_skill_run*.py'`. Frontend: `npx tsc --noEmit` plus the related scripts.

# Discipline

No reading or printing `.env`/secrets. No real models. Do not write to the main database. Do not restart services. Do not commit. Do not touch other worktrees.

# Final reply (in Chinese)

The new contract (with a synthetic example), validation rules and how each failure degrades, the files changed, and test results.
