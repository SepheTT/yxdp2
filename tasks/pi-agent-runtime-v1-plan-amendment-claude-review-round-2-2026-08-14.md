# Phase 1/2 Plan Amendment — Claude Review Round 2

Date: 2026-08-14

Reviewer: fresh Claude Code process, no resumed session

Verdict: CHANGES REQUIRED

## Findings closed from round 1

- Product and Pi clean-worktree/replay procedures are executable and preserve the uncommitted spikes.
- Future authorization explicitly includes Phase 1 production edits plus local commits/history replay and still excludes external publication actions.
- The yxdp.2 three-package repack/re-pin, manifest, hash, SBOM, scan, offline install, and Phase 1 Gate are now present.

## Remaining blocking finding

### P1 — Three-package version bump violated the Pi monorepo lockstep version policy

The plan raised only agent-core, ai, and telemetry to 0.84.1-yxdp.2. Other non-private workspace packages and private workspace dependents still pinned exact yxdp.1 versions. Pi's version tooling and generated coding-agent lock artifacts require a coherent lockstep workspace, so root lock generation and offline checks could not complete without an unregistered decision.

Required correction: register every non-private workspace package manifest and every retained internal dependency pin as version-only follow-up files, while keeping the actual yxdp delivery set limited to agent-core, ai, and telemetry.

## Independent count correction

The reviewer described nine non-private packages. A direct current-source check found eight: agent, ai, client, coding-agent, protocol, server, telemetry, and tui. Evals is private but has retained internal pins that must follow the new version. The old sqlite-node package is removed before the version step. The plan correction uses the current-source count and explicitly names every file category.

## Non-blocking observations

- The 46 direct consumers and 92 old-path files overlap; they are two views of scope, not disjoint sets.
- Relocated built-in tool helpers implicitly require their unchanged utility dependencies.
- The existing telemetry schemas remain authoritative even though R12 is Later.
- Phase 2 will need its own future artifact version.
- Untracked spike tests remain behind automatically under the new-worktree/cherry-pick procedure.
