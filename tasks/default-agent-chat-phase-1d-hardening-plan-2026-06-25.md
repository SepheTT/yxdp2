# Default Agent Chat Phase 1D Hardening Plan - 2026-06-25

## 1. Conclusion

Phase 1D is not a new capability expansion phase. It is the hardening phase that turns the Phase 1A/1B/1C Default Agent loop from "works" into "usable and predictable".

Phase 1C passed:

- Normal Chat can route into the hidden Default Agent when `FEATURE_DEFAULT_AGENT_CHAT=true`.
- Default Agent can use run-local task tools.
- Default Agent can discover Skills with `list_skills`.
- Default Agent can call a child Skill with `run_skill`.
- Pinned Skill Chat still bypasses Default Agent.
- Stop/cancel lands on a clean cancelled parent run.
- A child Skill's `launch_contract` boundary was not bypassed.

Phase 1D should fix the observed product rough edges without expanding authority:

- Reduce repeated `list_skills` calls.
- Make multi-step requests more consistently use task tools.
- Run one ECL-on smoke to verify child ECL output returns cleanly to Chat.
- Remove or collapse duplicate completed rows.
- Improve Chat progress/timeline readability.
- Later, reduce trivial-answer latency through a carefully designed preflight or lazy sandbox path.

## 2. Scope

### In Scope

- Default Agent prompt / loop-control tightening.
- A small `list_skills` repeat guard, if prompt-only tightening is insufficient.
- One ECL-on smoke, if the local environment has an ECL child Skill and can safely enable `EVIDENCE_CONVERGENCE_ENABLED=true` for a local pilot.
- Completed-event de-duplication or frontend terminal-event folding.
- Chat progress and timeline presentation polish for Default Agent, task tools, and child Skill calls.
- Design for trivial-answer preflight / lazy sandbox, with implementation only after separate review.

### Out of Scope

- No `web_search`, `web_fetch`, browser automation, or network browsing tools.
- No Team Agent, worker inbox, message bus, or multi-agent coordination.
- No long-term memory.
- No cross-run task table.
- No schema migration unless a smoke exposes a real blocker.
- No medical-content restriction layer in Default Agent.
- No bypass of `medical_strict`, evidence gates, `launch_contract`, PPI/Chart-QC, yibao, or document finalizers.
- No ordinary Skill access to orchestration tools.

## 3. Code Facts To Preserve

### Default Agent Substrate

- Hidden substrate is created in `backend/app/services/default_agent_chat_service.py`.
- The Default Agent prompt is `_DEFAULT_AGENT_SKILL_MD`.
- The active policy is `DEFAULT_AGENT_POLICY`.
- `network_enabled=false` must stay false in Phase 1D.
- `task_tools_enabled=true` and `orchestration_tools_enabled=true` remain limited to the hidden substrate.

### Orchestration Tools

- `list_skills` and `run_skill` live in `backend/app/services/tool_runtime/orchestration_tools.py`.
- `run_skill` already requires explicit `skill_id` or `skill_name`; no auto-match.
- `run_skill` already rejects calling `DEFAULT_AGENT_SKILL_ID`.
- `run_skill` uses a fresh DB connection for child `run_skill_sync`.
- Child runs use `run_purpose="agent_child_skill"` and `parent_run_id=parent run id`.
- Child depth is structurally bounded because ordinary child Skills do not receive orchestration tools.
- Child count budget currently applies only to `run_skill`; `list_skills` has no budget.

### Dispatch State

- Runtime state lives in `backend/app/services/tool_runtime/sandbox_dispatch_context.py`.
- `OrchestrationState` currently tracks child skill run budget.
- A `list_skills` repeat counter can be added here without schema changes.

### Completed Events

There are two completed-like events on successful runs:

1. Runtime event from `backend/app/services/deep_agent_tool_runtime_service.py`:
   - `emit("completed", "done", "completed", display_title="运行完成")`
2. Terminal run event from `backend/app/services/general_task_service.py`:
   - `append_general_run_event(event_type="completed", label="执行完成")`

This is not Default-Agent-specific. It affects any successful `run_skill_sync` flow. Phase 1D must avoid breaking audit semantics while cleaning UI duplication.

### Frontend Progress

