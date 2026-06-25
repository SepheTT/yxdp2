# Default Agent Chat Phase 1D D2/D3 Plan - 2026-06-25

## 1. One Sentence Decision

D2 and D3 can be planned together, but should not be implemented together.

D2 is product experience polish: make the Default Agent's work visible, calm, and understandable to ordinary users.

D3 is latency/runtime strategy: reduce the cost of simple direct answers without breaking the existing run, progress, cancellation, sandbox, and artifact behavior.

Recommended order:

1. Implement D2 first.
2. Review D2 with real chat screenshots and smoke runs.
3. Then do a separate D3 design review.
4. Implement D3 only after the review confirms the chosen route.

## 2. Current Facts From The Codebase

### Chat Entry

- `backend/app/api/v1/chat.py`
  - `_handle_default_agent_turn(...)` runs the hidden Default Agent as a synthetic `default_agent` tool call.
  - It streams progress with `format_run_progress(...)`.
  - It stores and rehydrates `run_skill` and `default_agent` progress through `_list_session_run_skill_tool_calls(...)`.

### Default Agent Runtime

- `backend/app/services/default_agent_chat_service.py`
  - `_DEFAULT_AGENT_SKILL_MD` is the hidden Default Agent prompt.
  - Phase D1 already tightened simple-answer, task-planning, `list_skills`, and `run_skill` behavior.

- `backend/app/services/deep_agent_tool_runtime_service.py`
  - `_tool_runtime_progress_display(...)` and `_tool_runtime_event_display_payload(...)` already emit user-facing `display_title` and `display_summary` for many runtime events.
  - `run_tool_runtime_agent(...)` currently creates a sandbox session around the whole loop, which is why trivial answers still pay sandbox startup cost.

### Task And Skill Tools

- `backend/app/services/tool_runtime/task_tools.py`
  - Emits `agent_task_created` and `agent_task_updated`.
  - Each event payload includes one compact task plus counts, not a full task list.
  - A user-facing task list must be reconstructed by folding task events by `task_id`.

- `backend/app/services/tool_runtime/orchestration_tools.py`
  - `list_skills` lists callable Skills for the Default Agent.
  - `run_skill` calls an explicit child Skill and emits `child_skill_started` / `child_skill_finished`.
  - D1 already added a soft guard against repeated `list_skills`.

### Current Chat UI

- `frontend/src/components/chat/ChatView.tsx`
  - `ToolInvocationCard` displays tool calls.
  - Current labels still expose some platform language such as "默认 Agent" and "执行技能".
  - It can show run progress with `RunProgressList`.
  - It has artifact download/save/open behavior for `run_skill`, but the Default Agent parent/child relationship is not yet presented as a simple user journey.

- `frontend/src/components/chat/RunProgress.tsx`
  - `RunProgressList` is a compact raw event list.
  - `RunStatusStrip` exists but is not yet a polished ordinary-user Default Agent activity view.

- `frontend/src/components/skill-run/runExecutionTimeline.ts`
  - Maps raw events into product-facing timeline items.
  - D1 folded adjacent completed rows in display only.

- `frontend/src/components/skill-run/RunExecutionTimelinePanel.tsx`
  - Shows a more structured run timeline on skill-run pages.
  - Its language is closer to a run detail page than a chat-first Agent view.

## 3. Product Goal

The user should not have to understand "Default Agent", "runtime", "tool", "child run", or "orchestration".

In Chat, the user should feel:

1. "I asked for something."
2. "The assistant understood whether this is simple or multi-step."
3. "If it needs steps, I can see the plan."
4. "If it uses an existing Skill, I can see which capability was used and why."
5. "If something is blocked or missing, I can understand what is needed next."
6. "If a file/result is generated, I can open or save it without hunting."

This is the UX bar for D2.

D3 is separate. Its user-facing goal is:

