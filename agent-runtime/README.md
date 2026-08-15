# yxdp2 Agent Runtime

Phase 3 foundation for the Pi-based Agent control plane.

Current status: the frozen V1 contracts, Pi R1-R7 Harness, durable PostgreSQL
`Storage`/`SessionRepo`, service-authenticated session/run controller, real Run
carrier/projection/finalizer, and Python exact-route model gateway are
implemented. The adapter persists Run identity in `op.meta` plus
`yxdp.run-binding.v1`, keeps only the current Grant reference in `fact.custom`,
and maps the Python audit id to the settled Pi assistant `responseId`; it does
not create a second control journal or hold provider credentials.

Phase 3 intentionally has no product-facing route and no business write tool.
Therefore a natural model stop cannot produce product success: until Phase 4
adds qualified Completion Receipts, the terminal finalizer records a failed or
cancelled outcome. Existing yxdp product paths remain unchanged.

Requirements:

- Node.js exactly `22.19.0`
- no provider credentials in this process
- loopback binding only

The controlled Pi packages are repository-owned immutable tarballs under
`../third_party/pi/0.84.1-yxdp.4/`. Their names intentionally retain the
upstream-compatible `@earendil-works` scope, while the exact `-yxdp.4` version,
fork commit, manifest hashes, and relative lock entries identify the fork.
See `contracts/agent-runtime/v1/PI_PACKAGE_DISTRIBUTION.md` for the offline
release-cache procedure.

Commands:

```bash
npm ci --ignore-scripts
# Hospital delivery uses the validated bundle cache:
# npm ci --ignore-scripts --offline --cache <delivery-bundle>/npm-cache
npm run check
npm run build
node dist/server.js
```

The PostgreSQL adapter is exported from `src/postgres/index.ts`. Call
`PostgresSessionRepository.migrate()` before use. Production defaults to the
`public` schema; tests use a unique, validated schema and drop only that exact
schema. Canonical entries, registers, and usage writes, plus stats and registered
extension projections, share one fenced transaction. Branch paths are derived
from canonical `agent_entries.parent_id` links with a recursive PostgreSQL query;
no ancestor closure is materialized per entry. A renewable single-writer lease
rejects stale writers after takeover, while the repository borrows connections
from the supplied `pg.Pool` instead of pinning one per session.

The service is disabled by default. With `AGENT_RUNTIME_ENABLED=false`,
`/healthz` reports process health and `/readyz` remains unavailable. Enabling
it requires loopback Python/Node URLs, distinct 32-character service tokens,
the existing PostgreSQL DSN, and a ready Python gateway:

```text
AGENT_RUNTIME_ENABLED=true
AGENT_RUNTIME_SERVICE_TOKEN=<Node service token, 32+ chars>
AGENT_RUNTIME_PYTHON_GATEWAY_URL=http://127.0.0.1:8000
AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=<Python service token, 32+ chars>
AGENT_RUNTIME_PG_DSN=<existing PostgreSQL DSN>
AGENT_RUNTIME_PG_SCHEMA=agent_runtime
AGENT_RUNTIME_PG_POOL_MAX=10
```

Python separately requires `AGENT_RUNTIME_NODE_URL`,
`AGENT_RUNTIME_NODE_SERVICE_TOKEN`, `AGENT_RUNTIME_PYTHON_SERVICE_TOKEN`, and
the Python-only `AGENT_RUNTIME_GRANT_DERIVATION_KEY`. Its internal readiness
gate proves mock mode is off, Registry effective mode is true, the exact
`general_capability_authoring_v1` route is qualified, the audit constraint is
migrated, and every active Grant matches the current derivation-key
fingerprint. No service token, Grant token, provider key, or raw provider base
is stored in Node canonical data or model request bodies.
