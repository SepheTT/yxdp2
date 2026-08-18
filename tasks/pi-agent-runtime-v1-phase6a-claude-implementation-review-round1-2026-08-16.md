# Phase 6A Claude Implementation Review — Round 1

- Reviewer: Claude Opus (`xhigh`, plan/read-only permission mode)
- Session: `da5557af-246f-489c-9c7c-59bd4f08b803`
- Scope: Phase 6A implementation against the approved Phase 6 plan
- Verdict: `CHANGES REQUIRED`

## P1 blockers

1. The offline forbidden-provider scan does not require `rg`; when `rg` is absent the `if` condition treats exit 127 as no match and the integrity report falsely records the scan as passed.
2. Lifecycle retry can lose the Pi runtime session identity after the binding is revoked because operation creation only reads `provisioning`/`active` bindings. That can skip unknown-effect checks and Node deletion before deleting Chat state.
3. Invalid production DSN parsing can expose the full credential-bearing input through the native `URL` exception. Startup configuration errors must emit only bounded safe codes.
4. Phase 6A lifecycle tests do not yet cover delete, every durable resume boundary, unknown-effect rejection, and tombstone purge behavior.
5. The delete cursor precondition is returned as HTTP 409 instead of the frozen HTTP 412 contract. Python also caches the stale epoch indefinitely and retries Node failures without a bound.

## P2 follow-up findings considered during closure

- Make the fast-deploy optional-service branch explicit under `set -e`.
- Normalize relative DSN secret paths before shell and Compose consumers use them.
- Stop repeatedly touching already-closed async terminal rows.
- Check effective `PUBLIC` table privileges rather than only explicit role grants, and include a public business-table fixture.
- Avoid passing the application role password in `docker exec` arguments.
- Read the Node PID 1 environment from `/proc/1/environ` for the runtime contract check.
- Validate wildcard canary activation even when the runtime service is disabled.
- Emit a durable database-role bootstrap validation report.
- Remove the duplicate Agent Runtime retag entry and avoid a production Compose build path that cannot succeed from a clean offline checkout.
- Do not purge unknown-effect/lifecycle-failed tombstones.

The reviewer also confirmed that the Phase 6 DDL/migration shape, identity contracts, Node environment gates, container topology, restore ordering, offline evidence, and Phase 4/5 regression checks were otherwise structurally sound.
