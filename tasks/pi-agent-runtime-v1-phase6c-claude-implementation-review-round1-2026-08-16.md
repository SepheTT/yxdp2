# Phase 6C implementation closure review — Round 1

**Reviewer:** Claude Opus 5, xhigh, read-only static source/caller tracing
**Worktree:** `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan`
**Branch / baseline:** `codex/pi-agent-runtime-v1-phase6-plan` / `a964c182`
**Review session:** `cdf479d6-57f5-4e13-a61e-fd3042b0fb93`

Claude had Read/Grep/Glob only. Bash and the attempted read-only Codex CLI call were unavailable in plan mode, so Claude ran no tests, Git commands, live checks, or database queries. The verdict below is based on current working-tree source and caller tracing, not the implementer's test report.

## P1-1 — Lifecycle operation reuses an already-deleted Pi runtime generation

**Locations:**

- `backend/app/services/agent_session_lifecycle_service.py:68-76`
- `backend/app/services/agent_session_lifecycle_service.py:402-421`
- `backend/app/services/agent_session_lifecycle_service.py:482-490`
- `backend/app/services/agent_session_lifecycle_service.py:229-246`
- `backend/app/services/agent_runtime_chat_adapter.py:262-263`

**Trigger:** reset succeeds, then the user resets again or deletes/bulk-deletes before another turn provisions a new runtime generation.

**Causal chain:** lifecycle creation selected the newest binding without a state filter. A successful reset had already revoked and deleted that runtime generation, but the next operation selected it again. The Node cursor probe returned 404, the reconciler retried until exhaustion, set the Chat session to `lifecycle_failed`, and `accept_turn` then permanently rejected new turns. Existing tests always returned a cursor epoch and did not cover an absent Node session.

**Required root fix:** do not select revoked bindings for a new open-session operation; retain a failed operation's frozen identity only for explicit recovery, and treat a reachable 404 for that exact frozen generation as an idempotent already-absent delete.

## P1-2 — Legacy stream retry is rejected with 409

**Locations:**

- `backend/app/api/v1/chat.py:4810-4820`
- `backend/app/services/chat_service.py:431-443`
- `frontend/src/components/chat/ChatView.tsx:445-479,1126-1142`

**Trigger:** a legacy or pinned-skill stream fails after its user message is accepted, then the user clicks Retry.

**Causal chain:** the frontend correctly reuses the stable client message ID. `append_message` correctly identifies the same message as an idempotent replay, but the API unconditionally converted `_deduplicated=True` into `client_message_already_accepted_refresh_required` 409. No frontend handler recovered from that code, so the default legacy path could not retry. A different-content conflict also escaped as a 500.

**Required root fix:** replay the legacy loop using the already-persisted same-content user message; return 409 only for a same-ID/different-content conflict.

## Non-blocking follow-up observations

1. Turn dispatch/projection is request/reopen driven rather than owned by the background reconciler, which delays recovery but does not duplicate effects because identities and provisioning are deterministic/idempotent.
2. Several frozen progress-map event names are not emitted by Node; terminal card state and durable parent result still resolve.
3. Node may mark committed non-terminal assistant preamble text `final: true`; durable Chat truth and completion still use only the Python finalization receipt, and the plan permits non-final live assistant text.
4. A model-catalog fetch failure is normalized by the frontend to an empty legacy-shaped catalog; it does not switch runtime execution.
5. A Pi provisioning failure during session creation can leave a visible `lifecycle_failed` row.
6. Public API helpers create a new idempotency key per new user action; callers must reuse the same key for a network retry.

## Traced as clean

- Selector/config/deployment defaults remain `legacy`; concrete allowlist is required and `*` is rejected in 6C.
- Pi request paths return or raise before the legacy loop; cancel also routes by immutable runtime dispatch.
- The Python finalizer replaces candidate text before Pi commits an assistant entry; hook failure propagates and blocks commit.
- Finalizer and completion re-derive authoritative receipt/evidence/artifact facts from durable Python rows.
- Node waits for durable event chains during event reads and close.
- Compose keeps Node private, non-root, read-only, exact-env and loopback-only; worker services disable product adapter activation.
- No MiniMax reference exists in `agent-runtime/src`.

## Verdict

`VERDICT: CHANGES REQUIRED`