1. Simple questions should feel fast.
2. Multi-step work should keep the reliable Agent run behavior.
3. The user should not need to choose between "fast mode" and "agent mode".

## 4. Non-Goals

Do not add these in D2/D3:

- No web search or browser automation.
- No Team Agent, workers, inbox, or message bus.
- No long-term memory.
- No cross-run task system.
- No nested child-run timeline redesign.
- No schema migration unless D3 design proves it is unavoidable.
- No change to medical/evidence/yibao/PPI/Chart-QC gates.
- No new medical-content restriction layer in Default Agent.
- No bypass of the tool registry.
- No broad UI redesign of Chat outside the Default Agent progress/result surface.

## 5. D2: Chat Agent Experience Polish

### 5.1 D2 Objective

D2 should make the existing Default Agent loop readable to ordinary users.

It should not add new backend authority. It should mainly improve:

- Labels.
- Grouping.
- Empty/running/done/error states.
- Task-list presentation.
- Skill-call presentation.
- Result and file surfacing.
- User-friendly blocked/failure messages.

### 5.2 Design Principles

#### Use Everyday Language

Prefer:

- "正在理解需求"
- "已整理任务"
- "正在查找合适的能力"
- "正在调用：医保申诉助手"
- "需要补充文件"
- "已生成结果"

Avoid visible UI language like:

- "Default Agent"
- "tool_runtime_v1"
- "child run"
- "HOST_ORCHESTRATION"
- "run_id"
- "event_type"
- "seq"
- "sandbox"
- "trace_json"

Advanced/debug pages can still expose technical details. Chat should not.

#### Show A Journey, Not A Log

The current event stream is technically useful but feels like a log. D2 should turn it into a small work summary:

1. Understanding.
2. Planning.
3. Using capability.
4. Producing result.
5. Done or needs attention.

Do not show every raw event by default.

#### Keep Chat Calm

The Agent should not dominate the conversation with huge panels. The default state should be compact and scannable:

- One compact status card while running.
- A concise task summary if tasks exist.
- A clear result/action area when done.
- Expandable detail only when useful.

#### Do Not Hide Important Failures

If a child Skill fails because a required file is missing, or a launch contract/evidence gate blocks execution, the user should see the next useful action:

- "这个能力需要先上传医保材料。"
- "这次没有足够证据完成判断。"
- "子任务没有完成，原因是..."

Do not surface raw stack traces in Chat.

### 5.3 D2 User-Facing Surface

#### A. Activity Header In Chat

Replace the generic tool card header for `default_agent` with a user-facing activity header.

Recommended title:

- Running: "正在处理你的请求"
- Success: "已完成"
- Failed: "未能完成"
- Cancelled: "已停止"

Recommended subtitle source:

1. Prefer the latest meaningful `display_title` / `display_summary`.
2. Fall back to mapped event groups.
3. Fall back to "正在执行" only when no useful event exists.

Where:

- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/RunProgress.tsx`
- Possibly a new small component:
  - `frontend/src/components/chat/AgentActivityCard.tsx`

Recommendation:

Create a small dedicated component rather than making `ToolInvocationCard` much larger. Keep `ToolInvocationCard` as the compatibility wrapper and delegate `default_agent` display to `AgentActivityCard`.

#### B. Plan Summary

When `agent_task_created` / `agent_task_updated` events exist, show a small task list.

User-facing rules:

- Show task title and status.
- Show at most 5 tasks by default.
- Use status labels:
  - `pending`: "待处理"
  - `in_progress`: "进行中"
  - `completed`: "已完成"
  - `blocked`: "需要处理"
  - `failed`: "未完成"
- Do not show task IDs by default.
- Do not show raw payload.
- If there are more tasks, show "还有 N 项" and expand on click.

Where:

- Rebuild from the event stream, not from one event.
- Traverse `RunProgressState.events`.
- Read `agent_task_created` and `agent_task_updated`.
- For each `task_id`, keep the latest compact task payload.
- Sort into a stable display order, then show at most 5 tasks by default.
- Prefer a UI-specific helper:
  - `frontend/src/components/chat/agentActivity.ts`

Recommendation:

Keep data merging in `run-progress.ts`; put UI extraction/mapping in a chat UI helper. This avoids making `run-progress.ts` a presentation layer.

#### C. Skill Discovery Summary

When `list_skills` runs, show:

- "正在查找合适的能力"
- If a stable count is available: "找到 X 个可用能力"
- If a stable count is not available: "已找到可用能力"
- If repeat guard triggers: "已找到候选能力，正在从已有候选中选择"

Do not show "list_skills".
Do not show raw keyword unless it is helpful and short.

Where:

- `frontend/src/components/chat/AgentActivityCard.tsx`
- Event mapping helper.

Potential backend polish if needed:

- `backend/app/services/deep_agent_tool_runtime_service.py`
  - Add a display-only count for `list_skills` in `_tool_runtime_progress_display(...)` when `tool_payload.total` is available.
  - This is needed if the UI wants reliable "找到 X 个可用能力" copy.
  - Do not rely on `result_preview` for this count, because long `skills[]` output may truncate later fields.
- `backend/app/services/tool_runtime/orchestration_tools.py`
  - Ensure repeat-limit payload has friendly `display_title` / `display_summary`.
  - D1 already has this; D2 should verify the UI uses it.

#### D. Skill Call Summary

When `run_skill` / `child_skill_started` / `child_skill_finished` occurs, show a plain-language card inside the Agent activity:

- Running: "正在调用：{skill_name}"
- Success: "{skill_name} 已完成"
- Failed: "{skill_name} 未完成"
- Cancelled: "{skill_name} 已停止"

If the child returned warnings or a gate/contract error, show one concise reason and next action.

Do not expose:

- child run id
- parent run id
- run_purpose
- internal status codes unless no better message exists

Where:

- `frontend/src/components/chat/AgentActivityCard.tsx`
- `frontend/src/lib/run-skill-artifacts.ts` if existing result parsing can be reused.

#### E. Result And File Actions

If the Agent or child Skill generated files, the user should see clear actions:

- "打开"
- "下载"
- "保存到资料库"

These already exist for many `run_skill` results in `ToolInvocationCard`. D2 should make sure they also make sense when the run is nested under Default Agent.

Expected behavior:

- The main assistant answer remains short.
- The activity card exposes generated files.
- If a child Skill generated the result, the action label should still be about the result, not about the child run.

Do not duplicate the full report text in both the assistant answer and tool card.

#### F. Expanded Detail

Expanded detail should show a curated timeline, not raw JSON.

Suggested groups:

- "任务"
- "使用的能力"
- "生成的结果"
- "需要注意"

Technical event list may remain behind an "查看详细记录" toggle only if useful for admins. It should be collapsed by default and not required for normal use.

### 5.4 D2 Interaction States

#### Initial

When the Agent starts but no meaningful event has arrived:

- Title: "正在处理你的请求"
- Subtitle: "正在准备"

#### Simple Direct Answer

If the Agent answers without tasks or Skill calls:

- Show no fake task section.
- Show no fake Skill section.
- Render a very compact completion state if the `default_agent` tool card exists.
- Do not show empty task sections.
- Do not imply a plan was created.

Note:

D2 can minimize the card, but it cannot fully remove the underlying `default_agent` tool call. D3 is needed to reduce the latency and avoid unnecessary Agent runtime for simple direct answers.

#### Multi-Step Work

Show:

- The current top-level step.
- A small task list.
- The current capability being used, if any.

#### Skill Call Blocked By Missing Input

Show:

- "需要补充材料"
- Mention the missing input in user language if available.
- Offer the next action in the assistant final answer.

Example:

"医保申诉助手需要申诉材料或费用明细。请先上传相关文件后再试。"

#### Cancelled

Show:

- "已停止"
- Keep completed partial results visible.
- Do not show "运行完成" after cancellation.

D1 tests already protect the terminal state. D2 should protect the display copy.

#### Failed

Show:

- "未能完成"
- One concise reason.
- If retry may help, say what to change before retrying.

Do not show traceback-like text.

### 5.5 D2 Backend Event Copy Audit

D2 may need small backend copy improvements, but only for display fields.

Allowed backend changes:

- Add or refine `display_title` / `display_summary` for events already emitted.
- Add safe summary fields to payloads if already available.
- Keep event type, raw payload, and audit semantics stable.

Candidate files:

- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/app/services/tool_runtime/task_tools.py`
- `backend/app/services/tool_runtime/orchestration_tools.py`

