You are a senior backend engineer. Continue in the worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1` (branch `feat/phase3-step1-run-context`, step 1 committed as 69fb98ad2). Implement **step 2 of phase 3, slice 1: "one encounter" input and pinning the model to 27B**. The user has confirmed the plan and authorised this step.

# Read first

1. `tasks/patient-record-platform/phase3-slice1-plan.md` (overall plan, confirmed)
2. `tasks/patient-record-platform/phase3-slice1-wiring-plan.md`: "接线设计 · 1. 输入和固定权限上下文", "平台路由 · 模型", and the "S2" row of the slice table.
3. `tasks/patient-record-platform/phase3-step1-run-context-report.md` (step 1 delivery)

# Scope of this step

1. **Input declaration**: a skill's input schema may declare a field with `type:'encounter'` (input only; it must never appear in outputs).
   - Extend the schemas that need it (`schemas/skill_runs.py`, `schemas/general_authoring.py`, `skill_service.py` version input declaration validation).
   - Extend only the type declaration in frontend `frontend/src/components/skill-editor/types.ts`; leave the picker UI to step 4.
2. **Startup parsing** (both the streaming and the queued launch paths):
   - The request is `general_input.<field> = {encounter_id, version_id}`, and **both** IDs are required.
   - Parse and strongly validate it before any stringification: actor read permission, version ownership, merge resolve, active, readable.
   - In the **same transaction** that creates the general_run, write `encounter_run_bindings` (frozen fields per step 1).
   - Build `RunToolContext.encounter_context` from the binding so step 1's patient-record tools are exposed.
   - Reject:
     - an object with missing IDs;
     - several encounter fields or several encounters;
     - an encounter mixed with an uploaded PDF or an old case_id;
     - a skill that does not declare an encounter but receives one;
     - a skill that declares a required encounter but none is passed.
   - The object must not be stringified into the prompt as a permission vector.
3. **Pin to 27B**:
   - Add an exact task route for runs bound to a patient record (for example `patient_record_skill_run`, pointing at `qwen3.8-27b`; seed it the way existing patient-record routes are seeded).
   - The deep_agent outer loop, the nested patient-record QA, retries and audit for such a run all use that exact route, with no fallback.
   - Fail closed with a clear error when the route is missing, ambiguous, or the resolved model is not 27B.
   - **Do not change the global `general_task` route**. Non-patient-record skills behave exactly as before.
   - MiniMax is permanently banned.
4. `launch_contract_service.py`: add launch-contract validation for encounter general runs only, without affecting other skills.
5. Still **no UI entry point** (step 4). After this step, a correctly formed encounter run can only be started through the API or tests. Explain how this was confirmed.

# Tests (offline, no real model calls)

- Extend `test_skill_runs_api.py`, the routing tests and `test_patient_record_models.py`.
- Add an encounter input contract test covering:
  - queued and streaming paths behave the same;
  - the binding and the run are written in the same transaction (no binding left behind if the run fails);
  - forged or out-of-scope IDs, another user's record, and voided versions are rejected;
  - a mock resolver asserts that every model call (outer, nested, retry) uses the 27B route;
  - a missing or wrong route fails closed;
  - non-patient-record skills are unchanged (regression).
- Run from `backend/`, first confirming that `app` is imported from this worktree: `.venv/bin/python -m unittest discover -s tests -t . -p 'test_skill_run*.py'`, plus `-p 'test_patient_record*.py'` and `-p 'test_*routing*.py'`. If the sandbox blocks something, say what did not run. Claude runs the full suite outside the sandbox.

# Discipline

Do not read or print `.env`/secrets. Do not call real models. Do not write to the local main database (DDL and seeding are verified only against the test database). Do not restart services. Do not commit or push. Do not touch other worktrees (`yxdp2-wt-p3-m1` is running the medication list in parallel). Keep changes minimal and match surrounding style.

# Final reply (in Chinese)

Files changed and why; the route and how it is seeded; how fail-closed works; confirmation that there is still no UI entry; test commands and results; anything not done and open questions.
