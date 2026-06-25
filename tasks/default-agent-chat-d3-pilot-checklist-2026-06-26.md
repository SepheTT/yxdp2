# Default Agent D3 Preflight Pilot Checklist

Date: 2026-06-26
Branch: `codex/skill-studio-home-ia-simplify`
Commit under pilot: `4591d4dc feat: add default agent preflight routing`

## Purpose

Verify whether D3 conservative preflight routing is safe and useful enough for a small pilot.

D3 does not add new Agent abilities. It only decides whether an ordinary Chat turn should:

- bypass the hidden Default Agent and use the existing ordinary Chat path; or
- enter the hidden Default Agent runtime.

Important: `direct_chat` only means "do not start the hidden Default Agent runtime". It does not mean ordinary Chat is forbidden from using its existing tools. If ordinary Chat later calls `search_knowledge_base` or `run_skill`, that is existing behavior, not a D3 failure.

## Scope

In scope:

- `FEATURE_DEFAULT_AGENT_CHAT=true`
- `FEATURE_DEFAULT_AGENT_PREFLIGHT=true`
- Chat route selection
- Simple-question latency and Default Agent avoidance
- Complex task routing into Default Agent
- Pinned skill priority
- Existing permission and gate boundaries staying intact

Out of scope:

- Lazy sandbox lifecycle refactor
- `web_search` / `web_fetch`
- Browser automation
- Team Agent
- Long-term memory
- Cross-run task system
- New registry realms or new tool authorities
- Changing medical/evidence/yibao/PPI/Chart-QC behavior

## Preconditions

1. Local stack is healthy:

```bash
scripts/dev/status-local-stack.sh
```

2. Backend process is running with:

```env
FEATURE_DEFAULT_AGENT_CHAT=true
FEATURE_DEFAULT_AGENT_PREFLIGHT=true
```

3. After any local `.env` edit, restart app processes through the repo-native script:

```bash
scripts/dev/stop-local-stack.sh
scripts/dev/start-local-stack.sh
scripts/dev/status-local-stack.sh
```

4. Do not commit local `.env` edits. Restore temporary flag edits after the pilot unless the user explicitly asks to keep them.

## Evidence To Collect

For each case, record:

- session id
- user message
- expected route: `direct_chat` or `agent_run`
- actual user-visible result
- whether a `default_agent` tool call appeared in the stream
- whether `run_progress` appeared for `default_agent`
- whether a Default Agent `general_runs` row exists
- relevant backend log line containing `default_agent_preflight`
- elapsed time to first visible response when practical

Useful log search:

```bash
rg -n "default_agent_preflight" storage/dev-processes/backend.log
```

Useful DB query, replacing `<session_id>`:

```sql
SELECT run_id, status, run_purpose, options_json
FROM general_runs
WHERE options_json::jsonb->>'chat_session_id' = '<session_id>'
ORDER BY created_at DESC
LIMIT 10;
```

Useful hidden Default Agent query:

```sql
SELECT run_id, status, run_purpose, skill_id, options_json
FROM general_runs
WHERE options_json::jsonb->>'chat_session_id' = '<session_id>'
  AND run_purpose = 'agent_chat'
ORDER BY created_at DESC
LIMIT 10;
```

Interpretation:

- For `direct_chat` cases, there should be no hidden Default Agent run for that session, meaning no run with `run_purpose='agent_chat'`.
- For `agent_run` cases, there should be a hidden Default Agent run with `run_purpose='agent_chat'`.
- A normal Chat tool call outside the hidden Default Agent path is not automatically a failure.

## Pilot Cases

### Case 0: Flag-Off Control

Configuration:

```env
FEATURE_DEFAULT_AGENT_CHAT=true
FEATURE_DEFAULT_AGENT_PREFLIGHT=false
```

Message:

```text
PPI 是什么？
```

Expected:

- Route: `agent_run`
- Behavior matches pre-D3 Default Agent behavior.
- This proves D3 is gated by `FEATURE_DEFAULT_AGENT_PREFLIGHT`.

Pass condition:

- Default Agent tool call appears.
- Default Agent run exists.

### Case 1: Simple Greeting

Configuration:

```env
FEATURE_DEFAULT_AGENT_CHAT=true
FEATURE_DEFAULT_AGENT_PREFLIGHT=true
```

Message:

```text
你好
```

Expected:

- Route: `direct_chat`
- No hidden Default Agent tool card.
- No Default Agent `general_runs` row.
- The answer appears through ordinary Chat.

Pass condition:

- No `default_agent` tool call.
- No hidden Default Agent run for the session.

### Case 2: Simple Definition

Message:

```text
PPI 是什么？
```

Expected:

- Route: `direct_chat`
- No hidden Default Agent runtime.
- Ordinary Chat may answer directly or use existing ordinary Chat tools if the model chooses.

Pass condition:

- No `default_agent` tool call.
- No hidden Default Agent run for the session.
- User receives a sensible answer.

### Case 3: Multi-Step Planning

Message:

```text
帮我拆解一下：我要做一个关于 PPI 用药注意事项的调研，并输出执行步骤。
```

Expected:

- Route: `agent_run`
- Default Agent appears.
- Task planning events may appear.

Pass condition:

- Default Agent run exists.
- Progress card is readable for a normal user.
- Final answer is not only a generic direct answer.

### Case 4: Operational Request

Message:

```text
帮我弄一个 PPI 注意事项的东西。
```

Expected:

- Route: `agent_run`
- This covers the `operational_request` keyword group that was identified as a P2 coverage gap in review. Avoid adding words such as "报告", "生成", "文件", "计划", "任务", "调用", "执行", or "运行" to this case, because those earlier keyword groups would match first.

