# Pi Agent Runtime V1 Phase 4 — Fresh-context closure-only review

You are a fresh-context, read-only closure reviewer. Work independently from repository evidence. Do not accept the development plan, validation documents, prior commits, test names, or this prompt as proof of behavior.

Repository: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase4`

Review target: current `HEAD` versus parent `a6dc0e119c2d3ed28dd7046d684aefb9ffe2cf69`. The implementation commit is expected to be `ac7f95ff`, but verify Git state yourself.

Rules:

1. Make no file, Git, database-schema, or persistent runtime changes. Read-only inspection and tests that use isolated temporary schemas are allowed.
2. Read `AGENTS.md`, `00_READ_FIRST_FOR_CODER_CLAUDE.md`, `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`, and the Phase 4/§11.2 portions of `tasks/pi-agent-runtime-v1-development-plan-2026-08-14.md` before judging.
3. Inspect the actual production callers, Node/Python state transitions, PostgreSQL constraints and transaction boundaries, not merely tests or docs.
4. Review only Phase 4 closure. Do not reopen Phase 0-3 architecture unless the Phase 4 diff regresses it. Do not request Phase 5, a public product adapter, frontend work, legacy deletion, push/PR/release/deploy, generic tool infrastructure, or optional hardening.
5. Reserve findings for P0/P1 defects that block the frozen Phase 4 goal, safety, durable data consistency, crash recovery, or release-readiness of this phase. Non-blocking observations must be clearly marked Later and cannot change the verdict.
6. Re-run proportionate evidence yourself where possible. Frozen Node evidence must use Node 22.19.0/npm 10.9.3 via the repository's offline npx cache. Python may use `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python` with `PYTHONPATH=backend`. Do not use network access.
7. The repository permanently bans MiniMax-M2.7 and MiniMax endpoints. Raw Grant tokens must not be durable.

Independently determine whether the diff closes these Phase 4 responsibilities:

- Python-owned exact `effect_probe.increment` Tool Gateway, test-only gate before business writes, grant/scope/owner/deadline validation, and one atomic PostgreSQL transaction for the probe fact, immutable ToolReceipt, and outbox.
- Invocation idempotency/conflict behavior and service-authenticated receipt lookup without fabricating unknown receipts.
- Generic CompletionReceipt infrastructure with the Phase 4-only `effect_probe_v1` verifier; no product success without an eligible committed ToolReceipt and qualified CompletionReceipt.
- Node Pi Harness integration: exact tool schema, stable invocation/result identity, no provider secret or Grant token persistence, durable safe receipt references, cancellation with committed-effect disclosure, restricted expired-Grant receipt-only reconciliation, and stable `waiting_authorization` / `suspended_manual` behavior.
- Product projections and terminal events do not publish false success and retain cancellation receipt/business refs.
- PostgreSQL declarations, constraints, foreign keys, UUID identity types, idempotent initialization, concurrency, and rollback semantics match the production services.
- The 17 frozen crash prefixes are materially automated: Phase 3 positions 1A-1D are reused, and Phase 4 positions 2-12 include real child-process `SIGKILL`; position 11 includes lease takeover/stale owner; 10A/10B and 12 prove their special oracles. Judge the recorded position 3 implementation erratum from first principles against Pi R3 and `retry.enabled=false`; do not assume either the old or revised oracle is correct.
- The Phase 4 implementation does not silently start Phase 5 or alter the Pi fork.

For every actionable finding, provide severity, exact `file:line`, trigger, causal chain, and the smallest in-scope correction. Distinguish static inference from tests you actually ran. End with exactly one explicit verdict line:

`APPROVE`

or

`CHANGES REQUIRED`