Do not change:

- Registry authorization.
- Tool availability.
- Run lifecycle semantics.
- Evidence/medical/yibao gates.

### 5.6 D2 Frontend Implementation Shape

Recommended minimal implementation:

1. Add a presentation helper:
   - `frontend/src/components/chat/agentActivity.ts`
   - Converts `RunProgressState` into:
     - status
     - headline
     - subtitle
     - tasks
     - skill calls
     - warnings/needs attention
     - artifacts/actions reference if available

2. Add a UI component:
   - `frontend/src/components/chat/AgentActivityCard.tsx`
   - Used only for `inv.toolName === "default_agent"` first.

3. Keep `ToolInvocationCard` compatibility:
   - For `default_agent`, render `AgentActivityCard`.
   - For `run_skill`, preserve existing behavior unless a small shared helper improves both.

4. Reuse existing artifact actions where possible:
   - Avoid writing a second download/save stack.

5. Keep layout compact:
   - No card inside card.
   - No oversized headings.
   - No raw technical labels.
   - Mobile: sections stack cleanly; no horizontal overflow.

### 5.7 D2 Tests

Frontend unit tests:

- `agentActivity` helper:
  - simple direct answer has no fake task list.
  - task events are folded by `task_id` into a concise task list.
  - list_skills event maps to "查找合适的能力".
  - list_skills count is shown only when a stable count is available.
  - repeated list_skills guard maps to "从已有候选中选择".
  - child_skill_started/finished maps to "正在调用/已完成/未完成".
  - cancelled state wins over stale running events.
  - failed state shows a concise failure state.

- `AgentActivityCard` component if test harness supports it:
  - running state.
  - success with task list.
  - child Skill failure.
  - file actions visible when result artifacts exist.

Existing tests to keep passing:

- `frontend/src/components/skill-run/runExecutionTimeline.test.ts`
- Existing chat/run-progress tests.

Backend tests only if display fields are changed:

- Confirm event payload still contains stable `display_title` / `display_summary`.
- If adding `list_skills` count display, confirm the count comes from `tool_payload.total`, not `result_preview`.
- Confirm no raw path or sensitive host details are introduced.

### 5.8 D2 Smoke

Run with `FEATURE_DEFAULT_AGENT_CHAT=true`.

Smoke cases:

1. Simple question:
   - User asks one factual question.
   - UI does not show fake tasks.
   - Activity is compact if the `default_agent` tool card appears.

2. Planning request:
   - User asks to split a task into steps.
   - UI shows a small task list.
   - User can understand what is pending/in progress/done.

3. Skill discovery:
   - User asks for something likely handled by an existing Skill.
   - UI says it is finding a suitable capability.
   - If the model repeats list, repeat guard copy is understandable.

4. Child Skill call:
   - UI shows which capability is being used.
   - Final result appears in the normal result area.

5. Missing file / blocked child:
   - UI explains what is missing in user language.
   - No raw stack trace.

6. Cancel:
   - User stops while running.
   - UI says stopped.
   - No contradictory completed headline.

7. Mobile viewport:
   - Activity card remains readable.
   - Buttons do not overflow.
   - Long skill names wrap cleanly.

