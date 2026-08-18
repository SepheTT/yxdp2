# Pi Agent Runtime V1 Phase 4 — First fresh-context closure review

Review target: `ac7f95ff5fe12abecad654c2aed45c666f6a649d` against `a6dc0e119c2d3ed28dd7046d684aefb9ffe2cf69`.

Reviewer: fresh ephemeral Codex process with no conversation context, read-only sandbox, `gpt-5.6-sol`, `xhigh` reasoning.

## Findings

1. **P1 — An already-started Run had no production recovery owner after a Node crash.**
   `reconcile_once` selected only provisioning Runs or active Runs with `started_at IS NULL`; the crash fixture manually launched a recovery worker. The smallest correction was to extend the existing Python production reconciler with a bounded lease for started nonterminal Runs and route recovery by durable Grant state.

2. **P1 — Receipt-only recovery incorrectly depended on full model/effect readiness.**
   The Node receipt-only branch called `/ready`, which resolves the model route and checks unrelated authorization continuity. The smallest correction was a service-authenticated, PostgreSQL-only readiness path for existing Receipt/Completion reconciliation.

3. **P1 — Three frozen crash boundaries were not materially proven.**
   Position 7 observed the HTTP server sending a response, not the child parsing it before persistence. Position 10A observed `requestAbort()` after AbortSignal propagation. Position 12 cleared the token but used a future expiry. Positions 10A/10B also lacked a same-cancellation-point uninterrupted comparison. The smallest correction was deterministic child-side barriers, a genuinely expired Grant carrier plus production Grant-state test, and normalized uninterrupted cancellation oracles.

## Evidence limitations recorded by the reviewer

The review sandbox could not connect to local PostgreSQL and therefore did not count PostgreSQL-dependent tests as passed. The implementation environment subsequently reran those tests against the local PostgreSQL instance.

## Verdict

`CHANGES REQUIRED`
