# Default Agent Chat Phase 1D Smoke Results - 2026-06-25

## Environment

- Branch: `codex/skill-studio-home-ia-simplify`
- Local stack: canonical `scripts/dev/*local-stack.sh`
- Final local env after smoke:
  - `FEATURE_DEFAULT_AGENT_CHAT=true`
  - `EVIDENCE_CONVERGENCE_ENABLED=false`
- ECL smoke temporarily enabled `EVIDENCE_CONVERGENCE_ENABLED=true`, then restored it to the prior local state.

## Code Changes Covered

- D1-A: tightened Default Agent prompt / loop policy in `backend/app/services/default_agent_chat_service.py`.
- D1-B: added per-parent-run `list_skills` soft repeat guard in `OrchestrationState` and short-circuited before DB queries in `orchestration_tools.py`.
- D1-C: folded adjacent completed timeline items in `frontend/src/components/skill-run/runExecutionTimeline.ts`, leaving backend events and `run-progress.ts` untouched.
- D1-D: ran ECL-on smoke through Default Agent -> child Skill.

## Focused Tests

- Backend:
  - `PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_tool_runtime_orchestration_tools -v`
  - Result: 14 passed.
- Frontend:
  - `cd frontend && npx tsx src/components/skill-run/runExecutionTimeline.test.ts`
  - Result: 20 passed.

## Smoke Results

### D1-A Task Policy

Prompt:

> 帮我把“做一次科室用药点评能力调研”拆成几个步骤，并给出第一步要做什么。请按你的默认工作方式处理。

Final run:

- Session: `1d225dbe-bcb9-4c99-bdb8-bb110880bff3`
- Parent run: `ffcda18d-0b95-481c-8934-79ef8fd073a6`
- Status: `success`
- Duration: `36019ms`
- Events:
  - `task_create`: 5
  - `agent_task_created`: 5
  - `task_update`: 2 starts, 1 successful update
  - `completed`: 2 backend events, expected raw backend shape; frontend now folds display.

Notes:

- Initial prompt tightening did not trigger tasks; after making planning/decomposition requests explicit, task tools were used.
- One intermediate `task_update` failed, then a later `task_update` succeeded. This is not a D1 blocker but is worth watching in future prompt/tool polish.

### D1-B list_skills Soft Guard

Prompt:

> 我想做一次现有技能能力盘点，看看有没有适合做药学点评或质控的技能。请不要运行技能，只盘点候选。

Run:

- Session: `ad663744-8e37-406b-9848-02e532f55515`
- Parent run: `e8facd66-1c08-4f40-baa5-587699a63f24`
- Status: `success`
- Duration: `32043ms`
- Events:
  - `list_skills` started: 4
  - first two calls finished
  - third/fourth calls failed via the soft guard path

Interpretation:

- The model still tried to call `list_skills` too many times.
- The deterministic guard stopped extra calls after the allowed budget.
- Unit tests verify the blocked calls short-circuit before DB query and do not consume `child_runs_started`.

### D1-C Completed Event Folding

Verified by frontend unit test:

- Adjacent completed events fold into one displayed timeline item.
- A single completed event remains visible.
- Cancelled progress still wins over stale active work.

Backend behavior is unchanged: both completed events are still stored for audit compatibility.

### D1-D ECL-On Smoke

Temporary setup:

- Set `EVIDENCE_CONVERGENCE_ENABLED=true`.
- Restarted local stack.
- Chose callable ECL Skill with existing bundle:
  - Skill: `t-ppi-v2-a91fc264`
  - Skill ID: `bb250f1e-a478-4c82-ae6d-75c55557c72b`
  - Version: `48ed3a41-bcd7-434f-ae28-b2b24dbbd3c1`

Run:

- Session: `cc42aa7a-a47f-4f88-af8c-65bbe918f9f7`
- Parent run: `e9bf70c4-7ea7-46cd-9beb-25bc649abcd6`
- Child run: `63d16ba8-90da-49c8-acfa-2d6fd3b1b995`
- Parent status: `success`
- Child status: `success`
- Child duration: `290887ms`
- Parent duration: `317256ms`
- Child `run_purpose`: `agent_child_skill`
- Child `parent_run_id`: `e9bf70c4-7ea7-46cd-9beb-25bc649abcd6`
- Artifact: `result.json`, 11121 bytes.

ECL evidence:

- Child `trace_json.evidence_convergence` present.
- Gate summary:
  - checked: 3
  - blocked: 0
  - downgraded: 0
  - evidence_stripped: 0
- Verifier summary:
  - checked: 3
  - stripped: 0
  - downgraded: 1
  - degraded: 1
  - model_purpose: `evidence_verifier`

Interpretation:

- Default Agent can call an ECL child Skill.
- ECL executes inside the child run and is preserved in child trace.
- Child artifact and child result return to Chat through `run_skill`.
- The parent final answer summarized ECL/ref_id evidence successfully.

Cleanup:

- Removed temporary `EVIDENCE_CONVERGENCE_ENABLED=true`.
- Restarted local stack.
- Confirmed effective settings:
  - `feature_default_agent_chat=True`
  - `evidence_convergence_enabled=False`

## Remaining Notes

1. Prompt-only behavior still needs observation. The soft guard is doing useful work because the model still attempted repeated `list_skills`.
2. Task tool usage now triggers for planning requests, but one update failure appeared in smoke; this is a D2/D future prompt/tool ergonomics note, not a D1 blocker.
3. ECL smoke is successful but slow: about 5 minutes end-to-end for parent + child.
4. Completed events still exist twice in raw backend event history by design; D1 only folds display.

## Conclusion

D1 passes:

- D1-A task policy is improved and verified by smoke.
- D1-B deterministic `list_skills` soft guard works and is unit-tested.
- D1-C completed display folding is unit-tested.
- D1-D ECL-on smoke succeeded and settings were restored.
