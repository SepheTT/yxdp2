You are a senior full-stack engineer. In worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-line1-l6` (branch `feat/line1-supplements`, L1–L4 already committed on top of main 3d685f57a), implement **slice L6 of the line-1 design: supplementary materials with roles (decision N-8)**. The user confirmed the design on 2026-10-03, including decision (2): **medications from supplementary materials stay separate. They are not merged into the record centre's main medication list and do not enter the ledger's completeness denominator.** Production code changes, including frontend, are authorised for this task.

Another engineer is implementing L5 (the template and creation paths) in parallel on a sibling branch. **Stay inside the L6 file scope** so the two branches merge cleanly. Do not edit `material_blocks/templates.py`, the general_authoring services or prompts, or the medication skill package.

# Read first (required)

1. `tasks/platform-capability/line1-material-blocks-design.md`:
   - §6 (whole section; §6.2–§6.4 are the spec);
   - §5.1 (two-layer delivery);
   - the L6 row of §10;
   - §11, point 2.

   **The design is the single source of truth.**
2. Decisions doc `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`, sections N (item 8) and C. Patient-record chat keeps its "only the bound record, no attachments/KB" rule; do not touch it.
3. `AGENTS.md` `## Decision and Execution Standard (Required)`.
4. The L1–L4 code already in place: `backend/app/services/material_blocks/` and its tests, `patient_record_result_contract.py` (`model_delivery`), and `tasks/platform-capability/prompts/line1-impl-L1-L4.report.md`. Reuse the delivery set, receipts and budget. Do not build a second delivery path.

# Scope (only the L6 row of §10)

1. **Request shape.**
   - The top-level `supplementary_files` field on run requests sits next to the existing `general_input` (encounter, focus_scope). Each item has `file_id`, `role` (`patient_data` | `reference`), and for `patient_data` a mandatory `association_confirmed: true`.
   - A strict `SupplementaryFileInput` schema lives in `schemas/skill_runs.py`.
   - Router, queue payload and the Studio test/preview request all keep the raw object.
   - `input_files` keeps meaning "legacy main-object file input" and stays rejected for encounter skills.
2. **Validation and freeze** (`patient_record_skill_input.py`, `launch_contract_service.py`, both start call sites in `general_task_service.py` / `skill_run_service.py`). Keep every existing rejection:
   - no encounter but a record uploaded;
   - legacy case_id mixed with encounter;
   - main-file substitution.

   Add these:
   - role required;
   - `patient_data` without association confirmation rejected;
   - a multi-patient table as single-encounter patient data rejected;
   - at most 3 files;
   - the current file ACL and lifecycle checked;
   - the hash frozen.

   Then freeze role, file_id, hash, parse/table location and the association confirmation into `inputs_json`, in the same transaction as the run and the other resource snapshots. The model never picks files, changes roles, users or the record version. A record PDF marked `reference` must not bypass "the encounter is the main object". An extra page of the same patient's record may be added as `patient_data`, but it does not replace the record-centre version.
3. **Material adapter** (new `material_blocks/supplements.py`):
   - Reads use the existing storage and parsed output.
   - PDF: only pages already parsed. If parsing is not done, record a gap. Never start OCR inside a review run.
   - Tables: reuse the existing deterministic readers (openpyxl/csv), adding sheet/row/cell location and explicit paging. `ingest_service.py` flattens to text and truncates, so it cannot serve as citable table material on its own.
   - Combined delivery for all supplementary files is at most 8,000 characters, sharing the 30k per-call input cap. Delivery goes through the L3 delivery set as a separate `supplementation.patient_data` / `supplementation.reference` area.
