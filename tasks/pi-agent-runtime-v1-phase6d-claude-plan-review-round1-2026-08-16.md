# Phase 6D Plan Review — Claude Round 1

**Reviewer:** Claude Opus, context-independent local CLI, read-only tools only
**Duration:** 784 seconds
**Result:** `VERDICT: NOT READY`

## 1. Verdict

**VERDICT: NOT READY**

The reviewer independently read `AGENTS.md`, the priority project documents, the Phase 6D plan, preflight evidence, prior Phase 6 plan and relevant current source. It did not verify live DB/runtime counts because its tool set was intentionally limited to read-only repository inspection; its blocking findings rely on current source and deployment files.

## 2. P0

### P0-1 — Wrong configuration owner

The proposed apply tool writes `.env.production`, but the hospital offline path declares `hospital.env` the only operator-owned source and regenerates `.env.production` on install/update (`scripts/lib/merge_hospital_env.py`, `scripts/prepare_hospital_offline_delivery.sh`). A later update can silently revert the selector and invalidate rollback state.

Required correction: explicitly support the two deployment owners. Hospital offline mode must update `hospital.env` and use the existing merge owner; direct staging/deploy mode may update `.env.production` only after proving it is not generated.

### P0-2 — Empty/mixed allowlist outcome is ambiguous

Current runtime returns legacy for a non-allowlisted user, while production env validation rejects empty allowlist before startup. The plan's prose could be implemented as a runtime exception that makes every ordinary Chat creation return 503.

Required correction: freeze a selector/allowlist matrix with exact runtime result and error/status code. Empty must be rejected by deployment validation and remain legacy if somehow reached at runtime; mixed `*` + ID must be a distinct fail-closed config/runtime error.

## 3. P1

1. Metrics ownership must distinguish backend, Node, worker and PostgreSQL truth. Worker-executed tool metrics do not appear in backend's Prometheus registry.
2. Backend `/metrics` is currently unauthenticated but not nginx-exposed; the plan's `auth required` test must name the endpoint and consumer. Node `/metrics` is already service-token protected.
3. `scripts/test_default_agent_runtime_selection.sh` does not exist and was not an explicit deliverable.
4. Production-compose capacity has no execution vector: Node is loopback-only, root scripts are not in the backend image, and production env is exact/locked.
5. Shared `max_jobs=4` starvation is new 6D0 scope, not an original §9.2 item, and needs necessity plus a numeric definition.
6. Backend/Node recreate order must stop Node first because it shares backend's network namespace; the current order has not been rehearsed with a live Node.
7. Atomic env rewrite must preserve uid/gid/mode, refuse symlinks, use same-filesystem rename and salt the allowlist fingerprint.
8. Compare-and-set must verify effective values inside the recreated backend, not only the file; settings are process-cached and shell env can override `--env-file`.
9. The 24-hour per-minute readiness sampler has no named owner, storage or miss criterion.
10. Failed initial Pi provisioning leaves visible `runtime_kind=pi_v1/lifecycle_failed` sessions. The plan needs a metric, zero-normal ceiling and user-facing handling.
11. 6D2 readonly scope omits `session_type IS NULL` and does not define `scheduled_notify` or unknown legacy session types; deleting the old loop can silently send missed sessions into the generic Chat loop.
12. The drain detector covers parent `_source=default_agent_chat` but not child `_source=default_agent_child_skill`.

## 4. P2 accepted for the next revision

- Make the Git anchor unambiguous: implementation parent `a964c182`, Phase 6 commit `5f467372`.
- Mark selector-before-allowlist behavior as already satisfied and add regression only.
- Reuse `scripts/lib/agent-runtime-production.sh` topology helpers.
- Replace the document-before-default-agent test invariant instead of deleting it; add fail-closed Pi + persistent document-context regression.
- Define the global error denominator/window and lease-TTL source.
- Add `--env-file` to compose config validation.
- Make RSS/event/durable-row capacity thresholds falsifiable.

## 5. Required plan edits

The reviewer required the 14 P0/P1 corrections above before development. It explicitly did not request new monitoring services, a third routing switch, a dedicated Agent worker, dual-write/controller, Pi-to-legacy fallback, migration of legacy sessions, or reopening the Node/Python ownership split.

## 6. Authorization boundary

This review authorizes no implementation, configuration, model/DB write, deployment, activation, commit, push, merge or release. A later `READY` means only that Phase 6D0 development may be requested.

**VERDICT: NOT READY**
