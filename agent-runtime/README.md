# yxdp2 Agent Runtime

Phase 5 hidden experimental vertical slice for the Pi-based Agent control plane.

Current status: the frozen V1 contracts, Pi R1-R7 Harness, durable PostgreSQL
`Storage`/`SessionRepo`, service-authenticated session/run controller, real Run
carrier/projection/finalizer, and Python exact-route model gateway are
implemented. The adapter persists Run identity in `op.meta` plus
`yxdp.run-binding.v1`, keeps only the current Grant reference in `fact.custom`,
and maps the Python audit id to the settled Pi assistant `responseId`; it does
not create a second control journal or hold provider credentials.

Two execution profiles are implemented: the test-only `effect_probe_v1` and
the hidden `authoring_revision_v1`. The Authoring profile can read one
Session-bound PostgreSQL draft and commit one immutable, host-validated identity
revision; it cannot Apply, publish, enumerate drafts, or call an external
business operation. Product success requires a qualified host Completion
Receipt. Existing product paths and the legacy Authoring loop remain unchanged.

Requirements:

- Node.js exactly `22.19.0`
- no provider credentials in this process
- loopback binding only

The controlled Pi packages are repository-owned immutable tarballs under
`../third_party/pi/0.84.1-yxdp.5/`. Their names intentionally retain the
upstream-compatible `@earendil-works` scope, while the exact `-yxdp.4` version,
fork commit, manifest hashes, and relative lock entries identify the fork.
See `backend/app/contracts/agent-runtime/v1/PI_PACKAGE_DISTRIBUTION.md` for the offline
release-cache procedure.

Commands:

```bash
npm ci --ignore-scripts
# Hospital delivery uses the validated bundle cache:
# npm ci --ignore-scripts --offline --cache <delivery-bundle>/npm-cache
# Provision a dedicated disposable database before running tests:
createdb -h 127.0.0.1 -U postgres agent_runtime_test
export AGENT_RUNTIME_TEST_PG_DSN='postgresql://postgres:<password>@127.0.0.1:5432/agent_runtime_test'
npm test
npm run check
npm run build
dropdb -h 127.0.0.1 -U postgres agent_runtime_test
node dist/server.js
```

`npm test`, `npm run check`, and direct PostgreSQL test invocations require
`AGENT_RUNTIME_TEST_PG_DSN`. Only a PostgreSQL URL whose database name ends in
`_test` is accepted; missing/invalid values fail with setup instructions before
connecting. `PG_DSN` is never a fallback. The Python capacity fixture and Phase 6
validation script follow the same rule. Build alone needs no database.
Tests clean up their own schemas on success and ordinary failures, including
setup failures. Forced process termination (for example SIGKILL) cannot execute
cleanup hooks; use a disposable database and delete it after the suite.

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
fingerprint. The Authoring path additionally requires the Python-only
`AGENT_RUNTIME_EXPERIMENTAL_AUTHORING_ENABLED=true`; Node never reads that
switch. No service token, Grant token, provider key, or raw provider base is
stored in Node canonical data or model request bodies.

The canonical local-stack scripts manage this process only when
`AGENT_RUNTIME_ENABLED=true`. They wait for Python migrations and health first,
resolve and verify an already-installed offline Node `22.19.0`/npm `10.9.3`
bundle, build with those exact binaries, then launch Node through an
explicit clean-environment allowlist and require Node `/readyz` before starting
workers and the frontend. Python-only derivation/encryption keys and provider
credentials are rejected by Node as a second boundary. With the default false
switch, the existing local stack is unchanged.

Set `AGENT_RUNTIME_TOOLCHAIN_DIR` to the root of a delivery bundle containing
either `bin/node` plus `lib/node_modules/npm/bin/npm-cli.js`, or the equivalent
`node_modules/node` and `node_modules/npm` layout. If unset, local development
may reuse an exact, fully installed npm `_npx` bundle; every candidate is
executed and must report the frozen versions before it is used. The stack never
asks `npx` to resolve packages or access a registry while starting.

Local version probes, builds, and the Node service all use
`<repo>/storage/agent-runtime-home` as HOME, created only when executing them.
Host npm cache bundles are searched read-only; their executables run with the
isolated HOME and a clean environment. The Node environment allowlist remains
unchanged: `AGENT_RUNTIME_HOME` is a launcher setting, not a Node environment key.