Pass condition:

- Default Agent run exists.
- Backend log `matched_rule` should be `operational_request`.

### Case 5: File Generation

Message:

```text
请生成一份 HTML 预览文件，说明 PPI 的用药注意事项。
```

Expected:

- Route: `agent_run`
- Default Agent appears.
- Artifact/result actions should remain usable if a file is produced.

Pass condition:

- Default Agent run exists.
- `run_progress` appears.
- If an artifact is produced, preview/download/save/open actions still work.

### Case 6: Uploaded Or Referenced File

Message with an uploaded or referenced file:

```text
总结这个文件，并列出下一步处理建议。
```

Expected:

- Route: `agent_run`
- `runtime_file_ids` should route the turn into Default Agent.

Pass condition:

- Default Agent run exists.
- The run can see the intended file context.
- No host-path leakage appears in user-facing UI.

### Case 7: Pinned Skill Session

Use an existing pinned skill chat session.

Message:

```text
你好
```

Expected:

- Route: pinned skill path.
- Preflight must not run before pinned handling.
- Default Agent must not take over the turn.

Pass condition:

- Pinned skill executor is used.
- No hidden Default Agent run for this turn.

### Case 8: Default Skill Session

Use an ordinary Chat session with `default_skill_id` set.

Message:

```text
你好
```

Expected:

- Route: `agent_run`
- This preserves the current behavior when `FEATURE_DEFAULT_AGENT_CHAT=true`: such turns already enter the hidden Default Agent branch before ordinary Chat's default-skill hint can apply.

Pass condition:

- Default Agent run exists.
- No regression in the default skill session UI.

### Case 9: Continuation Or Context Reference

Message:

```text
继续上面的结果，整理成下一步计划。
```

Expected:

- Route: `agent_run`
- Continuation/context-reference requests should not be treated as simple direct chat.

Pass condition:

- Default Agent run exists.
- The answer references the previous context when available.

### Case 10: Stop / Cancel

Use a running `agent_run` case, preferably Case 5 if it is still executing.

Action:

```text
Click Stop while the Default Agent run is still in progress.
```

Expected:

- The run stops cleanly.
- The UI shows a stopped/cancelled state in ordinary user language.
- The run does not remain stuck in `running`.

Pass condition:

- `general_runs.status='cancelled'` for the hidden Default Agent run.
- No contradictory terminal state appears, such as cancelled plus completed.
- No additional tool work starts after cancellation is observed.

Useful query, replacing `<run_id>`:

```sql
SELECT run_id, status, cancel_requested_at IS NOT NULL AS cancel_requested
FROM general_runs
WHERE run_id = '<run_id>';
```

## Pass / Fail Criteria

Pass pilot if all are true:

- Case 1 and Case 2 bypass hidden Default Agent.
- Case 3 through Case 6 enter hidden Default Agent.
- Case 7 stays on pinned skill path.
- Case 8 preserves current default-skill-session behavior.
- Case 10 cancels cleanly without stuck running or contradictory terminal state.
- No permission/tool authority/registry boundary changes are observed.
- No medical strict/evidence/launch_contract/yibao/PPI/Chart-QC boundary is bypassed.
- No stuck running Default Agent runs after Stop/cancel.
- The ordinary user-facing UI remains understandable.

Stop and fix before wider rollout if any are true:

- A clear multi-step/file/artifact request routes to `direct_chat`.
- A pinned skill session is captured by Default Agent.
- A simple greeting/definition still starts hidden Default Agent despite preflight being enabled.
- Hidden Default Agent substrate appears in visible skill lists or auto-match surfaces.
- Any run ends in contradictory terminal state, such as cancelled plus completed.
- Any user-visible UI leaks `default_agent`, `tool_runtime_v1`, raw `run_id`, sandbox path, or host path.

Allowed P2 notes:

- Some simple messages may still route to Agent because the heuristic is conservative.
- Some ordinary Chat direct turns may still use ordinary Chat tools.
- Keyword tuning should be based on pilot logs, not guesses.

## Rollback

Immediate rollback is configuration-only:

```env
FEATURE_DEFAULT_AGENT_PREFLIGHT=false
```

If the whole Default Agent pilot must be disabled:

```env
FEATURE_DEFAULT_AGENT_CHAT=false
```

Restart app processes after changing flags:

```bash
scripts/dev/stop-local-stack.sh
scripts/dev/start-local-stack.sh
```

## Pilot Result Template

```markdown
# Default Agent D3 Pilot Results

Date:
Branch:
Commit:
Flags:

| Case | Session | Expected | Actual | Evidence | Result |
| --- | --- | --- | --- | --- | --- |
| 0 flag-off control |  | agent_run |  |  |  |
| 1 simple greeting |  | direct_chat |  |  |  |
| 2 simple definition |  | direct_chat |  |  |  |
| 3 multi-step planning |  | agent_run |  |  |  |
| 4 operational request |  | agent_run |  |  |  |
| 5 file generation |  | agent_run |  |  |  |
| 6 uploaded/ref file |  | agent_run |  |  |  |
| 7 pinned skill |  | pinned |  |  |  |
| 8 default skill session |  | agent_run |  |  |  |
| 9 continuation |  | agent_run |  |  |  |
| 10 stop/cancel |  | cancelled |  |  |  |

## Notes

- False positives:
- False negatives:
- Latency observations:
- UI issues:
- Boundary issues:

## Decision

- Continue pilot:
- Tune rules first:
- Roll back:
```