### 5.9 D2 Acceptance Criteria

D2 is done when:

- Ordinary users can understand the Agent's progress without knowing tools/runs/runtime.
- Default Agent activity uses user-facing labels.
- Task plan is shown as a compact task list.
- Skill discovery and Skill calls are understandable.
- Blocked/missing-input states tell the user what to do next.
- Generated files remain easy to open/download/save.
- Technical details are hidden by default.
- Existing run_skill and pinned Skill behavior does not regress.
- No new authority is added.

## 6. D3: Trivial Answer Latency Strategy

### 6.1 D3 Objective

D3 should reduce the latency cost for simple Chat turns without damaging the Agent loop.

The problem:

- Today, when Default Agent Chat is enabled, normal chat turns enter `_handle_default_agent_turn(...)`.
- The hidden Default Agent uses `tool_runtime_v1`.
- `run_tool_runtime_agent(...)` creates a sandbox session around the whole loop.
- Even simple direct answers can pay sandbox startup cost.

The product goal:

- Simple questions should feel close to ordinary chat.
- Multi-step work should still use the reliable Default Agent run.
- Users should not need to choose modes.

### 6.2 D3 Must Not Break

D3 must preserve:

- Stop/cancel behavior.
- Progress streaming.
- Run history hydration.
- Artifact collection.
- File access boundaries.
- `task_create` / `task_update`.
- `list_skills` / `run_skill`.
- Child Skill gates.
- Sandbox isolation for file/command tools.
- `FEATURE_DEFAULT_AGENT_CHAT=false` old behavior.
- Pinned Skill bypass.

### 6.3 D3 Options

#### Option A: Do Nothing For Now

Keep all normal Chat turns in Default Agent runtime.

Pros:

- Safest.
- No new routing ambiguity.
- Product can continue learning from pilot usage.

Cons:

- Simple answers remain slow.
- Users may feel Chat is heavy for basic questions.

Use this if D2 reveals that Agent reliability is more important than speed for the pilot group.

#### Option B: Lightweight Preflight Router

Before starting Default Agent runtime, run a cheap classification step:

- Direct answer.
- Needs Agent run.
- Needs existing Skill.
- Needs files/tools.

Only high-confidence direct answers bypass Default Agent runtime.

Pros:

- Avoids sandbox cost for simple questions.
- Does not require deep runtime refactor.

Cons:

- Adds another model decision.
- Misclassification can make a multi-step request too shallow.
- Needs careful prompt and fallback.

Guardrails:

- Only bypass on high confidence.
- Never bypass when the user asks to plan, research, compare, generate files, use uploaded files, call a Skill, or perform multi-step work.
- Never bypass when there are uploaded files or selected references.
- If uncertain, use Default Agent.

Where:

- `backend/app/api/v1/chat.py`
  - Before `_handle_default_agent_turn(...)`.
- Possibly a small service:
  - `backend/app/services/default_agent_chat_router_service.py`

User-facing behavior:

- No visible mode switch.
- Direct answer appears as normal assistant response.
- If routed into Agent, D2 activity UI appears.

#### Option C: Lazy Sandbox Inside Runtime

Change runtime so sandbox is created only when a sandbox-backed tool is actually needed.

Pros:

- Architecturally cleaner.
- Keeps one Agent reasoning loop.
- Direct-answer Default Agent turns can avoid sandbox without a separate router.

Cons:

- More invasive.
- Current runtime assumes `create_sandbox_session(...)` wraps the whole loop.
- Tool dispatch, cancellation, artifact collection, and cleanup need careful audit.

Affected area:

- `backend/app/services/deep_agent_tool_runtime_service.py`
- sandbox-backed tools:
  - read/write/list files
  - execute command
- artifact collection and sandbox cleanup

Open questions:

