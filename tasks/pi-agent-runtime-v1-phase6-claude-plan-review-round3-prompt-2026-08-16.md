You are the independent closure-only reviewer for Phase 6 of the yxdp2 Pi Agent Runtime integration.

Repository/worktree:
`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan`

Git base:
`a964c182a050c0dff80db67c32f6789db01f5597`

Current plan:
`tasks/pi-agent-runtime-v1-phase6-wiring-plan-2026-08-15.md`

Evidence JSON:
`tasks/pi-agent-runtime-v1-phase6-preflight-evidence-2026-08-15.json`

The Round 2 review whose named findings define this closure scope:
`tasks/pi-agent-runtime-v1-phase6-claude-plan-review-round2-2026-08-16.md`

Read `AGENTS.md`, `00_READ_FIRST_FOR_CODER_CLAUDE.md`, and `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` first. Then inspect the current source/contracts/deployment files yourself. Do not trust the plan, evidence JSON, prior review, or Codex statements as proof.

This is read-only. Do not edit files, install dependencies, start/stop services, mutate databases, alter Git state, or create commits. Read-only commands and non-mutating tests are allowed.

Frozen authorization remains Phase 6A through 6C development only after READY, with selector/delivery defaults still legacy. No commit, push, PR, merge, production deploy, canary activation, Phase 6D, legacy mutation/deletion, or destructive schema cleanup is authorized. MiniMax models/providers/endpoints are forbidden. Pi remains the sole Agent program counter/history owner for Pi sessions; Python remains the sole business, clinical, authorization, evidence, Receipt, audit, Artifact, and Completion owner.

Closure scope:

1. Round 2 P0-A: durable Host Policy state must preserve all authorization-bearing CapabilityDecisionState and OrchestrationState fields, and budget reserve/transition must be atomic with the idempotent invocation record under the same host-run lock.
2. Round 2 P0-B: the locked Node production container must start without weakening the exact whole-process environment allowlist; secret delivery, standard container keys, and image-level proof must be executable.
3. Round 2 P1-1: `default_agent_turn_v1` qualification must have a distinct suite, frozen cases, a concrete writer, configuration-fingerprint semantics, and a server-side task mapping that preserves authoring behavior.
4. Round 2 P1-2: the real unauthenticated bare-array `/chat/models` baseline must be reconciled with an exact authenticated response contract and every known caller/fixture migration.
5. Round 2 P1-3: lifecycle/bulk delete must have a non-conflicting request-id key, a public ingress location, and durable replay of the exact bulk response after legacy rows are deleted.
6. Round 2 P1-4: production-default `default_agent_kb_v2` terminal-answer semantics must be present in finalizer order and parity without generic citation rewriting.
7. Round 2 P1-5: product projection must preserve `artifact_json`/knowledge grounding and the synthetic `default_agent` parent progress row, while making an explicit decision about detailed Pi tool rows.
8. Round 2 P1-6: the independent Node PostgreSQL role must have a concrete secret/bootstrap/deploy/fresh-restore owner and negative public-table privilege checks.
9. Round 2 P2 closure: runtime contracts in the image and both schema registries; tombstone purge owner; feature-flag semantics; worker pool/timeout boundary; live `chat_messages` columns; async Tool polling/Run recovery owner; compose shared-netns exclusions.

For each named item, return CLOSED / PARTIAL / OPEN with plan line evidence and independent source evidence. A closure is not valid if its new text creates an internal contradiction, impossible API/schema/container behavior, dual truth, duplicate-effect path, secret exposure, or a new material design choice that Codex would need to invent while implementing 6A-6C. You may report a newly introduced P0/P1 only when it is caused by these closure edits or directly prevents execution of the named closure; do not reopen unrelated Later architecture.

Required output:

1. Overall closure assessment
2. Closure table for all 9 numbered items
3. Remaining P0/P1 blockers with file:line and plan-line evidence, trigger, causal chain, and exact required change
4. Non-blocking P2 notes
5. Phase readiness: 6A / 6B / 6C
6. Exact next action
7. Final line exactly one of:
   `VERDICT: READY`
   `VERDICT: CHANGES_REQUIRED`

Return READY if all Round 2 P0/P1 findings are closed and no closure-introduced P0/P1 prevents Codex from implementing the authorized 6A-6C scope. Optional Later work must not block READY.
