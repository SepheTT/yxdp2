# yxdp2 Agent Runtime

Phase 1 foundation for the Pi-based Agent control plane.

Current status: the frozen V1 contracts, loopback-only service skeleton, Pi R1
Harness package, and durable PostgreSQL `Storage`/`SessionRepo` are implemented.
Python gateways, product routes, model/tool execution, durable Run carriers,
and all clinical decision paths remain gated by later phases.

Requirements:

- Node.js exactly `22.19.0`
- no provider credentials in this process
- loopback binding only

The controlled Pi packages are repository-owned immutable tarballs under
`../third_party/pi/0.84.1-yxdp.2/`. Their names intentionally retain the
upstream-compatible `@earendil-works` scope, while the exact `-yxdp.2` version,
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
the skeleton requires a 32-character internal service token; no model, tool, or
medical/business effect is implemented in Phase 1.
