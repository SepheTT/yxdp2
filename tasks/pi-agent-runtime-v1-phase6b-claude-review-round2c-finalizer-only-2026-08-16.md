# Claude Phase 6B Review Round 2C — Finalizer and Completion Boundary

## Findings

### P1-1 Finalization uniqueness is keyed only by request id

`backend/app/services/agent_default_finalizer_service.py:289-315` can insert a second receipt for the same run/attempt when a retry uses a new request id. Completion then rejects the now-ambiguous receipt set and blocks the Host.

### P1-2 KB-v2 permits an empty durable EvidenceToken set

`agent_default_finalizer_service.py:364-376` allows `set() == set()` and empty-subset checks to pass, then commits projected output without the generic citation audit.

### P1-3 run_skill contract failures can roll back the Host block

`agent_default_finalizer_service.py:240,334-339` does not convert `AgentRuntimeContractError` into the finalizer's fatal error type. The API commit path handles only `AgentAssistantFinalizationError`, so malformed grounded facts can roll back the intended blocked state.

### P2 observations

- Default completion lacks the qualified-receipt retry fallback used by the older path.
- Completion should prove that no invocation outside the finalizer's authoritative set was accepted before commit, unless Host state already prevents it.
- The finalization hash domain should include or otherwise bind the path run id.

**Verdict: CHANGES REQUIRED**
