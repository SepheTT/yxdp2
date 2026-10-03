You are a senior backend engineer. In worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-line1` (branch `feat/line1-material-blocks`, L1–L4 already committed on top of main 3d685f57a), implement **slice L5 of the line-1 design**: the "检查一份病历" (check one record) template, plus making both creation paths produce the same declaration. The user confirmed the design on 2026-10-03. Production code changes are authorised for this task.

# Read first (required)

1. `tasks/platform-capability/line1-material-blocks-design.md`: §4 (whole section), §5, §7, the L5 row in §10, and §11. **The design is the single source of truth.**
2. Decisions doc `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`, section N (items 5, 6, 7 especially).
3. `AGENTS.md` `## Decision and Execution Standard (Required)`; `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`.
4. The L1–L4 code already in place: `backend/app/services/material_blocks/` (registry, contracts, assembly, runtime, run_budget) and its tests. Reuse it; do not build a second implementation.
5. `tasks/platform-capability/prompts/line1-impl-L1-L4.report.md` (what L1–L4 did and left open).

# Facts established after L1–L4 (do not re-derive)

- The token estimator is calibrated against qwen3.8-27b (`estimate_tokens` = characters × 0.5 + 512). Five 1-token probes on samples 1/4/5 measured 0.41–0.44 tokens per character. With this estimator, the six-block default declaration from §4.1 fits under the 30k per-call cap on all three samples.
- **Declaration order is keep priority.** When the first-round input exceeds the cap, `select_materials` trims from the last declared block backwards. The template and the authoring guidance must therefore order blocks by importance, and say so in plain words.

# Scope (only the L5 row of §10)

1. **Template definition** (new `material_blocks/templates.py`; the design allows merging into an existing small module, but there must be only one implementation):
   - `check_one_record` v1. It has four parts:
     - fixed input skeleton: one required `encounter`, optional `focus_scope`;
     - fixed report skeleton: the existing `patient_record_report` host contract;
     - judgement instruction skeleton: the five points in §4.2;
     - host budget: the `LIMITS` from `run_budget.py`. An author may only lower these values.
   - Template variants carry their own default material declaration and `ledger_mode`:
     - **用药检查 (medication review)**: `ledger_mode=medication_entries`; blocks in order meds → basics → diagnoses → procedures → labs (with an explicit term profile) → knowledge. Original pages are optional and come last.
     - **通用病历检查 (general record check)**, no medication ledger: `ledger_mode=not_applicable`; basics/diagnoses (plus whatever the author adds).
   - The template is generated from code and appears in the runtime capability catalog next to the seven blocks. Each entry carries a plain-language description written for the least IT-literate pharmacist:
     - what it does;
     - when to use it;
     - when not to use it;
     - one example;
     - "先写的材料优先保留".
   - **Availability before L7.** Until real acceptance (L7), the template and the blocks have `status='trial'`.
     - Only admin/dev roles can select a trial template for saving and Studio preview.
     - Ordinary users cannot select it.
     - Publishing still goes through the existing encounter publish gate: an exact-version non-mock trial run plus the admin fact-check. Do not add a new gate, and do not weaken the existing one.
     - Leave a single, obvious switch for flipping a template to `accepted` once L7 evidence exists. Do not flip it.
   - Saving rules:
     - the exact template id/version and the material_plan are stored in `skill_config_json`;
     - both enter the existing version fingerprint, so changing either invalidates an earlier trial/approval;
     - a declaration that uses a template must validate against it: limits ≤ template limits, `ledger_mode` fixed by the template, no template id change to bypass limits.
