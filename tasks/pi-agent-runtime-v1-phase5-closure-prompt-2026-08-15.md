# Context-free closure-only review: Pi Agent Runtime V1 Phase 5

You are a fresh reviewer with no trusted prior context. Work read-only in:

`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase5`

Review the complete uncommitted diff from base commit `ff6136e3f67927a7c8fb9f2dcd6146dbf49b978d` for the authorized Phase 5 hidden experimental `authoring_revision_v1` vertical slice. Read `AGENTS.md`, the priority docs it names, and the frozen Phase 5 errata in `tasks/pi-agent-runtime-v1-development-plan-2026-08-14.md`. Independently inspect the code, callers, database constraints, tests, runtime state, and git topology. Do not accept the validation pack or implementation comments as proof.

Closure scope is limited to whether this Phase 5 implementation is safe and executable under its frozen boundary. In particular, verify:

- Python owns authoring truth, grants, Tool/Receipt/Outbox, governance validation and Completion; Node owns durable Agent runtime state and never receives provider credentials or the grant derivation key.
- Full five-field canonical snapshots, JCS content hashes, immutable qualified revisions, CAS, request/invocation idempotency, single active Authoring session per draft, and at most one committed revise per run are actually enforced.
- Existing legacy Authoring validator behavior is preserved; the new wire schema is strict without changing old malformed-input semantics.
- Runtime-profile lookup/cache/readiness/reconciliation are fail-closed, profile-bound, and crash position 12 settles only from existing Receipt/Completion after Grant expiry with zero new model/tool/business effect.
- Experimental create/session/run paths require authenticated owner/department scope, are default-off and hidden, issue fixed 15-minute Grants without replay-based TTL extension, and cannot Apply, publish, enumerate drafts, or invoke external business operations.
- The local-stack integration is conditional, ordered after backend health, uses the locked offline Node/npm toolchain, and leaves the default disabled stack unchanged.
- Schema inventories, migrations, constraints/indexes, negative tests, cleanup, and MiniMax/M2.7/provider-endpoint bans remain intact.
- No UI/product cutover, Pi fork mutation, external business operation execution, release, deployment, or unrelated work is included.

Run proportionate read-only tests where useful. Distinguish static inference, unit/integration tests, live PostgreSQL evidence, and true Node crash evidence. Report only actionable Phase 5 findings with exact `file:line` evidence. P0/P1 must directly block this authorized scope; P2 is follow-up unless you explain why it blocks. Do not reopen Phase 6, retention, production deployment, or product migration as Phase 5 blockers because they are explicitly deferred.

End with exactly one verdict: `APPROVE` or `CHANGES REQUIRED`.
