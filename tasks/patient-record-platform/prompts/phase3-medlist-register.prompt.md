You are a senior backend engineer. Continue in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1` (branch `feat/phase3-step1-run-context`). Steps 1–4 are committed, and the medication-list branch and the docs branch have been merged (HEAD a5e8838cb). The user has authorised this task. It does two small things.

# Read first

- `tasks/patient-record-platform/phase3-slice1-plan.md`
- `tasks/patient-record-platform/skill-inpatient-medication-review-draft.md` (v0.3: the skill's per-step tool needs, slim input, ledger, facts cited by ID)
- Delivery records for steps 1–4 (`phase3-step*-report.md`), the medication-list contract and service (`backend/app/services/patient_record_medication_{contract,service,projection,vocabulary}.py`), and `evaluation/medication/RESULTS.md`

# Task 1: register the medication list as a shared patient-record tool

1. In `tool_runtime/patient_record_tool_catalog.py`, add `patient_record_medication_list`, reusing `patient_record_medication_service`. Follow the same single-definition rules as the other five tools: schema / executor / required context / read effect / redaction / display / gateway projection. Exposure is driven by the host's encounter context; the model cannot pass a version or a scope.
2. Return shape (slimmed per skill draft v0.3 §4):
   - Default output: the drug entries from the order and discharge-medication partitions, with fields and IDs. Repeated entries with the same name and the same field values are shown once with a list of occurrences.
   - Anaesthesia, narrative and billing: counts and summaries only, marked `reference_only` / "仅供参考，可能不全".
   - Undetermined items and catalog gaps: counts plus a short list.
   - `coverage` and `limitations`.
   - Paging is supported. A `partition` parameter can fetch the full contents of a reference partition.
3. **Citations**: entries in the list are derived output. Follow the step-1 rule: **you may not register them directly as `citation_eligible`**. Option A: each entry carries a host-issued `fact_id` (or row source), and the model then reads the original text with `read_original` / the host to obtain an eligible receipt. Option B: the host delivers the order-row original text (literal excerpt plus range) together with each entry, then registers the receipt as `citation_eligible`, in the same way `read_original` does. Pick one, explain why, and verify that "an entry whose original text was never delivered cannot be cited".
4. Tests:
   - only exposed when an encounter context exists;
   - the paging and partition parameters;
   - reference partitions return summaries only;
   - citation eligibility rules (positive and negative);
   - deep_agent and gateway projections are identical;
   - the chat path is unaffected.

# Task 2: an attached report stays viewable after its record version is voided

- `patient_record_run_access.bound_run_read_access` and `bound_run_read_where` currently deny access as soon as the bound version is not active. The confirmed plan is: **while the user still has read permission on the record, the historical report stays viewable**, labelled "引用的病历版本已作废". Starting a new run against a voided version is still refused (that is already in place; keep it).
- The permission subject is still the record's uploader plus admin. Only the "version must be active" condition changes, and only for reading historical reports. A version that has been voided **and** for which the user has no record permission must still be denied.
- Show the label on the frontend results page and on the record's "分析结果" list.
- Tests: viewable after voiding with a label; a user without permission is still denied; a new run is refused.

# Testing

Set `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test`. From `backend/`, run `-p 'test_patient_record*.py'`, `-p 'test_skill_run*.py'` and `-p 'test_tool_runtime*.py'`. In the frontend, run `npx tsc --noEmit` and the related test scripts. Do not call real models.

# Discipline

Do not read or print `.env` or any secrets. Do not write to the main database. Do not restart services. Do not commit. Do not touch other worktrees. Keep changes minimal.

# Final reply (in Chinese)

The tool's return shape (with a synthetic example), the citation option chosen and why, the void-label behaviour, files changed, and test results.