2. **Both creation paths produce the same declaration through the same normalizer, validator and persistence:**
   - **Dev-side package path**: the package manifest (`skill.pkg.json`) can carry `template` + `material_plan`. Import, Apply, snapshot and fingerprint must all actually keep the new keys. Verify this end to end; one field existing somewhere is not proof.
   - **Studio creation assistant path**:
     - `general_authoring_{agent,session}_service.py` and `general_authoring_service.py`;
     - the prompt `llm/prompts/tasks/general_capability_authoring_v1.md`.

     The assistant learns the template and blocks **from the generated catalog**, not from hand-written prompt lists. When a user asks to check one patient record, it starts from the template and fills in the professional content and the declaration.

     It must not invent blocks, it must show a gap when no block fits, and it must not write its own limits.

     Write any new prompt text in plain Chinese for the least IT-literate pharmacist, and keep it short.
3. **Medication review skill v0.3 on the template**, in `tasks/patient-record-platform/skills/inpatient-medication-review/`:
   - Change `SKILL.md` + `skill.pkg.json` per §4.3: the host prefetches by declaration and the model only judges the materials.
   - Remove the "model fetches the list/basics itself" instructions and the unbounded fetch loop. `max_steps=50` is no longer the main budget.
   - The report format follows the current S3 object facts and the entry_id/verdict ledger.
   - Keep all professional content: the eight problem types, the short-topic KB queries, the formulas, "every clinical hint awaits pharmacist review", and the minimum checks for `no_concern`. **Do not change the professional scope and do not add hard rules.**
   - Bump the package version. The old package stays a draft; do not publish or replace anything in any database.
4. **Offline QC drill Q1** (§9.3), as a contract fixture only:
   - a general-record-check variant that declares diagnoses/procedures/specified original pages and no medications, with `ledger_mode=not_applicable`;
   - it runs through the same prefetch + S3 gate with fake dispatch;
   - it shows `ledger=[]` / N/A rather than a missing-medication warning;
   - it needs no fourth runtime, no change to the report top level, and no separate data fetcher.

   Do not create a QC skill.

**Do not do**:
- L6 (supplementary materials / entry points) or L7 (real acceptance runs);
- business-card entry pages, the unified catalog merge (line 2), or workflow V2 nodes;
- changes to model routing, report validation rules or permissions beyond what is listed above.

# Tests

Follow the "测试" column of the L5 row. At minimum:
- the template validates positive and negative declarations: over-limit, `ledger_mode` change, template id swap, unknown block, wrong order still saves but the order is the keep priority;
- the package path and the authoring path produce byte-identical normalized declarations for the same content, through Apply/import → snapshot → fingerprint;
- changing material_plan or the template invalidates the earlier trial proof;
- trial templates are hidden from ordinary users and visible to admin;
- the catalog is generated from code, so adding a block or template definition shows up without editing prompt text;
- the authoring assistant with a fake model only uses catalog entries and reports gaps for unknown needs;
- offline QC drill Q1;
- ordinary (non-patient-record) skills and the chat path are unaffected.

From `backend/`, run `-p 'test_patient_record*.py'`, `-p 'test_general_authoring*.py'`, `-p 'test_skill_studio*.py'`, `-p 'test_local_skill_package*.py'`, `-p 'test_tool_runtime*.py'`, `-p 'test_deep_agent*.py'` and `-p 'test_skill_run*.py'` (bootstrap defaults TEST_PG_DSN). **Do not call real models** (use a fake model/dispatch). Re-run `tasks/platform-capability/line1-offline-replay.py` using the **template's default medication declaration** (not the seven-block stress layout) and report the per-block first-round chars and the estimated first-round tokens for samples 1/4/5.

# Discipline

Do not read or print `.env` or secrets. Do not write to the main database (DDL only in the test database). Do not restart services. Do not commit. Do not touch other worktrees. Keep changes minimal and match the style of surrounding code. Write a report to `tasks/platform-capability/prompts/line1-impl-L5.report.md`.

# Final reply (in Chinese)

- changed files and the reason;
- the template definition (plain-language text as the assistant sees it);
- how both creation paths converge (with the test that proves it);
- the medication skill v0.3 diff summary;
- replay sizes;
- test results;
- anything not done.
