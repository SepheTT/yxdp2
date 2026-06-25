# Default Agent Chat Phase 1D-D3 Preflight Routing Plan - 2026-06-26

## 1. Decision

D3 should be implemented as a conservative preflight router.

The goal is:

> When a user sends an ordinary Chat message that clearly does not need planning, tools, files, sandbox execution, or Skill orchestration, yxdp2 should answer through the existing ordinary Chat path instead of starting the hidden Default Agent runtime.

This means D3 is not a lazy sandbox refactor.

D3 can be planned in one document and developed in one implementation batch because the chosen cut is small:

- add a narrow preflight decision before `_handle_default_agent_turn(...)`;
- keep the existing ordinary Chat path unchanged;
- keep the existing Default Agent path unchanged for every non-trivial or uncertain request;
- add focused unit tests and smoke checks.

## 2. Current Code Facts

### Chat Entry

- File: `backend/app/api/v1/chat.py`
- Function: `api_send_message(...)`
- Current order:
  1. save user message;
  2. pinned Skill session branch;
  3. if `FEATURE_DEFAULT_AGENT_CHAT=true`, route all ordinary turns into `_handle_default_agent_turn(...)`;
  4. otherwise fall through to the existing ordinary Chat generator.

### Default Agent Runtime

- File: `backend/app/api/v1/chat.py`
- Function: `_handle_default_agent_turn(...)`
- It creates a synthetic `default_agent` tool call and runs the hidden substrate via `run_skill_sync(...)`.

- File: `backend/app/services/default_agent_chat_service.py`
- Function: `ensure_default_agent_chat_skill(...)`
- Hidden substrate policy enables task tools and orchestration tools, keeps `network_enabled=false`, and uses `tool_runtime_v1`.

- File: `backend/app/services/deep_agent_tool_runtime_service.py`
- Function: `run_tool_runtime_agent(...)`
- It stages files and enters `with create_sandbox_session(...)` before the reasoning/tool loop.
- Therefore a trivial direct answer can still pay sandbox startup cost if it enters Default Agent.

### D2 UI

- File: `frontend/src/components/chat/ChatView.tsx`
- `default_agent` tool invocations render through `AgentActivityCard`.
- Ordinary Chat answers do not need an Agent activity card.

## 3. D3 Product Goal

D3 should make Chat feel natural:

- User says a simple thing like "PPI 是什么？" or "你好" -> fast ordinary answer, no Agent progress card, no sandbox.
- User asks for work like "帮我做调研", "生成文件", "调用某个能力", "拆解任务", "根据附件处理" -> Default Agent runs as it does now.
- User does not need to choose a mode.
- If the router is unsure, choose Default Agent.

The product win is latency and calmness for simple chat, not new Agent capability.

## 4. Non-Goals

Do not include these in D3:

- no lazy sandbox lifecycle refactor;
- no change to `create_sandbox_session(...)`;
- no web_search or web_fetch;
- no browser automation;
- no Team Agent;
- no message bus or inbox;
- no long-term memory;
- no cross-run task table;
- no schema migration;
- no new medical-content restriction layer;
- no registry or realm changes;
- no change to evidence gates, launch contracts, yibao/document finalizers, PPI, or Chart-QC behavior.

## 5. Recommended Implementation

### 5.1 Add a Feature Flag

File: `backend/app/core/config.py`

Add:

- `feature_default_agent_preflight: bool`
- Env: `FEATURE_DEFAULT_AGENT_PREFLIGHT`
- Default: `false`

Behavior:

- If `FEATURE_DEFAULT_AGENT_CHAT=false`, old ordinary Chat behavior remains.
- If `FEATURE_DEFAULT_AGENT_CHAT=true` and `FEATURE_DEFAULT_AGENT_PREFLIGHT=false`, current Default Agent behavior remains.
- If both are true, run the conservative preflight before deciding whether to call `_handle_default_agent_turn(...)`.

Why add a second flag:

- It lets us merge D3 behind a switch.
- It lets local/pilot users compare latency and false routing safely.
- It avoids changing every Default Agent pilot user at once.

### 5.2 Add a Small Router Service

New file:

- `backend/app/services/default_agent_preflight_service.py`

Suggested API:

