# Phase 6C closure-only review — Round 2

Perform a fresh, read-only closure review in:
`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan`

Read `AGENTS.md` first. Do not modify files, run mutating commands, change any database/runtime, commit, push, or deploy.

This review is strictly limited to the two P1 findings from:
`tasks/pi-agent-runtime-v1-phase6c-claude-implementation-review-round1-2026-08-16.md`

Do not reopen the Phase 6 architecture or promote prior P2 observations unless the current fix directly creates a new P0/P1. Inspect current production code, callers, persistence semantics, and the new tests yourself; do not accept the implementer's claims as proof.

## Finding 1 closure: reset then reset/delete must remain recoverable

Verify all of these:

1. A new lifecycle operation on an open Pi Chat session does not bind a revoked/deleted runtime generation left by a successful reset.
2. The no-runtime path does not mistake a revoked historical binding for an active missing identity.
3. A retry from `lifecycle_failed` still retains the prior operation's frozen runtime identity when cleanup may be incomplete.
4. A reachable Node 404 for that exact frozen generation is treated as idempotent already-absent deletion and proceeds to projection cleanup, while unreachable/5xx/412/unknown-effect conditions keep their existing retry/fail-closed semantics.
5. `reset -> delete`, repeated reset, failed-operation retry, bulk delete, and subsequent turn gates cannot leave an unrecoverable `lifecycle_failed` Chat session.
6. The regression tests actually exercise the successful-reset-then-delete and retry-with-404 paths.

Primary files:

- `backend/app/services/agent_session_lifecycle_service.py`
- `backend/tests/integration/test_agent_runtime_phase6_pg.py`

## Finding 2 closure: legacy retry must preserve default behavior

Verify all of these:

1. Same `client_message_id` + same role/content reuses the durable user message and continues through the existing legacy/document/pinned/default-agent stream routing rather than returning 409.
2. It does not append a duplicate user row.
3. Same ID + different content returns an explicit 409 instead of 500.
4. Pi ingress/idempotency remains unchanged and never falls through to legacy.
5. The regression test exercises same-content replay and different-content conflict.

Primary files:

- `backend/app/api/v1/chat.py`
- `backend/app/services/chat_service.py`
- `backend/tests/unit/test_agent_runtime_phase6_chat_adapter.py`

The implementer reports that the five-module fixed backend Gate now ran 34 tests successfully, including the new PostgreSQL lifecycle and legacy replay tests. You cannot treat that statement as proof unless you can run the tests; evaluate whether the test code covers the causal paths and clearly separate static evidence from execution evidence.

For any remaining blocking finding, give severity, exact `file:line`, trigger, causal chain, violated frozen clause, and smallest root fix. If both named findings are closed with no new P0/P1 caused by the fixes, say so explicitly.

End with exactly one verdict:

`VERDICT: APPROVE`

or

`VERDICT: CHANGES REQUIRED`
