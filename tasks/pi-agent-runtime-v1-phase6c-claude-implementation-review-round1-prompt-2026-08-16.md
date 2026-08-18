# Phase 6C implementation closure review — Round 1

You are performing a fresh, read-only, adversarial implementation review of the current worktree.

Repository/worktree:
`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan`

## Scope and authority

- Read `AGENTS.md`, `00_READ_FIRST_FOR_CODER_CLAUDE.md`, and the current Git state first.
- Review the current uncommitted implementation, not summaries or earlier review verdicts.
- Use `git diff`, production callers, schemas, persistence paths, Node runtime, frontend state consumers, and tests as evidence.
- Do not edit files, run mutating commands, change the database, start/stop services, commit, push, or deploy.
- This is closure-only for the authorized Phase 6A-6C implementation. Do not reopen already-approved architecture unless current code directly violates the frozen contract or creates a P0/P1 release blocker.
- The product selector must remain default `legacy`. Canary activation, `*` allowlist, Phase 6D, legacy retirement, product commit/push/deploy are not authorized.
- MiniMax-M2.7 and MiniMax provider endpoints are permanently banned.

Canonical implementation plan:
`tasks/pi-agent-runtime-v1-phase6-wiring-plan-2026-08-15.md`

The plan is an acceptance contract, not proof. Verify the implementation independently.

## Review objective

Determine whether Phase 6C is safe and complete enough to close development while remaining dark by default. In particular, trace these end-to-end paths:

1. **Immutable runtime assignment and no fallback**
   - New-session selection is `legacy` by default.
   - `pi_v1` requires the explicit selector plus a non-empty concrete user allowlist; `*` is rejected in 6C.
   - Existing sessions retain their runtime assignment.
   - A Pi failure never silently creates/resumes/runs a legacy turn.

2. **Stable turn ingress and durable projection**
   - `client_message_id` is stable from UI through API and uniquely/idempotently accepts one turn.
   - Same key/same payload replays the same accepted turn; conflicts fail closed.
   - User message, synthetic progress parent, run/turn identities, dispatch context, and runtime binding are durable and transactionally coherent.
   - Retry, refresh, reconnect, backend restart, and Node restart cannot duplicate a model/tool effect.

3. **Medical/evidence truth remains Python-owned**
   - Node/Pi may drive the model loop but cannot manufacture ToolReceipt, CompletionReceipt, evidence projection, Artifact projection, skill grounded facts, or assistant finalization truth.
   - Only the Python pre-commit finalizer output can become a committed assistant message and product-visible final text.
   - Raw model candidate text or transient Node deltas cannot leak into durable Chat truth, reload truth, or completion.
   - KB-v2, generic citation audit, Artifact metadata, knowledge grounding, and document-grounded answer preserve their frozen validators and failure semantics.

4. **Live events and recovery**
   - Transient raw candidate deltas stay internal; the public Chat stream only projects host-finalized text after durable commit.
   - Durable events are ordered and flushed before a run is exposed as terminal or the service closes.
   - Disconnect is observation-only. Cancel is explicit and durable. Reconciliation resumes or fails closed without Pi-to-legacy fallback.

5. **Session lifecycle**
   - Pi reset/delete/bulk-delete require reusable valid `Idempotency-Key`, return durable 202 operations, and have crash-safe reconciliation.
   - Legacy response/status behavior is preserved.
   - Bulk visibility/filter semantics match the existing product contract; replay returns the same canonical result and filter conflicts return 409.
   - Terminal bulk/lifecycle tombstones transition correctly; failed delete/reset becomes visible/recoverable rather than disappearing silently.

6. **Model governance**
   - Pi exposes and binds only models qualified for `default_agent_turn_v1`; no raw candidate, global Chat default, authoring model, MiniMax model, or arbitrary model ID can bypass qualification.
   - Model selection locks at first accepted Pi turn and is stable across restart/retry.
   - Qualification writes only with explicit recording and does not silently mutate task routes.

7. **Frontend/API compatibility and behavior**
   - Models API shape is handled consistently for legacy and Pi callers.
   - First and subsequent turns use stable client IDs.
   - Progress/Stop, model lock, reset/delete/bulk pending and failure recovery, artifact/grounding projections, and reload behavior are coherent.
   - Existing non-allowlisted and historical legacy sessions remain unchanged.

8. **Operational boundary**
   - Compose/build/deploy/backup/restore/readiness changes keep Node non-root, exact-env, private-loopback, database-role, and offline-delivery constraints.
   - No configuration or script accidentally activates Pi or couples backend replacement to an unsafe runtime state.

## Evidence already available, but not authoritative

The implementer reports green focused Phase 6 tests, Node checks, Python contracts, frontend unit/DOM tests, production build, mocked Playwright path, Compose validation, and offline-delivery validation. Independently inspect whether those tests actually prove the production callers and frozen failure semantics.

A low-noise full backend suite is being rerun. An earlier verbose run showed failures in unrelated areas such as alert rollback, an existing chat test import, ECL quote validation, asset golden/mode/republish, and platform skill readiness. Do not treat that report as proof of baseline or as a Phase 6 regression; only classify a failure when current source/diff/callers establish causality.

## Finding rules

- Report only actionable findings caused by or exposed as blocking the authorized Phase 6A-6C implementation.
- P0/P1 require an exact causal chain to safety, durability, data consistency, capability parity, or release readiness.
- P2 may be listed as non-blocking follow-up only; it must not prevent approval unless you prove why it blocks the frozen completion condition.
- For every finding provide: severity, exact `file:line`, trigger, causal chain, violated acceptance clause, and smallest root-cause fix.
- Separate static inference from tests and live/runtime evidence. Do not say a test passed unless you ran it in this review.
- If no blocking findings remain, say so explicitly.

End with exactly one implementation verdict:

`VERDICT: APPROVE`

or

`VERDICT: CHANGES REQUIRED`