```python
from dataclasses import dataclass
from typing import Literal

Route = Literal["direct_chat", "agent_run"]

@dataclass(frozen=True)
class DefaultAgentPreflightDecision:
    route: Route
    reason: str
    matched_rule: str
    confidence: str  # "high" for direct, "conservative" for agent

def decide_default_agent_route(
    *,
    user_message: str,
    runtime_file_ids: list[str] | None,
    has_default_skill: bool,
) -> DefaultAgentPreflightDecision:
    ...
```

This service should be deterministic for D3. Do not call another LLM for the preflight.

Why deterministic:

- A classifier LLM would add latency to the supposedly fast path.
- A classifier LLM can still hallucinate intent.
- A high-precision heuristic is good enough for D3 because uncertain cases route to Default Agent.

### 5.3 Conservative Routing Rules

Route to `agent_run` if any rule matches:

- there are uploaded files or referenced files;
- the session has `default_skill_id`;
  - This preserves current behavior when `FEATURE_DEFAULT_AGENT_CHAT=true`: such turns already go through the hidden Default Agent branch before the ordinary Chat default-Skill hint can apply.
  - D3 should not introduce a new direct bypass for these sessions.
- the message is long or structured:
  - length above a conservative threshold, for example 240 Chinese/ASCII characters;
  - contains multiple lines;
  - contains bullet markers or numbered step lists;
- user asks for planning or task work:
  - "计划", "规划", "拆解", "步骤", "任务", "待办", "流程", "方案", "roadmap";
- user asks for research or comparison:
  - "调研", "研究", "搜索", "联网", "查资料", "浏览", "对比", "比较", "评估", "审计", "review";
- user asks to create, edit, export, save, download, or produce a file:
  - "生成", "写一份", "整理成", "导出", "下载", "保存", "预览", "文件", "文档", "报告", "PPT", "PDF", "Excel", "CSV", "HTML", "表格";
- user asks to call or use an existing capability:
  - "技能", "能力", "调用", "运行", "执行", "工具", "脚本", "命令", "sandbox";
- user refers to previous execution or artifacts:
  - "继续", "上面", "刚才", "之前", "这个结果", "这个文件";
- user asks for multi-step operational work with verbs like:
  - "帮我做", "处理一下", "跑一下", "执行一下", "弄一个", "做一个".

Route to `direct_chat` only if all are true:

- no files or references;
- no session default Skill;
- message is short;
- no agent/work/file/skill keyword matched;
- no multi-line structured input;
- the request is obviously conversational, definitional, or a simple explanation.

Examples that should route `direct_chat`:

- "你好"
- "PPI 是什么？"
- "简单解释一下医保申诉是什么意思"
- "qwen3.6 是什么模型？"
- "把这句话翻译成英文：今天开会吗？" if no file generation is requested

Examples that should route `agent_run`:

- "帮我做一个医保申诉材料整理培训通知，并生成 HTML"
- "给我做关于某个领域的调研"
- "拆解一下这个任务，并逐步执行"
- "调用数管通知生成预览文件"
- "根据我上传的文件总结"
- "继续刚才的结果，导出成表格"

Important: false positives are acceptable. False negatives are not.

If the heuristic is unsure, route `agent_run`.

### 5.4 Wire Into Chat

File: `backend/app/api/v1/chat.py`

Current branch:

```python
if getattr(settings, "feature_default_agent_chat", False) is True:
    return StreamingResponse(_handle_default_agent_turn(...))
```

D3 branch:

```python
if getattr(settings, "feature_default_agent_chat", False) is True:
    default_agent_runtime_file_ids = list(upload_ids) + list(ref_ids)
    if getattr(settings, "feature_default_agent_preflight", False) is True:
        decision = decide_default_agent_route(
            user_message=req.content,
            runtime_file_ids=default_agent_runtime_file_ids,
            has_default_skill=bool(session.get("default_skill_id")),
        )
        logger.info(
            "default_agent_preflight session=%s route=%s reason=%s rule=%s",
            session_id,
            decision.route,
            decision.reason,
            decision.matched_rule,
        )
        if decision.route == "direct_chat":
            # fall through to ordinary Chat path below
            pass
        else:
            return StreamingResponse(_handle_default_agent_turn(...))
    else:
        return StreamingResponse(_handle_default_agent_turn(...))

# existing ordinary Chat path stays below
```

Implementation detail:

- Use a boolean like `route_to_default_agent = True`.
- Avoid duplicating the ordinary Chat path.
- Do not move pinned Skill branch.
- Do not refactor the entire `api_send_message(...)` generator in D3.

