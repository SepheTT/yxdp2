# Claude Phase 6B Review Round 2B — Async Tool Boundary

## Findings

### P1-1 Cancel may falsify a running effect

`backend/app/services/agent_default_tool_executor_service.py:124-137` handles cancel before the running/lease guard. A second claim can mark a running job `cancelled` with `effect_committed=false`; the original worker can still complete the real side effect and then return the already-written cancellation receipt.

### P1-2 Lease is shorter than valid tool deadlines and has no renewal

`agent_default_tool_executor_service.py:70,145,294-317` fixes the lease at 60 seconds while ToolSpecs allow up to 30 minutes. Reconciliation can suspend a healthy never-replay tool or concurrently rerun a safe tool.

The reviewed run_skill child-without-receipt path does fail closed rather than fabricate success, but its guard should depend on durable `started_at`, not only transient state.

### P1-3 Enabled ToolSpecs are not frozen per run

`agent_runtime_async_tool_service.py:25-30,77-90` reads current settings at acceptance; executor network behavior also reads current settings. The Host frozen ToolSpec snapshot is not enforced, so toggling runtime settings changes an in-flight run's tool surface.

### P2 observations

- Status/cancel endpoints appear to rely only on invocation id; caller scoping must be verified at the router boundary.
- An old-attempt invocation can be dispatched after attempt rotation if the claim path does not compare attempts.
- Generic success inference should treat failure `status` values as failure, not only `ok/error` fields.

**Verdict: CHANGES REQUIRED**
