You are a senior backend engineer. Work in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planC` (branch `docs/batch-check-plan`, based on main 3f40d2d53).

Your job is to **verify Claude's plan skeleton against the real code and complete it**. This is a planning task only: do not change any production code, tests or databases.

# Read first

1. `tasks/patient-record-platform/batch-check-plan.md`: Claude's skeleton. It is the scope; do not widen it.
2. Decisions doc `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`, sections G, N and E.
3. `tasks/platform-capability/line1-material-blocks-design.md`, section 7 (sharing between skill and workflow; the second slice).
4. Current code for:
   - the encounter skill runtime: `backend/app/services/material_blocks/runtime.py`, plus `general_task_service.py` and `skill_run_service.py` (how one encounter run starts, freezes inputs, saves);
   - workflow V2: `general_workflow_v2_registry.py` and its executors/runtime (iteration, child skill calls, types, saving, resume);
   - the patient record list and ACL services, and existing export helpers.
5. `AGENTS.md` section `## Decision and Execution Standard (Required)`.

# Deliverable

Write `tasks/patient-record-platform/batch-check-plan.v1.md`. Answer every item under "交给 Codex 核实与补全" in the skeleton, with file:line evidence for every claim about the code. It must include:

- what workflow V2 can and cannot do today for this case: iteration over encounters, calling a skill version, `encounter` / `list<encounter>` types, saving each item immediately, failure isolation, resume, and the 50-item limit;
- two options compared:
  - (a) a workflow V2 composition;
  - (b) a dedicated "batch run" service on the skill run page.

  For each: files touched, risks, and how per-child binding, version freeze and reference isolation are guaranteed. End with a recommendation;
- where the summary and the Excel export live (reuse existing export if any);
- the frontend entry points to change;
- the user decisions listed in the skeleton, each annotated with what the code makes cheap or expensive;
- implementation slices (each independently testable) with file scope;
- a test plan: offline contracts, PG tests on a separate `*_test` database, and real acceptance on samples 1/4/5;
- a section "骨架与代码不符之处".

Write the document in Chinese and in plain language. Any local DB queries must be read-only.

# Discipline

- Do not read or print `.env` or secrets.
- Do not change code, tests or databases.
- Do not commit. Do not touch other worktrees. Do not call models.

# Final reply (in Chinese)

A short summary: V2 capability findings, the recommended option and why, the slices, and the skeleton mismatches.
