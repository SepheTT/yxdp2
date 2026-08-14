# yxdp2 Agent Runtime

Phase 0 skeleton for the planned Pi-based Agent control plane.

Current status: design and contract validation only. It does not implement the
Pi Harness, PostgreSQL Storage, Python gateways, product routes, or any clinical
decision path. Those remain gated by Phase 0A and later phases.

Requirements:

- Node.js exactly `22.19.0`
- no provider credentials in this process
- loopback binding only

The controlled Pi packages are repository-owned immutable tarballs under
`../third_party/pi/0.84.1-yxdp.1/`. Their names intentionally retain the
upstream-compatible `@earendil-works` scope, while the exact `-yxdp.1` version,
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

The service is disabled by default. With `AGENT_RUNTIME_ENABLED=false`,
`/healthz` reports process health and `/readyz` remains unavailable. Enabling
the skeleton requires a 32-character internal service token; no model or tool
effect is implemented in Phase 0.