- Run progress merge is in `frontend/src/lib/run-progress.ts`.
- Chat progress rendering is in `frontend/src/components/chat/ChatView.tsx`.
- Timeline event mapping is in `frontend/src/components/skill-run/runExecutionTimeline.ts`.
- Timeline panel is in `frontend/src/components/skill-run/RunExecutionTimelinePanel.tsx`.

## 4. Recommended Development Batches

Phase 1D can be planned as one roadmap, but should be developed in two or three small batches.

### D1: Behavior And Low-Risk Event Hardening

This is the first implementation batch and can be done in one pass.

Goals:

- Make Default Agent less repetitive.
- Make multi-step work more likely to create/update run-local tasks.
- Add a small repeat guard for `list_skills`.
- Run ECL-on smoke.
- Fix or fold duplicate completed event display.

Files likely involved:

- `backend/app/services/default_agent_chat_service.py`
- `backend/app/services/tool_runtime/orchestration_tools.py`
- `backend/app/services/tool_runtime/sandbox_dispatch_context.py`
- `backend/tests/unit/test_tool_runtime_orchestration_tools.py`
- `frontend/src/components/skill-run/runExecutionTimeline.ts`
- `frontend/src/components/skill-run/runExecutionTimeline.test.ts`
- New or updated `tasks/default-agent-chat-phase-1d-smoke-results-2026-06-25.md`

#### D1-A: Default Agent Prompt / Loop-Control

Change `_DEFAULT_AGENT_SKILL_MD` so the agent has a stronger operating policy:

- For simple factual questions, answer directly without task tools or Skill calls.
- For multi-step requests, create a concise task plan first.
- Keep tasks run-local and lightweight; do not create task noise for one-step answers.
- Use `list_skills` at most once per user turn unless the first result is empty and a narrower keyword is genuinely needed.
- After `list_skills` returns candidates, pick from the returned candidates; do not repeatedly browse the same list.
- Use `run_skill` only with an explicit `skill_id` or exact `skill_name` returned by `list_skills`.
- If a child Skill fails due to its own gate or contract, report that honestly instead of retrying random Skills.

Acceptance:

- Case 2-style multi-step prompt triggers at least one `task_create` in a focused smoke.
- Case 3-style skill discovery does not repeatedly call `list_skills` in the same parent run.
- Trivial answer should still not call `run_skill`.

#### D1-B: `list_skills` Soft Repeat Guard

Add a small guard only if prompt tightening is not enough, or add it in the same D1 batch as defense in depth.

Recommended behavior:

- Track `list_skills` calls per parent run in `SandboxDispatchContext.orchestration_state`.
- Short-circuit before any DB query when the repeat guard blocks the call.
- Allow the first broad `list_skills` call.
- Allow one additional narrowed keyword call if keyword differs.
- After the limit, return a structured tool result:
  - `ok=false`
  - `code="list_skills_repeat_limit"`
  - `display_title="已列出可用技能"`
  - `display_summary="请从已有候选中选择 skill_id，不要重复列出"`
- Do not use this guard for security. It is product loop control only.
- A blocked repeat still consumes the model/tool round, but it must not hit the database; `max_steps=24` remains the hard fallback if the model ignores the guard.

Implementation options:

- Add fields to `OrchestrationState`, for example:
  - `list_skills_calls: int = 0`
  - `list_skills_keywords_seen: set[str]`
  - `reserve_list_skills(keyword: str | None) -> tuple[bool, dict]`
- Keep defaults conservative:
  - broad calls: 1
  - total calls: 2 or 3
- Do not add DB tables.
- Do not change registry realms.

Tests:

- Default Agent can call `list_skills` once.
- A different keyword can be allowed if policy chooses total limit 2.
- Exceeding the limit returns `list_skills_repeat_limit`.
- Exceeding the limit does not execute the DB-backed skill listing query.
- Repeated `list_skills` calls do not consume the child `run_skill` budget (`child_runs_started` stays unchanged).
- Guard state is per parent run and does not leak across fresh `OrchestrationState` instances.
- Ordinary Skills still cannot receive orchestration tools.

#### D1-C: Completed Event De-Dup / Folding

Preferred first implementation:

- Frontend folding, not backend event deletion.
- Keep both backend events for audit compatibility.
- Implement folding in `frontend/src/components/skill-run/runExecutionTimeline.ts`.
- Do not remove or rewrite events in `frontend/src/lib/run-progress.ts`; that file is the seq-merge / terminal-state data layer.
- Collapse adjacent successful terminal `completed` timeline items for display.
- Pick the richer event for display:
  - Prefer payload with `display_title/display_summary` when available.
  - Preserve latest run status logic.

Alternative backend implementation:

- Change `general_task_service.py` to append terminal event only when runtime did not already emit a completed event.
- This is riskier because it changes event history semantics for all run_skill flows.
- Do not choose this unless frontend folding is impossible.

Acceptance:

- Timeline "recent events" does not show two indistinguishable "运行完成" rows for one successful run.
- `pickCurrentTimelineItem` still shows a completed headline for successful runs.
- Existing run_skill and pinned skill completed states remain terminal and refresh-safe.
- Cancelled state still wins over stale or late progress.

#### D1-D: ECL-On Smoke

This is a validation task, not a feature build.

Purpose:

- Confirm a Default Agent parent run can call an ECL child Skill.
- Confirm the child ECL gate/verifier executes when `EVIDENCE_CONVERGENCE_ENABLED=true`.
- Confirm `output_object` / `convergence_trace` / artifacts, if produced, return through child run and Chat tool result without being lost.

Setup:

- Use local env only.
- Temporarily set `EVIDENCE_CONVERGENCE_ENABLED=true`.
- Restart backend with canonical scripts.
- Choose a visible / callable `general_flexible` Skill with `evidence_convergence_json.enabled=true`, such as one of the `t-ppi-v2-*` Skills if present and ready.
- Run a minimal Default Agent prompt that explicitly calls that Skill.
- Restore the previous env value after smoke unless user decides ECL-on should stay enabled.
- If no callable ECL Skill exists in the local environment, record "ECL smoke unavailable in this environment" and do not block D1-A/B/C.

Evidence:

- Parent run id.
- Child run id.
- Child `status`.
- Child `trace_json.evidence_convergence` or equivalent detail API field.
- Any `convergence_gate` event.
- Chat final answer / tool result shape.

Acceptance:

- If child succeeds: ECL trace is present and not stripped from child detail.
- If child fails due to ECL input or contract: failure is explicit and comes from child Skill/ECL, not Default Agent bypass.
- If no callable ECL child Skill exists: the smoke is deferred with an explicit environment note; D1-A/B/C can still pass.
- This smoke result is recorded in `tasks/`.

## 5. D2: Progress And Timeline Product Polish

D2 should start only after D1 gives cleaner event behavior.

Goals:

- Make Default Agent progress readable to ordinary users.
- Avoid exposing raw runtime terms unless useful.
- Make task plan, task updates, skill discovery, and child Skill calls visually understandable in Chat.

Likely files:

- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/skill-run/runExecutionTimeline.ts`
- `frontend/src/components/skill-run/RunExecutionTimelinePanel.tsx`
- `frontend/src/lib/run-progress.ts`
- Possibly small backend display-title changes in:
  - `backend/app/services/tool_runtime/task_tools.py`
  - `backend/app/services/tool_runtime/orchestration_tools.py`
  - `backend/app/services/deep_agent_tool_runtime_service.py`

Product display goals:

- `default_agent` card label: "默认 Agent" or "正在处理".
- Task events:
  - `agent_task_created`: "创建任务"
  - `agent_task_updated`: "更新任务"
- Skill discovery:
  - `list_skills`: "查找可用技能"
- Child Skill:
  - `child_skill_started`: "调用子技能"
  - `child_skill_finished`: show child skill name and final status.
- Gate/contract failures:
  - Show concise reason without hiding failure.

Acceptance:

- A user can understand what the agent is doing without reading raw JSON.
- Existing pinned Skill progress is not degraded.
- No nested timeline redesign is required.
- No schema change.

## 6. D3: Trivial Answer Latency Strategy

D3 is the most delicate part of Phase 1D and should receive a separate design review before coding.

Problem:

- `run_tool_runtime_agent` currently creates a sandbox session around the entire loop.
- Even trivial direct answers pay sandbox/runtime startup cost.
- Phase 1C observed a trivial answer runtime of about 6.7s.

Do not rush this into D1.

Candidate strategies:

### Option A: Lightweight Preflight Router

Before entering Default Agent runtime, run a cheap model/classifier step:

- `direct_answer`
- `default_agent_needed`
- `pinned_skill` remains unchanged

Pros:

- Avoids sandbox for simple questions.

Risks:

- False negatives: a request that needed tools may be answered directly.
- Adds another LLM call and policy surface.
- Needs clear observability.

### Option B: Lazy Sandbox Creation

Change `tool_runtime_v1` so sandbox starts only when a sandbox tool is actually needed.

Pros:

- Keeps one-agent mental model.
- Direct reasoning can happen without container startup.

Risks:

- Larger runtime refactor.
- Many tools assume `session` exists.
- Needs careful cancellation, artifact, and tool dispatch handling.

### Option C: Keep Current Behavior For Pilot

Accept the latency for early pilot and fix higher-friction behavior first.

Pros:

- Lowest risk.
- Lets the product learn whether Default Agent is useful before optimizing.

Risks:

- Chat may feel slow for simple questions.

Recommended D3 direction:

- First design lazy sandbox feasibility.
- If too invasive, implement a narrow preflight with high-confidence direct-answer only.
- Keep an escape hatch so users can force Agent mode later if needed.

## 7. Rollout Order

Recommended order:

1. D1-A prompt / loop-control.
2. D1-B `list_skills` soft guard.
3. D1-C completed event frontend folding.
4. D1-D ECL-on smoke.
5. Review D1 results.
6. D2 progress/timeline polish.
7. Separate D3 design review for trivial-answer latency.
8. D3 implementation only after review.

What can be done in one coding pass:

- D1-A
- D1-B
- D1-C
- D1-D smoke, when a callable local ECL Skill is available

What should not be bundled into the same pass:

- D2 larger UI polish.
- D3 preflight / lazy sandbox.

## 8. Tests

Backend unit tests:

- Default Agent prompt bootstrap still produces a ready published substrate.
- `list_skills` guard allows initial call and blocks excessive repeats.
- Guard result is structured and user-readable.
- Ordinary Skills still cannot access orchestration tools.
- `run_skill` explicit target / no auto-match behavior remains unchanged.
- Child run budget remains unaffected by `list_skills` unless intentionally changed.

Frontend tests:

- Run progress merge remains seq-deduped.
- Completed-event folding removes duplicate display without losing terminal state.
- A single completed event is not hidden.
- Cancelled state still wins over stale progress.

Smoke:

- Re-run Phase 1C Cases 1, 2/2B, 3, 4B, 5.
- Add ECL-on smoke.
- If ECL smoke is unavailable, record the exact missing prerequisite.
- Record results in a new `tasks/default-agent-chat-phase-1d-smoke-results-2026-06-25.md`.

## 9. Risks

### Prompt-Only Changes May Not Be Enough

The model may still repeat `list_skills`. That is why the soft guard is included as a small, deterministic fallback.

### Completed Event De-Dup Could Hide Useful Audit Signals

Do display folding first. Do not delete backend events unless a later review proves that backend de-duping is safe.

### ECL Smoke May Fail Because Of Fixture/Environment, Not Default Agent

If ECL child fails, classify the failure source:

- ECL input/config failure.
- Child Skill failure.
- Default Agent orchestration failure.
- Chat result surfacing failure.

Only the last two are Phase 1D blockers.

### Preflight / Lazy Sandbox Can Break Agent Semantics

This is why D3 must be separately designed and reviewed.

## 10. Explicit Non-Goals

Do not add:

- Web tools.
- Team Agent.
- Agent worker inbox.
- Message bus.
- Long-term memory.
- Cross-run task state.
- Host filesystem access.
- New medical restriction policy in Default Agent.
- Any route that lets ordinary Skills request `HOST_ORCHESTRATION`.

## 11. Decision

Recommended immediate action:

> Implement D1 only: prompt / loop-control, `list_skills` soft guard, completed-event display folding, and ECL-on smoke.

Do not implement D2/D3 in the same commit.

D1 is the smallest useful Phase 1D coding batch because it directly addresses the Phase 1C findings while keeping platform authority unchanged.

First minimal implementation task:

> Start with D1-A + D1-B together: tighten `_DEFAULT_AGENT_SKILL_MD`, then add the `OrchestrationState` `list_skills` repeat guard before the DB query path. Add guard unit tests and confirm existing orchestration safety tests still pass.