### 5.5 Observability

D3 should log the decision.

Do not add a new DB table or user-visible UI label.

Minimum log fields:

- `session_id`
- `route`
- `reason`
- `matched_rule`
- `has_files`
- `has_default_skill`
- message length

Why logs are enough:

- D3 is a pilot routing change.
- We need to debug misroutes.
- Persisted audit/replay is premature here.

### 5.6 Frontend Behavior

No frontend change should be required for D3.

Expected behavior:

- `direct_chat` route:
  - ordinary assistant message;
  - no Default Agent activity card;
  - no `default_agent` tool call;
  - no `general_runs` parent run.

- `agent_run` route:
  - same D2 AgentActivityCard behavior as today;
  - same task/skill/artifact progress behavior as today.

If a frontend tweak becomes necessary, keep it tiny and display-only. Do not redesign the Chat UI.

## 6. Tests

### 6.1 Unit Tests For Router Service

New file:

- `backend/tests/unit/test_default_agent_preflight_service.py`

Cases:

- simple greeting -> `direct_chat`
- simple definition -> `direct_chat`
- simple explanation -> `direct_chat`
- uploaded/reference file present -> `agent_run`
- session default Skill present -> `agent_run`
- generate file / download / export -> `agent_run`
- call Skill / ability -> `agent_run`
- planning / task / steps -> `agent_run`
- research / compare / audit -> `agent_run`
- multi-line prompt -> `agent_run`
- long prompt -> `agent_run`
- "继续刚才..." -> `agent_run`
- ambiguous operational request -> `agent_run`

Assertions should include `matched_rule`, not only `route`.

### 6.2 Chat Routing Tests

Update or add focused tests near existing chat tests:

- `backend/tests/unit/test_chat_reference_retrieval.py`
- or a new `backend/tests/unit/test_default_agent_chat_preflight.py`

Cases:

1. `FEATURE_DEFAULT_AGENT_CHAT=true`, `FEATURE_DEFAULT_AGENT_PREFLIGHT=false`
   - normal turn still calls `_handle_default_agent_turn(...)`.

2. both flags true, simple direct question
   - `_handle_default_agent_turn(...)` is not called;
   - stream falls through to ordinary Chat path.

3. both flags true, generate file request
   - `_handle_default_agent_turn(...)` is called.

4. both flags true, uploaded/reference file
   - `_handle_default_agent_turn(...)` is called.

5. both flags true, session with `default_skill_id`
   - `_handle_default_agent_turn(...)` is called.

6. pinned Skill session
   - pinned branch still wins before preflight;
   - `_handle_default_agent_turn(...)` is not called.

7. `FEATURE_DEFAULT_AGENT_CHAT=false`
   - preflight flag does nothing.

Mocking note:

- Use monkeypatch/mocks around `_handle_default_agent_turn(...)` and normal streaming pieces where existing tests already do.
- Do not start real sandbox in unit tests.

### 6.3 Regression Tests To Keep Running

Run at least:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_chat_reference_retrieval \
  backend.tests.unit.test_chat_skill_tool \
  backend.tests.unit.test_deep_agent_runtime \
  -v
