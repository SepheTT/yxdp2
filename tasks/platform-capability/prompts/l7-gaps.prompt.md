Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7gap` (branch `fix/l7-normalise-gaps`, current main). Production change authorised for this one fix.

Evidence: in the latest L7 round, sample 4 failed in 4 of 4 runs with `report: gap_shape_invalid` on repeated drafts. The drafts also had issue-level errors, but a report-level rejection blocks the drop-one-issue salvage, so the run failed.

The `gaps` list is the model's own disclosure of omissions; it is not evidence. In `backend/app/services/patient_record_result_contract.py` `validate_report`, normalise each model gap instead of rejecting the whole report:
- a string equal to a known code becomes `{code, fact_ids: []}`;
- for a dict, keep only `code` and `fact_ids`;
- an unknown or missing code becomes `coverage_incomplete`;
- `fact_ids` keeps only string ids present in the report's facts;
- anything else (e.g. a number) is dropped.

Record the count of normalised gaps in the audit (`gaps_normalised`). Do not loosen any other rule: facts, issues, ledger, identity and evidence stay as strict as now. First find the actual shapes the gate currently rejects, by reading the code, and cover them.

Tests:
- extra keys, an unknown code, a string gap, an unknown fact id → report success with normalised gaps;
- facts/issues/ledger shape errors are still rejected;
- the existing tests stay green.

Run from `backend/`: `-p 'test_patient_record_result_contract*.py'`, `-p 'test_patient_record_material*.py'`, then `-p 'test_patient_record*.py'` with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_l7gap_test`.

No `.env`, no real models, no commit. Reply in Chinese.
