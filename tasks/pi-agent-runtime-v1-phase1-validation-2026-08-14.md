# Pi Agent Runtime V1 — Phase 1 validation

Status: **PHASE 1 COMPLETE — BRANCH FIX CLAUDE APPROVE**. The authorized Phase
1 implementation, pre-production branch-storage correction, validation, and
fresh-context closure review are complete locally. Nothing was pushed, merged,
released, deployed, or applied to a production database.

## Outcome

- Pi now provides the frozen Slice 1/2 public surface, Memory/SessionTree and
  shared conformance, plus a real R1 `AgentHarness` runtime shell. The
  coding-agent server constructs that real value. Phase 2 generation/tool and
  deferred-route behavior was not started.
- yxdp2 now provides a PostgreSQL `Storage` and `SessionRepo` for Pi. Canonical
  entries/registers/usage, the stats projection, and registered operation/event
  extension projections commit atomically under a renewable single-writer lease
  and fence. Branches are derived from canonical `agent_entries.parent_id` by a
  recursive CTE; no ancestor closure is persisted per entry.
- Forks are placed into the same local admission queue as commits, so a fork
  captures one coherent boundary. Corrupt JSON, unknown namespaces, dangling
  final references, incompatible storage versions, active competing writers,
  and stale fences fail closed.
- The adapter borrows connections from a supplied `pg.Pool`; twenty open
  sessions stayed within a pool maximum of four instead of pinning one
  connection per session.
- The exact `.2` Pi bundle, package lists, hashes, lockfile, CycloneDX SBOM,
  license inventory, forbidden-marker scans, offline install, and audit evidence
  are mutually consistent.

## Commits and topology

| Repository | Branch | Commit |
|---|---|---|
| yxdp2 Phase 1 implementation | `codex/pi-agent-runtime-v1-phase1` | `f68960a9` |
| yxdp2 linear branch-storage correction | `codex/pi-agent-runtime-v1-phase1` | `d210f557` |
| Pi R1 foundation | `codex/yxdp2-agent-runtime-v1-phase1` | `82f8eeac0` |
| Pi durable adapter SPI | `codex/yxdp2-agent-runtime-v1-phase1` | `8479a9f4a` |

The original yxdp2 checkout remains untouched at
`HEAD == main == origin/main == 324e5f1d634d42e04f62ec69ff2e75bc03eeee71`
with `main...origin/main = 0 0`. The Pi Phase 1 worktree is clean at the source
commit recorded by the `.2` manifest.

## Verification

| Gate | Result |
|---|---|
| Pi root `npm run check` | pass |
| Pi complete `npm run build:offline` | pass |
| Pi Harness focused suite | 16 files, 138 tests passed |
| coding-agent real R1 construction | 12 tests passed |
| provider/model policy regression | 5 files, 66 tests passed |
| agent-runtime check on PostgreSQL 16 | 49 tests passed, 0 failed |
| PostgreSQL focused reporter | 38 reported tests passed, 0 failed |
| 10,000-entry linear branch | 10,000 canonical rows; one append produced 10,001 |
| Python contract verifier | 24 schema, 3 canonical, 4 hash cases passed |
| package/hash/SBOM verifier | pass for all three `.2` packages |
| clean exact-lock offline install | 117 packages; 49/49 check passed |
| delivered dependency `npm audit` | 0 vulnerabilities |
| disabled live service | `health=200`, `ready=503` |
| enabled live service | `ready=200` |
| unpacked tarball/dist/lock forbidden scan | 0 matches |
| old Harness/JSONL/SQLite product-path scan | 0 matches |
| `git diff --check` in both worktrees | pass |

The final Node evidence uses Node `22.19.0` and npm `10.9.3`. The SBOM has 116
unique components and 117 unique dependency nodes, with no duplicate refs, no
missing license metadata, and no workstation paths. npm 10.9.3 emitted two
identical components for the same nested package version; the saved SBOM
normalizes that identical duplicate and verifies that every dependency ref is
still resolved.