```

Run frontend smoke tests that D2 touched:

```bash
cd frontend
npx tsx src/components/chat/agentActivity.test.ts
npx tsx src/components/skill-run/runExecutionTimeline.test.ts
npx tsx src/lib/run-progress.test.ts
```

`npx tsc --noEmit --pretty false` may still fail on the known existing `run-skill-artifacts.test.ts` `text` type issue. Treat that as unrelated unless D3 touches it.

## 7. Smoke Plan

Enable:

```bash
FEATURE_DEFAULT_AGENT_CHAT=true
FEATURE_DEFAULT_AGENT_PREFLIGHT=true
```

Use local stack only.

### Case 1: Simple Direct Answer

Prompt:

```text
PPI 是什么？用两句话解释。
```

Expected:

- no Default Agent activity card;
- no `default_agent` tool call in message data;
- no new `general_runs` Default Agent parent run for the session;
- latency clearly lower than prior sandbox-backed Default Agent trivial answer;
- answer quality still acceptable.

Note:

- This case proves the turn does not enter Default Agent runtime.
- It does not claim the ordinary Chat path is globally tool-disabled. The existing ordinary Chat path still has its own tools; this specific simple prompt should not trigger them.

### Case 2: Greeting

Prompt:

```text
你好
```

Expected:

- ordinary assistant answer;
- no Agent card;
- no sandbox/general_run.

### Case 3: Planning Request

Prompt:

```text
帮我把医保申诉材料整理培训这件事拆成任务并执行。
```

Expected:

- routes to Default Agent;
- AgentActivityCard appears;
- task tools are visible if model uses them;
- `general_runs.run_purpose='agent_chat'`.

### Case 4: Skill/Artifact Request

Prompt:

```text
请使用“数管通知”能力生成一份可下载的 HTML 预览文件。
```

Expected:

- routes to Default Agent;
- `list_skills` / `run_skill` behavior remains;
- child Skill run has `parent_run_id`;
- artifact actions still appear in Chat.

### Case 5: Attachment/Reference Request

Prompt with uploaded or referenced file:

```text
根据这个文件总结要点。
```

Expected:

- routes to Default Agent;
- no direct bypass.

### Case 6: Pinned Skill Session

Expected:

- pinned Skill branch still bypasses preflight;
- pinned behavior unchanged.

## 8. Acceptance Criteria

D3 is complete when all are true:

- `FEATURE_DEFAULT_AGENT_PREFLIGHT=false` preserves current Default Agent behavior.
- With preflight enabled, simple direct chat bypasses Default Agent.
- Bypassed turns do not create Default Agent `general_runs`.
- Bypassed turns are still ordinary Chat turns. D3 does not disable or redesign the ordinary Chat tool path; it only avoids the hidden Default Agent runtime for high-confidence simple prompts.
- Bypassed turns do not show AgentActivityCard.
- Non-trivial/uncertain turns still route to Default Agent.
- Pinned Skill branch is unchanged.
- Default Skill sessions are not bypassed.
- File/reference turns are not bypassed.
- Existing Default Agent task tools, Skill orchestration, artifact actions, stop/cancel, and D2 UI remain working.
- No medical/evidence/launch_contract/yibao/PPI/Chart-QC boundaries are changed.

## 9. Risks And Mitigations

### Risk: false direct bypass

If a request that should use Agent is routed to ordinary Chat, the user may get a shallow answer.

Mitigation:

- route direct only for high-confidence simple messages;
- keep keyword rules broad for Agent;
- route all uncertain cases to Agent;
- start behind `FEATURE_DEFAULT_AGENT_PREFLIGHT`.

### Risk: normal Chat path still calls tools

The ordinary Chat path still has its own tool behavior. A direct-routed message could theoretically trigger old chat tools.

Mitigation:

- direct route only for simple messages where tool calls are unlikely;
- smoke verifies no `general_runs` for representative simple prompts;
- do not promise "no tools ever" for arbitrary direct-routed prompts, only "no Default Agent runtime for high-confidence simple prompts".

### Risk: another routing layer becomes hard to reason about

Mitigation:

- keep service deterministic;
- log route decision and matched rule;
- no persisted route state in D3;
- no UI mode switch.

### Risk: route keywords become product policy

Mitigation:

- phrase rules as conservative implementation heuristics, not product taxonomy;
- keep categories internal;
- revise after pilot data.

## 10. What To Do After D3

After D3, do not immediately do lazy sandbox.

Recommended next order:

1. D3 pilot:
   - measure simple-answer latency;
   - inspect false direct bypass;
   - inspect false Agent routing that still feels too heavy.

2. D4 web_search/web_fetch:
   - if product goal is "free-form research agent", this adds real capability;
   - design SSRF/network isolation first;
   - expose only to Default Agent.

3. D5 lazy sandbox:
   - only if D3 leaves meaningful latency/cost pain;
   - requires separate design review because it touches runtime lifecycle, cancellation, file staging, artifact collection, and sandbox cleanup.

## 11. Suggested First Implementation Batch

One batch is acceptable:

1. Add `FEATURE_DEFAULT_AGENT_PREFLIGHT`.
2. Add `default_agent_preflight_service.py`.
3. Wire `api_send_message(...)` with no ordinary Chat path refactor.
4. Add router unit tests.
5. Add chat routing tests.
6. Run focused backend/frontend tests.
7. Run local smoke Case 1 and Case 4 at minimum.

If review finds no P0/P1, this D3 can be developed in one pass.
