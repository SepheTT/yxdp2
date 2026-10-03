You are a senior backend engineer. In worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-line1` (branch `feat/line1-material-blocks`, based on main 3d685f57a plus docs eea7a6c8c), implement **slices L1–L4 of the line-1 design**. The user confirmed the design on 2026-10-03, including both points that needed a decision:

- (1) If the model produces no valid judgement at all, return "verified facts + every item listed as not checked", and this run cannot be used as trial-run evidence for publishing.
- (2) Medications in the supplementary materials stay separate. They are not merged into the record centre's main medication list and do not enter the ledger.

Production code changes are authorised for this task.

# Read first (required)

1. `tasks/platform-capability/line1-material-blocks-design.md` (**design draft, the single source of truth for this work**) and `line1-field-evidence.md`
2. Decisions doc, section N
3. `AGENTS.md` `## Decision and Execution Standard (Required)`; `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`, step 5

# Scope (only the L1–L4 rows of the slice table in §8 of the design)

- **L1 Definitions and declarations**:
  - material block registry and contracts (`material_blocks/registry.py`, `contracts.py`);
  - a skill's material declaration format and validation (unknown block, input type mismatch, over budget → cannot be saved);
  - the seven blocks appear automatically in the runtime capability catalog (generated from the implementation, not written by hand). Each one has a plain-language description: what it does / when to use it / when not to use it / an example.
- **L2 Deterministic assembly of the patient-record materials**:
  - seven bounded material blocks (medication list, basic patient information, diagnoses, procedures, key labs [filterable by focus area], original text by page, KB search by topic);
  - **reuse** the existing shared patient-record tools, the medication list service and the output budget;
  - for each block: output shape, budget, original-text linkage and the gaps.
- **L3 Prefetch before the first round, wired into the S3 delivery path**:
  - at the seam identified in the design (`deep_agent_tool_runtime_service.py`, after the tools/context are ready and before the first-round messages), fetch materials according to the declaration;
  - the delivery record goes through the same path as tool delivery, so materials can be cited and the ledger is based on the medication list in the materials;
  - initialise the delivery set **before** prefetching (see the risk the design calls out).
- **L4 Total budget and preserved report**:
  - supplementary calls (at most two rounds, four calls total: patient-record Q&A at most 1, KB search at most 3 for the whole run);
  - a per-call model input cap (30k tokens);
  - a cumulative input cap and a time cap (follow the design's suggested values);
  - when a cap is hit, stop fetching materials, return the verified conclusions so far, and mark the rest "not checked";
  - **the old "50 steps exceeded, run failed" becomes a bounded wrap-up**;
  - permission errors and forged citations are still rejected; do not use degradation to hide them;
  - a run with no valid judgement at all follows decision (1).
- **Do not do** L5 (template / creation paths), L6 (supplementary materials / entry points) or L7 (real acceptance runs). Do not change model routing, the report validation rules or permissions.

# Tests

Follow the "测试" column of the L1–L4 rows in the design's slice table. At minimum cover:

- declaration validation (positive and negative);
- the seven blocks: budget, gaps, original-text linkage;
- prefetched material can be cited and is ledger-checked; material never delivered to the model cannot be cited;
- out-of-range and foreign refs;
- supplementary-call limits;
- input / cumulative / time caps trigger a bounded wrap-up (a reconstructed run 78d2c404/ca152fb4 sequence no longer ends with "max_steps failure" but with a report that has gaps);
- a run with no valid judgement is not usable as trial-run evidence;
- non-patient-record skills are unaffected;
- the chat path is unaffected.

From `backend/`, run `-p 'test_patient_record*.py'`, `-p 'test_tool_runtime*.py'`, `-p 'test_deep_agent*.py'`, `-p 'test_skill_run*.py'` and `-p 'test_general_authoring*.py'` (bootstrap defaults TEST_PG_DSN). **Do not call real models** (use fake dispatch). Offline replay on the sample 1/4/5 snapshots must report the size of each material block and the total first-round input (estimated token count).

# Discipline

Do not read or print `.env` or secrets. Do not write to the main database (DDL only in the test database). Do not restart services. Do not commit. Do not touch other worktrees. Keep changes minimal and match the style of surrounding code.

# Final reply (in Chinese)

For each slice:
- changed files and the reason;
- the material declaration format (an example);
- the seven blocks with their sizes, plus the first-round input estimate for samples 1/4/5;
- the budget values and the wrap-up behaviour;
- test results;
- anything not done.
