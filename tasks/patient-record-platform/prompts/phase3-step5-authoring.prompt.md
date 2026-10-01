You are a senior full-stack engineer. Continue in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1` (branch `feat/phase3-step1-run-context`, HEAD 37622d29b). Implement **step 5 of phase 3 slice 1: make the creation assistant aware of patient-record capabilities, and add a pre-publish trial run on a real record**. The user has confirmed the plan and authorised this step.

# Read first

- `tasks/patient-record-platform/phase3-slice1-plan.md` (the 第5步 row)
- `tasks/patient-record-platform/phase3-slice1-wiring-plan.md`: the "接线设计 · 5. 创建助手知晓与发布" section and the S5 row of the slice table
- `tasks/patient-record-platform/skill-inpatient-medication-review-draft.md` (v0.3: the per-step tool needs of a typical patient-record skill, search-query style, ledger, output not wrapped)
- Delivery records for steps 1–4 and the medication list tool registration (`phase3-step*-report.md`, `prompts/phase3-medlist-register.report.md`)
- PR #587 is already in the base: the creation assistant now runs on 27B, budgets are derived, V1 is removed, and the `evidence_required` warning exists. Read `general_authoring_session_service.py`, `general_authoring_agent_service.py`, `general_authoring_service.py`, `schemas/general_authoring.py`, and `llm/prompts/tasks/general_capability_authoring_v1.md`.

# Scope

1. **Host-generated capability projection** (new file `runtime_capability_catalog_service.py`):
   - Contents: available input types (including `encounter`), the six patient-record tools, `search_skill_kb`, and for each one the context it needs, its read/write effect, its evidence boundary, whether it is available, and why not if it isn't.
   - Derive it from the single shared Python definitions (the patient-record tool catalog and the skill KB tool). Mark an item available only if it can actually be generated, executed and authorised in this environment.
   - It contains only product descriptions and IDs. No patient data, endpoints or credentials.
2. **Inject it into both creation paths**:
   - In the conversational creation flow `_run_skill_turn`, re-read it on every turn.
   - In the compatible one-shot draft generation in `general_authoring_service`.
   - Update the following so that the assistant can declare an `encounter` input, choose patient-record tools, and set `evidence_required`:
     - the Pydantic/`AuthoringField` schemas (`encounter` allowed **in inputs only**);
     - the `set_skill_spec` tool schema;
     - both prompts;
     - the candidate validator;
     - apply (**make sure tool declarations are persisted into `tool_runtime_tools_json`**; the current apply mainly covers input/output/authoring_meta);
     - package import validation (development-built packages and Studio-produced packages must normalise to the same valid contract).
   - Unknown tool IDs, or tools that need an encounter context when the skill does not declare an encounter input, must be rejected.
   - Write the key rules from skill draft v0.3 into the creation prompt as **a general guide for patient-record skills**:
     - get the medication list first, then fetch facts as needed;
     - write short topic-style search queries;
     - the per-drug ledger and its verdict criteria;
     - facts cite IDs only;
     - the output is not wrapped;
     - all conclusions are marked "待药师审核".

     This is a guide, not hard-coded content for the medication-review scenario. The platform must contain no specialist rules.
3. **Read-only capability catalogue endpoint and page**:
   - Add `GET /api/v1/skills/runtime-capability-catalog` in `api/v1/skills.py`.
   - On the existing `/skills/capability-catalog` page, add a general "输入与工具" section. Keep the existing clinical method catalogue as is.
4. **Pre-publish trial-run gate (encounter skills only)**:
   - `resolve_publish_readiness` currently gives `general_skip` to every general_flexible skill (`publish_readiness.py:42`). Add an exception for skills that declare an `encounter` input. Publishing requires all of the following:
     - (a) a real, non-mock trial run of this exact skill version on an active record version;
     - (b) that run passed the step-3 report gate (`record_evidence_status` is not a full block and the JSON is valid);
     - (c) a human fact-check approval record: who approved, when, and the approval scope.
   - Reuse `run_purpose='studio_eval'` / the snapshot and the existing `last_dryrun_run_id` / `dryrun_approved_at` fields. The approval metadata goes in `authoring_meta` or `preview`, and **it must not be forgeable through model output or by an ordinary member**: write it only through an admin approval API, and record an audit entry.
   - Cover every promotion path: ordinary publish, listing/import promotion, and anything else you find on site.
   - Non-encounter skills behave as before.
   - Add an approval entry point in the Studio preview page: show the trial-run report link and an "确认已人工核对事实" button.
5. **Do not run real models.** Real 27B creation and trial runs happen in step 6.

# Tests

- Creation:
  - the catalogue is refreshed on every turn;
  - `encounter` is only allowed in inputs;
  - unknown or contextless tools are rejected;
  - both creation paths normalise to the same result;
  - apply persists tool declarations;
  - package import validation.
- Publishing gate:
  - no trial run, a mock trial run, a trial run of another version, a run that failed the gate, no approval, an approval by a member, and model self-reported approval each block publishing;
  - a complete chain can publish;
  - non-encounter skills are unaffected;
  - listing/import promotion paths are covered.
- Frontend:
  - the catalogue page section;
  - the approval button and its permission check.
- Set `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test`.
- From `backend/`, run `-p 'test_general_authoring*.py'`, `-p 'test_skill*.py'`, `-p 'test_patient_record*.py'` and `-p 'test_publish*.py'`.
- Frontend: `npx tsc --noEmit` and the related test scripts.

# Discipline

Do not read or print `.env` or any secrets. Do not write to the main database. Do not restart services. Do not commit. Do not touch other worktrees. Keep changes minimal. Do not add a new registry, product registration, creation entry point, or workflow system.

# Final reply (in Chinese)

The capability projection structure (example), how both creation paths are connected, the rules and permissions of the publishing gate, the promotion paths covered, files changed, test results, and anything not done.
