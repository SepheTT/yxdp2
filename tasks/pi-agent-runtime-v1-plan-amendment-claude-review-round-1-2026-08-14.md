# Phase 1/2 Plan Amendment — Claude Review Round 1

Date: 2026-08-14

Reviewer: fresh Claude Code process, no resumed session

Verdict: CHANGES REQUIRED

## Independently verified

- Current product branch is fc2b8217 while main and origin/main are 324e5f1d; the current branch is 1/1 diverged.
- origin/main contains no agent-runtime or contracts/agent-runtime tree, so Phase 0 content must be replayed into a new Phase 1 base.
- Pi Phase 0 base is committed at a81ff19c5 and the current Pi worktree contains only the uncommitted Phase 0A R4 spike.
- Consumer inventory is reproducible at 46 direct consumers and 92 old-path files totaling 20,025 lines.
- The Phase 1 Slice 1 + Slice 2 + complete R1 and Phase 2 R2-R7 split matches harness.md Part 8 and the real coding-agent AgentHarness.create value consumer.
- PostgreSQL/conformance phase ownership, R1 anti-placeholder gates, work estimates, safety ownership, and MiniMax boundaries are internally consistent.

## Blocking findings

### P0-1 — Product clean base could not receive Phase 0 under the stated authorization

The plan required replaying fc2b8217 into a new branch, but its authorization section excluded local commits/history integration. A new branch from current main therefore had no agent-runtime, contracts, third-party Pi artifacts, or dependency pins and could not begin Phase 1.

Required correction: the future Phase 1 authorization must explicitly include both production edits and local commit/history replay while still excluding push, PR, merge, release, and deploy.

### P1-2 — No symmetric clean worktree decision for the Pi fork

The plan named only the product worktree. Reusing the current Pi worktree would contaminate Phase 1 with an uncommitted Phase 2 R4 spike; creating a new Pi worktree lacked a frozen base/path/branch and spike disposition.

Required correction: freeze a new Pi Phase 1 worktree from committed base a81ff19c5, leave the R4 spike untouched in the original worktree, and do not carry it into Phase 1.

### P1-3 — Target Harness package rebuild and exact re-pin were missing

agent-runtime remained pinned to the Phase 0 yxdp.1 tarballs, which expose the pre-Slice target. The Phase 1 PostgreSQL backend and shared conformance therefore had no executable path to the new target types.

Required correction: freeze a new three-package offline version, pack from the Phase 1 fork commit, record manifest/hashes/SBOM/dry-run/full scans, update agent-runtime exact file pins/lock, and make those artifacts a Phase 1 output and gate even when provider source is unchanged.

## Non-blocking observations

- The complete R1 slice is the same upstream runtime shell called minimal R1 in the feasibility estimate; estimates remain risk ranges.
- The database shared-id physical layout choice remains an implementation decision bounded by conformance, not an architecture blocker.
- The disposable yxdp spike test-script entry must remain with the original spike and not enter the Phase 1 clean branch.
- The plan should avoid claiming an independently archived Phase 0 closure review when only the Phase 0 validation pack is present.
