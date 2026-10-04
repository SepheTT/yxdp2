Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppi` (branch `docs/ppi-review-workflow-plan`, from main). This step is planning only; do not change production code. Reply in Chinese.

Read the skeleton `tasks/ppi-review/ppi-review-workflow-plan.md` (written by Claude; the user confirmed the data form, the output, and that the guidelines are already in the platform KB). Also read AGENTS.md "Decision and Execution Standard", `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`, the unified capability catalog (`runtime_capability_catalog_*`, `tasks/platform-capability/catalog-unify-plan.v1.md`), and the batch-check plan `tasks/patient-record-platform/batch-check-plan.v1.md` (an encounter iteration that already exists).

Verify every claim against the code, with file:line. Answer the 7 items under "交给 Codex 核实与补全". For item 3, KB retrieval quality:
- list the PPI-related KB documents from the database read-only (`PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review`, `SET default_transaction_read_only=on`);
- if a search function can run offline without model credentials, try 5 typical queries and report hit titles and pages only; otherwise say so.

Write `tasks/ppi-review/ppi-review-workflow-plan.v1.md`:
- the skeleton completed with wiring details;
- the change list (file:line);
- slices (S1, S2, ...) in implementation order, each independently testable;
- the test plan;
- risks;
- the judgement checklist draft with guideline citations (document + page).

Keep every user decision in the skeleton; flag any conflict instead of changing it. Do not touch production code, do not read `.env`, do not call models, do not commit.

IMPORTANT update: the skeleton now contains the real data structure (two-level headers, multi-row prescriptions with merged cells, outpatient). You may read the real file `/Users/ryan/Downloads/2026第一季度PPI处方点评表-上传.xlsx` ONLY for structure: sheet names, header rows, merged ranges, row patterns, counts. Never print or copy patient values (IDs, names, diagnoses, dates) into any output. Check whether existing table parsing (`prescription_review_engine/table_parser.py` etc.) handles two-level headers and merged multi-row prescriptions; if not, list what is missing.
