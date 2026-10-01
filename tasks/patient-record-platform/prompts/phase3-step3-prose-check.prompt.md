Continue in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1` (branch `feat/phase3-step1-run-context`). Step 3 changes are not yet committed; their output is in `tasks/patient-record-platform/phase3-step3-report-gate-report.md`. This round changes only how issue prose is checked.

# Problem (verified by Claude)

`patient_record_result_contract.py` currently restricts the four issue fields (`problem/trigger/reasoning/recommendation`) to `{fact:…}`/`{basis:…}` placeholders plus a small set of connector words (`CONNECTORS`). Any normal analysis sentence, for example "头孢噻肟钠预防用药已超过48小时，与指南推荐疗程不符", gets the whole issue blocked and its text blanked. The report is left with only a list of facts and no review value.

# User decision (2026-10-01, option 1): allow free prose and deterministically check the patient facts mentioned in it

1. Issue prose may be free text, and the `{fact:…}`/`{basis:…}` placeholders remain usable. The `CONNECTORS` whitelist mechanism is removed.
2. **Mention check** (deterministic, no model):
   - Extract the following from each issue's prose:
     - (a) drug names, using the existing drug vocabulary and aliases (`backend/app/retrieval/linearrag/resources/drug_names.txt` / `drug_aliases.txt`, via existing loading code), plus the drug names that occur in all facts of this report;
     - (b) number + unit combinations (dose, concentration, duration, lab values; build a reviewable unit list);
     - (c) dates and times.
   - For each mention, check whether it appears in the `raw_fields`/`assertion` of the facts the issue references (`fact_ids`), after reasonable normalisation: full/half width, spaces, case, a fixed set of unit synonyms such as `毫克/mg`. **Do not** do numeric conversions or arithmetic.
   - Numbers and dates in guideline content may come from the cited KB passages of `basis_refs` (the passages actually returned in this run). Count them as matched against the basis; do not count them as patient facts.
3. Result:
   - If everything matches, the issue gets `prose_check='matched'`, and `record_evidence_status` is decided by the facts as before.
   - If anything fails to match, the issue is **kept with its text**. It gets `prose_check='unreferenced_mentions'`, the unmatched fragments are listed (`unreferenced_mentions[]` with type and character position), and its status becomes `partial`. The report-level summary counts these issues.
   - Only structural errors, such as a `fact_ids` entry that does not exist or is unverified, or a malformed placeholder, still block the issue.
4. Rendering: the report is split into two sections, "已核实原文事实" and "模型分析（待药师审核）". Unmatched fragments are visibly marked in the analysis section, for example 【未核实】.
5. Update `report_prompt`. Tell the model it may write analysis, that patient facts mentioned in the analysis must come from the referenced facts, and that numbers from guidelines must cite a basis. Remove the old instruction to "use only placeholders and connector words".
6. Keep everything else from step 3 unchanged (receipt validation, the three statuses, the save paths, no effect on non-patient-record skills).

# Tests (offline)

At minimum cover:
- A normal analysis sentence with drugs and numbers that all match keeps its text and passes.
- A fabricated dose or drug name is marked `unreferenced_mentions`, keeps its text, and is `partial`.
- Guideline numbers that match the basis are not reported as patient facts.
- Unit synonym normalisation works, and there are no numeric conversions.
- Structural errors still block.
- Rendering is split into two sections.
- Non-patient-record skills are unaffected.

Set `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test`, and from `backend/` run the four patterns `test_patient_record*`, `test_skill_run*`, `test_deep_agent*` and `test_*citation*`.

# Discipline

Same as before: no model calls, do not write to the main database, do not restart services, do not commit, do not touch other worktrees. Keep changes minimal.

# Final reply (in Chinese)

The matching rules (vocabulary, unit list, normalisation), the result fields, rendering examples (with synthetic data), test results, and the known limits (semantic errors are not caught).
