# Phase 0A Claude Closure-Only Review

Date: 2026-08-14

Reviewer: fresh Claude Code process, no resumed session

Scope: Phase 0A named feasibility gates only. Read-only review of both the yxdp2 integration worktree and Pi fork worktree.

## Verdict

APPROVE

Blocking findings: None.

## Independently executed evidence

| Check | Evidence type | Result |
|---|---|---|
| agent-runtime TypeScript strict compilation | compile | exit 0 |
| agent-runtime Node tests | unit | 15/15 passed |
| public Pi provider probe with the pinned pi-ai tarball and real Python subprocess | public API runtime probe | 1/1 passed |
| PostgreSQL atomicity/fencing proof against PostgreSQL 16.14 | database fault proof | passed; temporary schema absent before and after |
| consumer-map regeneration and byte comparison | reproducibility | zero diff |
| independent symbol-resolution cross-check without the generator module-name filter | inventory completeness | 46 hits; zero missing and zero stale registrations |
| Pi root type check and read-only Biome check | repository-wide static checks | passed; 1066 files checked |
| Pi pinned-deps, TypeScript imports, shrinkwrap, install-lock, and browser smoke checks | repository-wide gates | all passed |
| Pi agent package tests | package regression | 417 passed, 1 pre-existing skip |

The reviewer could not rerun the pre-existing Phase 0 Python contract verifier because the current Python environment did not contain pinned dependency rfc8785 and the review prohibited dependency installation. It correctly excluded that check from Phase 0A closure evidence because it is a Phase 0 artifact, not a Phase 0A deliverable.

## Named gate conclusions

1. Storage transaction publication, shared immutable identity, monotonic sequence numbers, stale-fence rejection, and bounded five-register restore plus hydration were confirmed in code and tests.
2. The PostgreSQL proof showed zero externally visible rows after injected failure and connection loss, atomic success publication, and rejection of a stale writer after a fence advance.
3. The operation state register is the only program counter; terminal cleanup removes operation metadata/state/fact registers while write-once custom entries remain durable.
4. A parked manual before_run operation performs zero storage writes, and one executeAction call releases one step and commits its state atomically.
5. The custom public Pi model/provider path works without changes under packages/ai, including generation, deferred suspend/fetch, one-time redemption, and cancellation. The required fields are present in Pi's public typed API.
6. audit_call_id maps to public responseId and the settled response entry in one durable identity chain. Usage persistence contains no provider detail payload.
7. The Pi R4 diff remains limited to the phase seam and focused tests. The agent package regression suite passed and later R4 behavior was not prematurely implemented.

## Scope conclusion

The yxdp2 changes are disposable Phase 0A spike code plus a test-script entry. Production server/config/contracts do not reference the spike. The Pi changes are limited to one agent-loop source file and one new test file, with no packages/ai change and no product wiring.

The consumer inventory is mechanically reproducible. It separates 46 symbol-resolved direct consumers from the broader 92-file, 20,025-line old-path impact. All 46 records include phase, replacement test, estimate, and behavior constraint. An independent scan with the generator's module-name filter removed produced the same 46 consumers and no missing dynamic harness imports.

## Non-blocking observations

1. The spike helper named assertNoSecondProgramCounter is not an independent guard because the prototype never writes a matching namespace. Gate 3 is established by the exercised restore path and terminal cleanup, not by that helper alone.
2. Deleting the disposable spike later also requires reverting the spike test-script entry; otherwise npm test would refer to a removed file.
3. The Phase 0 Python contract verifier was not rerun for the reason stated above and was not counted as Phase 0A proof.

## Phase-boundary conclusion

The existing coding-agent server imports AgentHarness as a runtime value and calls AgentHarness.create. The frozen Phase 1 Slice 1 and Slice 2 outputs alone do not provide that runtime value, while the same Phase 1 gate requires deletion of the old harness, unchanged CLI/server behavior, a clean root check, and forbids placeholders or quarantined tests.

Therefore an executable clean-path Phase 1 must include the real first segment of upstream R1: the minimal AgentHarness shell covering lane/settings mutation, total-state validation, the manual scheduler/gate, five-register restore plus bounded hydration, and fault/close plumbing. Public operations may remain explicitly not implemented at this phase. Phase 2 consequently starts at R2.

The plan must also replace the obsolete approximately 86-consumer text-scan count with the independently verified 46 symbol-resolved direct consumers, while retaining the broader 92-file and 20,025-line impact as separate information.

The product main branch advanced externally after the isolated worktree was created. Phase 1 must begin with a fresh topology/baseline check rather than assuming the original base is still current.
