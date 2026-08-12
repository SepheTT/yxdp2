# Claude closure-only review — round 4

Date: 2026-08-12
Scope: admin `pin_ref`, progress cursor, and direct regressions
Mode: strict read-only
Verdict: **CHANGES REQUIRED**

## Independent evidence

- Claude independently resolved imports to this worktree and ran the directly relevant tests.
- `test_github_import` + `test_remote_skill_package_service`: 53 tests passed.
- `test_skill_runs_api`: 38 tests passed.
- The two named round-2 residues were confirmed fixed: explicit admin tag pins preserve legacy semantics, and both DB-backed progress branches derive the cursor only from returned rows.

## Findings

1. **P2 — summary services still exposed the unsafe cursor under `next_after_seq`.** The current callers ignored it, but a future caller could reintroduce the race. Smallest fix: drop or rename the key.
2. **P2 — review DB-backed cursor clamp lacked a regression test.** The general branch was covered, but the structurally identical review branch could diverge without CI detecting it.
3. **P2 — personal tag URLs were still resolved through the branch-only endpoint.** A member importing a tag such as `v1.2.0` received a misleading 404. Personal branch and tag refs should resolve through GitHub's commits endpoint and persist an immutable SHA.

No P0 or P1 findings remained.

`CHANGES REQUIRED`
