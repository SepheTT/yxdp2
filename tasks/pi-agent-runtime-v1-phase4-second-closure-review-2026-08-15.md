# Pi Agent Runtime V1 Phase 4 — Second fresh-context closure review

Review target: `06f25c696630dc69c3fad24d7a52bbb5c6984164` against
`ac7f95ff5fe12abecad654c2aed45c666f6a649d` and the Phase 4 base
`a6dc0e119c2d3ed28dd7046d684aefb9ffe2cf69`.

Reviewer: fresh ephemeral Codex process with no conversation context, read-only
sandbox, `gpt-5.6-sol`, `xhigh` reasoning.

## Finding

1. **P1 — Receipt-only recovery still depended on model-route readiness during
   Node startup.** `AgentRuntimeService.initialize()` called
   `/recovery-ready` before the restarted Node could serve `/resume`, while the
   Python implementation of that endpoint still resolved the authoring model
   route. A model-route outage could therefore prevent reconciliation of an
   already committed eligible ToolReceipt. The smallest correction is to make
   startup/recovery readiness PostgreSQL-only while retaining full model-route
   and authorization checks on every effect-producing path.

## Confirmed closures

The reviewer found no remaining defect in the production recovery owner and
lease, Grant-state routing, child-side crash boundaries for positions 7 and
10A, normalized 10A/10B cancellation oracles, genuinely expired position-12
carrier, or real `SIGKILL` use.

## Evidence limitations recorded by the reviewer

The read-only review ran exact Node 22.19.0/npm 10.9.3 TypeScript compilation
and 10 Python readiness/API unit tests. It did not run PostgreSQL-mutating
integration or crash suites; those remain implementation-environment evidence.

## Verdict

`CHANGES REQUIRED`
