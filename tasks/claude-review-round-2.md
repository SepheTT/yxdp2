# Claude closure-only review — round 2

Date: 2026-08-12
Scope: first-round findings, regressions caused by their fixes, and persisted-run `ability_kind`
Mode: strict read-only
Verdict: **CHANGES REQUIRED**

## Independent evidence

- Static production-path review covered capability projection, local/remote package import, general/review progress, Workflow V2 runtime, authoring, Workbench/result/log consumers and API types.
- Claude independently ran the nine directly relevant backend modules, `test:execution-view`, `test:capability-center`, `test:workflow`, and `tsc --noEmit`; all passed.
- Read-only DB checks confirmed all current `skill_versions.created_at` values are UTC-compatible strings and reproduced the version-selector differential: old selector 30 candidates with 21 stale, new selector 9 candidates with 0 stale.
- No browser claim was made by Claude; Codex retains the separate real-browser evidence.

## Closed findings

1. **P1-1 closed**: historical versions demoted by publishing are excluded; all nine genuine post-publish drafts remain; runnable version resolution is unchanged.
2. **P2-1 closed**: local and remote paths share Workflow V2 semantic detection before generic bundle fallback; materialization uses the Workflow V2 draft creator.
3. **P2-2 partially closed**: admin imports no longer inherit the personal 256-file/manifest-format boundary, and the personal SSRF/size boundary remains intact. One tag-pin regression remained, described below.
4. **P2-3 closed**: step/iteration groups are stable opaque hashes, business progress omits raw fields, and the frontend merges started/finished events.
5. **P2-4 closed**: execution tests are wired into a repository-native npm script and the E2E specification retains compatibility, entitlement, technical access, flag fallback, keyboard, member import/run and viewport journeys.
6. **P2-5 closed**: the dead duplicate Workbench branch is gone; the approved dedicated-result product decision remains intact.
7. **`ability_kind` closed**: schema and both normalizers carry the field, metadata reads have the needed columns, and case/Chart branches still return before the general Workbench.

## Blocking finding

### P2 — admin `pin_ref` tag is forced through branch-head resolution

- Location: `backend/app/services/github_import_service.py:1091-1095`, entered from `:1335-1345`.
- Trigger: a first admin import passes a tag such as `v1.0.0` through the GitHub tree URL or explicit `pin_ref`.
- Cause: the base implementation passed a truthy `pin_ref` directly to GitHub Contents/Tree APIs. The shared fetch only preserves a 40-character SHA; every other value is sent to `/git/ref/heads/{ref}`, which cannot resolve tags.
- Impact: a previously valid first admin import fails with a misleading 404, while an already imported listing can still refresh through the legacy path.
- Minimal fix: explicitly mark caller-provided `pin_ref` as already pinned and skip branch-head resolution, or fall back to the original ref after a heads miss.
- Missing proof: no `pin_ref` regression test existed.

## Non-blocking observation from Claude

The DB-backed general/review progress path read incremental rows, then read a summary whose `MAX(seq)` could include a concurrently committed row not present in the first result. Advancing `next_after_seq` to that later value would permanently skip the row in the frontend. Claude rated this P3 because it is a rare presentation race with no data or security loss, but identified the minimal fix: advance the cursor only through rows actually returned by the incremental read.

## Final verdict

`CHANGES REQUIRED`
