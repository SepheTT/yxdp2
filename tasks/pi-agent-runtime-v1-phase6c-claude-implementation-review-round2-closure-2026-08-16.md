# Phase 6C closure-only review — Round 2

**Reviewer:** Claude Opus 5, xhigh, read-only static source/caller tracing
**Review session:** `2b8f2785-0958-48b8-9493-f9cc8224a6a9`

Claude had Read/Grep/Glob only and ran no tests, Git commands, database queries, or live validation. The reported `34/34` execution result was therefore not treated as Claude evidence; this verdict comes from current production code, callers, schema constraints, and test-source coverage.

## Finding 1 — CLOSED

Claude verified:

1. `create_lifecycle_operation` now selects only `provisioning|active` bindings for a normal new operation, so a successful reset cannot resurrect its revoked/deleted generation.
2. `_delete_runtime` uses the same live-state filter when deciding whether a runtime identity is unexpectedly missing; revoked historical bindings no longer trigger the fail-closed branch.
3. A retry from `lifecycle_failed` recovers the latest failed operation's frozen non-null runtime identity, preserving incomplete cleanup semantics.
4. Only a reachable HTTP 404 is treated as idempotent already-absent deletion. Transport failures, 5xx, 412, and unknown-effect paths retain their previous retry or fail-closed behavior.
5. Reset then delete, repeated reset, bulk delete, failed-operation retry, and a later new turn all have recoverable state transitions. A successful reset returns the Chat session to `open`; a later turn provisions a new generation.
6. `test_delete_after_successful_reset_does_not_reuse_revoked_runtime` and `test_retry_treats_reachable_node_404_as_already_absent` statically exercise the two original causal paths and assert the terminal database facts.

Non-blocking note: the new test injects 404 at the cursor probe rather than at `delete_session`, but both calls share the same `try/except`, so the production handling is statically equivalent.

## Finding 2 — CLOSED

Claude verified:

1. Same ID/same content returns the existing durable user row and naturally continues through the unchanged legacy document, document-set, pinned, or default stream routing.
2. `append_message` returns before INSERT/message-count increment, so replay does not duplicate the user row.
3. Same ID/different content is converted to explicit HTTP 409.
4. Every Pi ingress path returns or raises before the legacy branch, so Pi still cannot fall through to legacy.
5. The frontend retry reuses the last user message's ID and content.
6. The new unit test covers both same-content replay and different-content conflict.

## Non-blocking observations

- The Node client normalizes any HTTP 404 to one error code without parsing the body; generation IDs are not reused and grants are already revoked, so this does not create an effect leak.
- An older edge in which a runtime turn outlives a non-live binding can still fail closed with `agent_lifecycle_runtime_identity_missing`; it is not introduced by this fix.
- The legacy replay test mocks `append_message`; the no-duplicate invariant is statically owned by the unchanged service implementation.
- Node's `already_absent` response field is currently not informative.

## Verdict

Both named findings are closed and the fixes introduce no new P0/P1.

`VERDICT: APPROVE`