## PostgreSQL migration surface

Phase 1 owns exactly eight tables:

`agent_sessions`, `agent_entries`, `agent_registers`, `agent_usage_ledger`,
`agent_session_stats`, `agent_writer_leases`, `agent_operation_index`, and
`agent_events`.

Tests used a unique validated schema per case and dropped only that exact test
schema. No production migration was run.

## Closed branch-storage finding

The initial review found that materializing every ancestor for every leaf made a
linear N-entry session store `N(N+1)/2` branch rows. Commit `d210f557` removes
both transitive-closure tables and derives branch paths from canonical parent
links. The recursive query requires parent sequence numbers to decrease, so a
cyclic or non-monotonic corrupted chain terminates and fails closed.

The new real-PostgreSQL probe created a 10,000-entry chain, verified exactly
10,000 canonical rows, exercised newest/oldest scans, appended one child through
`Storage.commit`, and verified exactly 10,001 rows. Existing shared conformance,
fork, and rebuild tests remain green. Because no production migration has ever
run, the frozen fresh schema was corrected directly and no live-data migration
or destructive compatibility DDL was introduced.

## Diagnostics excluded from pass evidence

- The first offline attempt incorrectly inherited `--offline` while trying to
  seed an empty cache. A second setup omitted the shared contract corpus. Both
  were discarded; the final clean checkout had no `node_modules`, used the
  exact lockfile/cache, included the corpus, and passed 47/47. The branch
  correction was independently installed from a clean detached worktree and
  passed 49/49 with zero audit vulnerabilities.
- The isolated worktree has no ignored backend virtualenv. Python contracts were
  therefore verified in a temporary CPython 3.11.14 environment containing only
  the frozen dependencies.
- An earlier Pi full `./test.sh` run retained 12 baseline/environment failures:
  two stale Cloudflare fixture expectations and ten missing-`fd` isolated-cache
  cases. The affected files were unchanged. Phase 1 added no skip or quarantine;
  the required root check/build and the registered focused suites are green.

## Stop boundary

Phase 2 R2-R7, Python Gateway/product routes, medical/business tools, durable Run
carriers, Receipts, Completion, push/PR/merge/release/deploy, and production DB
migration remain outside this authorization. Run/receipt/crash-prefix evidence
is not applicable to this phase and was not fabricated.

## Independent closure review

On 2026-08-15, a fresh-context local Claude CLI process performed a read-only,
closure-only review of product commits `f68960a9` and `22cdc4a7` and Pi commits
`82f8eeac0` and `8479a9f4a`. It independently inspected Git, implementation,
tests, tarballs, manifest, lockfile, dry-run inventory, SBOM, forbidden surfaces,
and the original-main topology. Its verdicts were:

- Phase 1 blockers: **0**
- Scope: clean; no Phase 2 work was smuggled in
- Test/evidence: structurally credible and reconciled against the code
- Git topology: clean and original main unchanged
- Final verdict: **APPROVE**

That review's branch-storage follow-up is now closed by `d210f557` and the
10,000-entry probe above.

On 2026-08-15, a second fresh-context local Claude CLI process reviewed only
this correction and its direct regressions. It independently reconciled the
eight-table migration, commit/fork/rebuild paths, recursive branch semantics,
corruption termination, 10,000-entry test, reported test counts, scope, and Git
topology. Its verdicts were:

- Phase 1 blockers: **0**
- Closure: **CLOSED**
- Regression: **PASS**
- Scope: **IN SCOPE**
- Evidence: **SUFFICIENT**
- Git topology: **UNCHANGED**
- Final verdict: **APPROVE**

It recorded three non-blocking P2 hardening ideas: avoid loading payloads in a
future structure-only branch query, add one direct branch-read assertion on a
forked session, and optionally count aggregate rows across all eight tables in
the long-chain probe. These do not block the closed finding or the Phase 1 Gate.
The remaining follow-ups are listed in the JSON validation pack.
