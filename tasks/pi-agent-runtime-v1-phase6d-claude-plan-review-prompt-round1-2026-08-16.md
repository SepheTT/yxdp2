You are the independent strict reviewer of a Phase 6D development and activation plan. You have no prior conversational conclusions to preserve. Review the current repository and plan from source evidence; do not trust the plan's claims without checking them.

Repository root:
`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan`

Primary plan:
`tasks/pi-agent-runtime-v1-phase6d-cutover-plan-2026-08-16.md`

Read-only evidence artifact:
`tasks/pi-agent-runtime-v1-phase6d-preflight-evidence-2026-08-16.json`

Prior architecture plan, only as a contract to compare against current source:
`tasks/pi-agent-runtime-v1-phase6-wiring-plan-2026-08-15.md`

Read and obey `AGENTS.md` and the two highest-priority project documents it names. Inspect current Git state and the relevant production code, tests, deployment scripts, schema, selector, model qualification/readiness, metrics, capacity harness, Chat ingress/UI, lifecycle and rollback behavior yourself. This is a read-only review: do not edit files, run writes, start/stop services, call live models, change database/configuration, or activate any selector.

Review objective: determine whether the plan is concrete and safe enough for Codex to begin **Phase 6D0 development only**, with selector remaining `legacy`. Also judge whether its later 6D1/6D2 gates are internally executable without silently authorizing them.

Apply strict severity:

- P0: directly blocks a safe implementation or can cause safety/data/effect/controller/cross-runtime corruption.
- P1: material ambiguity or missing contract likely to cause rework, an unexecutable gate, broken rollback, or incorrect scope.
- P2: useful improvement that does not block starting 6D0.

For every finding include exact `file:line` evidence, trigger, causal chain, and required plan correction. Distinguish current-source facts from planned behavior. Do not reopen closed architecture unless current source proves a contradiction. Do not demand new infrastructure, services, workers, or generalized platforms without proving necessity for this Phase.

Explicitly audit:

1. exact `*`/allowlist/selector fail-closed semantics and whether the plan's validation cases are implementable;
2. model qualification -> route -> readiness ordering and rollback consequences;
3. whether backend+Node recreation and shared network namespace handling are operationally correct;
4. whether the proposed capacity profile can actually prove the stated production-compose/worker claims;
5. whether the proposed metrics bridge is compatible with current auth and `/metrics` ownership and is sufficient for gates;
6. whether the apply/rollback script would be atomic, secret-safe and recoverable without becoming a new truth owner;
7. exact legacy drain detector and `legacy_readonly` scope/behavior, including pinned/document/clinical exemptions;
8. whether deleting `_handle_default_agent_turn` can preserve all required callers and user-visible behavior;
9. measurable canary/global thresholds, rollback triggers and evidence pack completeness;
10. authorization boundaries: plan review must not be treated as development, config, deploy, activation, DB/model write, commit or release authority.

Required response structure:

1. `## 1. Verdict` — exactly `VERDICT: READY` or `VERDICT: NOT READY`.
2. `## 2. Scope and requirement coverage`.
3. `## 3. Findings` — ordered P0, P1, P2; say `None` for an empty severity.
4. `## 4. Dependency and execution-order audit`.
5. `## 5. Test, observability, rollout and rollback audit`.
6. `## 6. Required plan edits before development` — a finite checklist; `None` if READY.
7. `## 7. Now / Later / Not needed`.

End with the verdict line again. A READY verdict means only that 6D0 development may be requested; it is not authorization to implement or activate anything.
