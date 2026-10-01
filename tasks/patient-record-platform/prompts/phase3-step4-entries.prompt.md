You are a senior full-stack engineer. Continue in the worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1` (branch `feat/phase3-step1-run-context`; steps 1–3 are committed: 69fb98ad2, e3edd8545, f1cbc9e34). Implement **step 4 of phase 3, slice 1: two entry points plus results attached back to the record**. The user has confirmed the plan (decision 5: an attached report's read permission follows the record — uploader + admin) and authorised this step.

# Read first

- `tasks/patient-record-platform/phase3-slice1-plan.md`
- `tasks/patient-record-platform/phase3-slice1-wiring-plan.md`: "接线设计 · 4. 两个入口与挂回", plus the S4 row of the slice table
- Delivery records for steps 1–3: `phase3-step1-run-context-report.md`, `phase3-step2-encounter-input-report.md`, `phase3-step3-report-gate-report.md`
- `tasks/patient-record-platform/skill-inpatient-medication-review-draft.md` (v0.3; shows what the report looks like)

# Scope

1. **Primary entry: "运行能力" on the patient record detail page** (`frontend/src/app/(reviewer)/patient-records/[encounterId]/page.tsx`):
   - List only runnable skill versions that **declare an `encounter` input** and that the current user may use (reuse the existing skill list/permission APIs; add a small server-side filter if needed).
   - After the user picks one, start a run with the version fixed by the current page (`encounter_id + version_id`). Optional "关注范围" and other non-encounter fields are filled through the existing form.
   - Use the existing run page or an embedded component. Do not build a separate workspace.
2. **Secondary entry: "选择一次就诊" on the skill run page** (`UnifiedSkillRunPage.tsx`):
   - When a skill declares an `encounter` field, render an `EncounterSelector` that lists the encounters and versions the current user can access. Reuse the existing GET encounters / versions endpoints. The server does not trust client-side filtering.
   - Submit as an object `{encounter_id, version_id}` that is **not stringified** (the step-2 contract).
   - Skills that do not declare `encounter` must not show it.
   - Both entry points must use the same start request.
3. **Attach results to the record**:
   - Add an "分析结果" section to the record detail page, listing the runs linked through `encounter_run_bindings`: skill version, record version, status (including failed/partial), the three statuses from step 3, time, and a link to the results page.
   - Add a small backend list endpoint (inside `patient_records.py`, paginated).
4. **Results page**: reuse `/skill-runs/[runId]` (`RunResultRenderer.tsx`) to render the step-3 structured report in two parts: "已核实原文事实" and "模型分析（待药师审核）".
   - Mark unmatched mentions with 【未核实】.
   - Each fact source links to `/patient-records/{encounter_id}?version={version_id}&page={page_no}&unit={unit_id}` (the detail page already consumes these parameters).
   - Show `record_evidence_status`, `basis_status` and `clinical_review_status` (fixed to "待药师审核").
5. **Permissions (decision 5)**: a run bound to a record follows the record's current read permission (uploader + admin). This applies uniformly to the list, detail, events, progress, source preview and download endpoints. Non-record runs keep their existing permissions. Forged run_ids from either entry point are checked the same way.
6. Do not build the medication list tool registration (done separately after the branches merge), and do not build creation-assistant awareness (step 5).

# Tests

- Frontend DOM tests:
  - the primary entry pre-selects the fixed version;
  - the secondary entry's selector appears only when the skill declares `encounter`;
  - both entry points send the same request;
  - the object is not stringified;
  - the results list shows failed/partial;
  - two-part report rendering, 【未核实】 marks, and source links.

  Follow the existing patient-records test style and add them to the `test:patient-records` script or the corresponding script.
- Backend:
  - the results list endpoint;
  - permission negative cases (another user, voided version, forged run_id, and source/download overreach on every endpoint);
  - non-record runs unaffected.

  Set `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test`.
- Run `npx tsc --noEmit` and the related frontend test scripts. From `backend/` run `-p 'test_patient_record*.py'` and `-p 'test_skill_run*.py'`.
- Do not call real models. Results-page tests use offline fixture reports.

# Discipline

Do not read or print `.env`/secrets. Do not write to the local main database. Do not restart services. Do not commit. Do not touch other worktrees (`yxdp2-wt-p3-m1` is running the medication list). Keep changes minimal and match the existing frontend component style.

# Final reply (in Chinese)

Entry point screenshot descriptions (or DOM structure), endpoints and permissions, the changed files, test results, and anything not done.
