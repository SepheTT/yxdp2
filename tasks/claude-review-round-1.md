# Claude strict review — round 1

Date: 2026-08-12
Scope: `codex/capability-studio-workflow-experience` against base `0caf08c4149b989ea19b0c7c2173760db37a75aa`
Mode: read-only, independent code/DB/test verification
Verdict: **CHANGES REQUIRED**

## Evidence checked by Claude

- Read the current diff, production callers and state consumers rather than relying on the development plan or Codex summary.
- Queried the current PostgreSQL data to test draft/version selection semantics.
- Ran the full backend suite in both the feature worktree and the base checkout: feature branch 8428 tests, base 8405 tests. The 85 failures and 212 errors reproduced on the base; no new full-suite failures were attributable to this branch.
- Independently ran the relevant frontend test scripts and TypeScript compilation.

## Findings

### P1-1 — old demoted versions are exposed as editable drafts

`backend/app/services/capability_library_service.py::_latest_unpublished_version_map` selected every `skill_versions.is_published = 0` row. Publishing a later version demotes the previous published version to that same value, so the projection could report an old historical version as `has_unpublished_changes`, return it as `editable_version_id`, and offer an editor URL that effectively rolls a user back. Claude's DB check found 21 of 30 published Skills with unpublished rows selected a version older than the current publish. Required fix: distinguish a genuine post-publish draft from versions demoted by publishing.

### P2-1 — local Workflow V2 detection differs from remote detection

A local package containing `workflow/definition.json` but no explicit `pack_format` was classified as the generic workflow bundle and materialized as a Skill, while the remote path inferred Workflow V2. Required fix: use one semantic Workflow V2 detector before the generic bundle fallback on both paths.

### P2-2 — shared remote fetch changed the existing admin GitHub import contract

The new shared fetch applied the member-personal 256-file cap and repository-controlled `pack_format` semantics to the established admin marketplace import. That is a behavior change outside the personal-import scope and can reject previously accepted repositories or alter their package format. Required fix: keep the pure fetch boundary but preserve the admin downloader, limits, compatibility scan and legacy format semantics.

### P2-3 — progress `group` is not step-specific and the frontend does not consume it

All workflow events were assigned the same `workflow_steps` group and the text log rendered each event independently. It therefore did not meet the planned stable opaque per-step grouping contract or reduce started/finished noise. Required fix: derive an opaque stable group from the step identity and iteration, then merge the same step's business events in the text log without exposing node IDs.

### P2-4 — regression coverage was reduced and new execution tests were not in npm scripts

The capability-center browser specification dropped several existing compatibility, install-entitlement, feature-flag and keyboard journeys. The new `RunWorkbench.dom.test.tsx` and execution-timeline tests also were not invoked by a named npm script. Required fix: restore proportionate journeys and wire the execution tests into the repository-native test commands.

### P2-5 — execution page had a dead duplicate Workbench branch

`UnifiedSkillRunPage.tsx` contained a second Workbench render below an earlier terminal-result return, making the lower branch unreachable. Claude also noted the plan's older wording about retaining the input form beside results. The latter was superseded by the user's later approved result-screen mockup and visual acceptance decision; only the unreachable duplicate is a defect in the frozen product target.

## Non-findings / baseline facts

- The route-ledger failure caused by the new untracked route is an artifact of reviewing an unstaged worktree; a temporary Git index including the new page proves the ledger itself passes. No staging was authorized.
- Existing full-suite failures are baseline failures, not regressions from this branch. Targeted current-scope tests remain the release signal for this task, while the base-vs-branch differential is retained as evidence.

## Final verdict

`CHANGES REQUIRED`
