You are a senior platform engineer. Work in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planA` (branch `docs/catalog-unify-plan`). Implement **slices A and B** of `tasks/platform-capability/catalog-unify-plan.v1.md`. The user confirmed the plan on 2026-10-04. Production code changes are authorised for these two slices only.

# User decisions (binding; also in decisions doc sections N-supplement and O)

- The 32 pending items follow v1 section 6: keep 2, merge 23 (controlled-excerpt contract v1–v24 grouped as one catalog theme, each version's behaviour and validation unchanged), retire 7.
- Retired entries do not appear in the public catalog; a developer-side exclusion ledger stays auditable.
- Trial entries are visible and usable only for admin/dev.
- The existing capability catalog page is reused (that page is slice D, not now).
- N-7 applies only to kinds that have a template. That matters in slice C, later; do not implement it now.

# Scope: slices A + B only (v1 section 8)

- **A.** Identity / verdict / acceptance response structure:
  - `schemas/runtime_capability_catalog.py`;
  - the deployable policy JSON generated offline from the frozen inventory CSV plus the confirmed decisions, by `scripts/build_runtime_capability_catalog_policy.py`;
  - the acceptance index JSON;
  - a consistency unit test: every registered source key is canonical, merged, excluded or pending, and anything uncovered fails.
- **B.** Extend `build_runtime_capability_catalog` in place, with a read-only source adapter module, to produce `runtime_capability_catalog_v2` entries:
  - the seven categories, bindings, the plain-language four-part text, status, audience, availability, acceptance refs;
  - the existing v1 fields kept as slices of the same result, so current readers keep working;
  - building the catalog must not dispatch tools, start sandboxes or touch the network.

Not now: slices C (authoring/save validation), D (API/page), E. Do not change runtime behaviour, permissions or databases.

# Tests

- New unit tests for policy generation and the consistency coverage.
- Generator tests: entries for the current 7 patient tools + KB, 8 blocks, 2 template variants and 13 V2 nodes; no side effects; actor projection (member does not see trial).

From `backend/`, run `-p 'test_*catalog*.py'`, `-p 'test_general_authoring*.py'` and `-p 'test_patient_record_material*.py'` with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_plana_test`.

# Discipline

- Do not read or print `.env` or secrets.
- Do not call real models. Do not write to the main database.
- Do not commit. Do not touch other worktrees.
- Keep changes minimal and match surrounding style.
- Write a report to `tasks/platform-capability/prompts/catalog-impl-AB.report.md`.

# Final reply (in Chinese)

Files changed and why, how the policy JSON is produced, test results, anything deferred.
