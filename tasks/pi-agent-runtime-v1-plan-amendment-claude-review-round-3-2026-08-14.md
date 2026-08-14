# Phase 1/2 Plan Amendment — Claude Review Round 3

Date: 2026-08-14

Reviewer: fresh Claude Code process, no resumed session

## Verdict

APPROVE

Blocking findings: None.

## Independent evidence summary

- Product main and origin/main both resolve to 324e5f1d with 0/0 divergence; the Phase 0 branch is 1/1 diverged and the Phase 0 commit has no file overlap with the one newer main commit.
- The product clean branch requires replay of Phase 0 content; the plan now freezes the exact authorization, commit, branch, worktree, and replay procedure.
- The Pi Phase 1 branch is frozen from committed a81ff19c5; the uncommitted R4 spike remains in the original Pi worktree and is not carried.
- The real coding-agent runtime consumer invokes AgentHarness.create and only requires the upstream R1 settings/runtime-shell surface. The Phase 1 Slice 1 + Slice 2 + R1 + PostgreSQL and Phase 2 R2-R7 split matches Harness Part 8.
- Independent source scanning found all relevant harness-origin imports registered. The consumer map reconciles to 46 direct consumers, 92 old-path files, and 20,025 lines, with 38 files overlapping between the two views.
- Pi has exactly eight non-private workspace packages. The amended version follow-set covers all eight manifests plus retained private internal pins, while actual yxdp packaging remains limited to agent-core, ai, and telemetry.
- The yxdp.2 package/manifest/hash/SBOM/full-scan/offline-install/re-pin chain now forms an executable Phase 1 Gate.
- Work estimates reconcile to 46-83 remaining days and Phase 1 plus Phase 2 reconcile to 32-57 days.
- The safety boundary remains intact: Python owns permissions, medical and business truth, Receipts, completion, provider keys, and the MiniMax ban; Pi owns the Agent engine.

## Executability conclusion

The amended plan can be executed by another engineer without inventing a missing architectural, migration, authorization, worktree, or package-versioning decision. The review is read-only and does not authorize Phase 1 implementation.

## Non-blocking execution notes

- Where the machine-readable consumer map is file-granular, the plan's symbol-level unchanged-helper relocation requirement takes precedence.
- Phase 1 should explicitly list public exports removed by the registered browser-smoke adapter.
- Do not use Pi's npm run version:* commands because the upstream sync script writes caret ranges; set the frozen exact versions and regenerate lock artifacts without changing the script.
- Phase 2 will require a separately frozen artifact version under its own future authorization.