- Can host-only tools such as task/list_skills/run_skill operate before sandbox exists?
- How does a later sandbox start receive runtime files?
- What happens if a sandbox tool is requested after several host-only steps?
- How do cancellation and cleanup work if sandbox was never created?
- How are artifacts collected when no sandbox existed?

This option needs a separate design review before coding.

#### Option D: Hybrid

Use a narrow preflight first, then consider lazy sandbox later.

Pros:

- Lower near-term risk.
- Lets product learn whether speed matters enough to justify runtime refactor.

Cons:

- May leave some avoidable latency.
- Could later be replaced by lazy sandbox.

### 6.4 Recommended D3 Direction

Do not implement D3 in the same batch as D2.

Recommended path:

1. After D2, collect timings:
   - simple direct answer
   - planning request
   - child Skill call
   - file/tool request

2. Write a short D3 design note comparing:
   - Option B preflight
   - Option C lazy sandbox

3. Prefer Option B first only if:
   - latency is a real user pain after D2,
   - direct-answer classification is easy to make conservative,
   - misclassification can safely fall back to Default Agent.

4. Prefer Option C only if:
   - code audit shows sandbox lifecycle can become lazy without destabilizing cancellation/artifacts/tool dispatch,
   - tests can cover no-sandbox, late-sandbox, and cancelled-before-sandbox cases.

Default recommendation:

> D3 should start with a conservative preflight prototype, not lazy sandbox, unless a code audit proves lazy sandbox is smaller than expected.

Reason:

The biggest user-visible pain is simple-answer latency. A conservative preflight can solve that without changing the runtime's sandbox lifecycle. Lazy sandbox may be better long-term, but it touches more assumptions.

### 6.5 D3 Preflight Design If Chosen

Preflight should return:

- `direct_answer`
- `agent_run`

Do not expose more categories in UI at first.

Internal classification can include reasons:

- simple factual/definition question
- conversation-only
- multi-step
- file/reference dependent
- skill likely needed
- generation/artifact likely needed

Bypass rules:

Direct answer is allowed only when all are true:

- No uploaded files or referenced files.
- User does not ask to generate/edit/download/save a file.
- User does not ask to use a Skill/capability.
- User does not ask for planning, research, audit, comparison, workflow, or step-by-step execution.
- User does not ask for command execution or file operations.
- Classifier confidence is high.

If any rule is uncertain, route to Default Agent.

### 6.6 D3 Tests If Preflight Is Chosen

Backend tests:

- Simple factual question routes direct.
- Multi-step planning routes Agent.
- Uploaded file routes Agent.
- "帮我生成文件" routes Agent.
- "调用某某技能" routes Agent.
- Unclear request routes Agent.
- Feature flag off keeps old behavior.
- Pinned Skill still bypasses Default Agent and preflight.

Smoke:

- Measure simple-answer latency before/after.
- Confirm direct path does not create Default Agent run.
- Confirm Agent path still streams progress.
- Confirm Stop still works on Agent path.

### 6.7 D3 Tests If Lazy Sandbox Is Chosen

Backend tests:

- Direct answer completes without creating sandbox.
- Task-only run completes without sandbox if no sandbox tool is used.
- list_skills-only run completes without sandbox if no sandbox tool is used.
- run_skill child call behavior is correct.
- First file/command tool creates sandbox exactly once.
- Runtime files are mounted when sandbox starts late.
- Cancel before sandbox creation is clean.
- Cancel after sandbox creation is clean.
- Artifact collection works when sandbox exists.
- No-artifact direct answer does not try to collect from missing sandbox.

Smoke:

- Simple answer latency.
- Planning request with task tools.
- Skill discovery.
- Child Skill call.
- File-producing request.
- Cancel during each path.

## 7. Combined Roadmap

### Step 1: D2 Plan Review

Ask for review of this file.

Review focus:

- Is the UI language ordinary-user friendly?
- Are the important Agent states represented?
- Is anything overbuilt?
- Are failure/blocked states clear?
- Does the plan avoid technical leakage?