4. **Receipts and report validation** (`patient_record_result_contract.py`, minimal extension):
   - A `patient_data` fact is labelled `supplemental_patient_data`, with refs down to page/row/cell in the frozen file. It must not be written as `patient_record_returned_sources` or as a fake encounter document_id. It must not overwrite a conflicting record-centre field; conflicts are listed side by side for manual review.
   - `reference` excerpts may only enter `basis_refs`, through a separate `supplement_reference` channel. They are never patient facts. A file is never quietly bound permanently to the skill KB, its visibility is not changed, and it is not put into the patient retrieval scope.
   - Medications from supplementary files are separate facts/issues plus a gap. They are **not** in the main ledger and **not** in expected/delivered. The report states that attachment medications are outside the main list's completeness promise.
   - Supplement receipts and the delivery whitelist live in a **host-controlled private area** of the run's `trace_json`. This area is stripped from every generic trace/detail/events projection and is only readable through a source endpoint that checks the file ACL; the public trace shows counts/IDs only.
   - If the existing run storage cannot hold this safely, stop and report the concrete failure instead of adding tables.
5. **Report re-view ACL.** When someone re-views, previews or downloads the original of a report, the backend checks the current ACL of every cited supplementary file. If the report embeds supplementary patient facts the viewer cannot read, reading that report is refused with a permission reason. Do not only block the original-text link while the report body leaks the content. Reports without attachments keep the existing ACL unchanged.
6. **Frontend**:
   - `UnifiedSkillRunPage.tsx` and `TestRunner.tsx` get a shared role-tagged supplementary-file control:
     - upload or pick a file;
     - choose a role;
     - for patient data, tick an association confirmation.
   - Both entries send the same request through `lib/api.ts`.
   - The ordinary main-file control stays unused for encounter skills.
   - Write UI text in plain Chinese for the least IT-literate pharmacist, for example: "病人补充资料（同一个病人的化验单、外院记录等）" / "参考资料（指南、说明书等，只作依据）" / "我确认这份资料属于当前这位病人".
   - No native browser dialogs (no alert/confirm/prompt).

**Do not do**:
- L5 (template / creation paths) or L7 (real acceptance runs);
- column mapping, auto-association/dedup, or an import pipeline into the record centre (decision G later);
- a generic table-review platform;
- changes to patient-record chat, model routing or global permissions.

# Tests

Follow the "测试" column of the L6 row. Use API + PG tests, plus DOM tests where the frontend already has them.

At minimum cover these negative cases:
- role cross-over;
- missing association confirmation;
- a multi-patient table;
- a record PDF used as a substitute;
- expired, unauthorised, cross-run or hash-changed files.

Also cover:
- page/row/cell location;
- conflicts listed side by side without overwriting;
- the private material area missing from generic trace/detail/events;
- the "admin's private attachment + uploader re-views the report" refusal;
- both entries (run page and Studio preview) producing the same frozen inputs;
- attachment medications absent from the ledger;
- non-encounter skills and chat unaffected.

From `backend/`, run `-p 'test_patient_record*.py'`, `-p 'test_skill_run*.py'`, `-p 'test_launch_contract*.py'`, `-p 'test_tool_runtime*.py'`, `-p 'test_deep_agent*.py'` and the skill_test/Studio API tests (bootstrap defaults TEST_PG_DSN). Frontend: `npx tsc --noEmit` and the existing frontend test command, if there is one. **Do not call real models.** Use prepared parsed data and do not start OCR.

# Discipline

Do not read or print `.env` or secrets. Do not write to the main database (DDL only in the test database). Do not restart services. Do not commit. Do not touch other worktrees. Keep changes minimal and match the style of surrounding code. Write a report to `tasks/platform-capability/prompts/line1-impl-L6.report.md` in this worktree.

# Final reply (in Chinese)

- changed files and the reason;
- request/freeze shape (an example);
- where the private material area lives and how it is hidden;
- the ACL rules for re-viewing;
- the frontend control (text as shown);
- test results;
- anything not done or any storage gap found.

# Test database for this worktree

The L5 engineer runs PG tests at the same time against the default `pharmacy_review_test`. In this worktree, always run backend tests with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_l6_test`. The variable is already exported in your environment; the bootstrap creates this loopback `*_test` database if it is missing.