### Step 2: D2 Implementation

Recommended first D2 commit:

- Add Agent activity mapping helper.
- Add `AgentActivityCard`.
- Use it for `default_agent` tool calls in Chat.
- Add unit tests for mapping.
- Include task-event folding by `task_id`.

Recommended second D2 commit if needed:

- Small backend display copy improvements, especially reliable `list_skills` count display if the UI uses "找到 X 个可用能力".
- Artifact/result surfacing polish.
- Mobile polish.
- Smoke results doc.

Do not include D3 code in D2 commits.

### Step 3: D2 Smoke And Review

Run the D2 smoke cases and capture screenshots or concise notes.

Write:

- `tasks/default-agent-chat-phase-1d-d2-smoke-results-2026-06-25.md`

### Step 4: D3 Design Review

Create a shorter D3-specific design note after D2:

- timing data
- Option B vs Option C decision
- exact implementation file list
- tests
- rollback behavior

### Step 5: D3 Implementation

Implement only the reviewed D3 direction.

## 8. Suggested D2 File Scope

Likely frontend files:

- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/RunProgress.tsx`
- `frontend/src/components/chat/AgentActivityCard.tsx` (new)
- `frontend/src/components/chat/agentActivity.ts` (new)
- `frontend/src/components/chat/agentActivity.test.ts` (new)
- Existing artifact helpers if needed:
  - `frontend/src/lib/run-skill-artifacts.ts`
  - `frontend/src/components/chat/useSavedArtifacts.ts`

Potential backend files only if display copy needs improvement:

- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/app/services/tool_runtime/task_tools.py`
- `backend/app/services/tool_runtime/orchestration_tools.py`

Likely docs:

- `tasks/default-agent-chat-phase-1d-d2-smoke-results-2026-06-25.md`

## 9. Suggested D3 File Scope

If preflight is chosen:

- `backend/app/api/v1/chat.py`
- `backend/app/services/default_agent_chat_router_service.py` (new, optional)
- backend tests for routing decisions.

If lazy sandbox is chosen:

- `backend/app/services/deep_agent_tool_runtime_service.py`
- sandbox adapter/session code as needed.
- broader runtime tests.

Do not touch D3 until D2 is reviewed.

## 10. Risks

### D2 Risks

- UI becomes too verbose.
- UI hides important blocked/failure states.
- New component duplicates existing artifact action logic.
- Technical terms leak into ordinary Chat.
- Mobile layout becomes crowded.

Mitigation:

- Keep collapsed default.
- Show only the current useful state.
- Use plain-language labels.
- Reuse existing artifact actions.
- Test mobile viewport.

### D3 Risks

- Preflight routes a complex task to direct answer.
- Lazy sandbox breaks cancellation or artifact collection.
- User sees inconsistent behavior between simple and complex turns.
- Debugging becomes harder if routing decisions are hidden.

Mitigation:

- Route uncertain cases to Agent.
- Store preflight decision in internal metadata/logs, not as user-facing clutter.
- Keep feature flag.
- Add focused tests and smoke.

## 11. What Not To Do Next

Do not start with D3.

Do not redesign the whole Chat page.

Do not add nested child-run timeline UI.

Do not expose raw events as the main user experience.

Do not introduce web/network tools as part of D2/D3.

Do not add a user-visible "Agent mode" switch for this phase.

Do not weaken medical/evidence/yibao/PPI/Chart-QC boundaries for nicer UI.

## 12. Final Recommendation

Start D2 now.

First implementation task:

> Add an ordinary-user Agent activity card for `default_agent` tool calls in Chat. It should summarize current status, task plan, Skill discovery, Skill calls, blocked states, and result actions using plain language, while keeping raw technical event details collapsed or hidden.

After D2 is implemented and smoke-tested, decide D3 from timing data.

Do not implement D3 until after that decision.
