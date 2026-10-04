Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix` (branch `fix/ppi-studio-preview`, from main 88b5c6cf2, which includes the merged PPI workflow #628). Production fix authorised. Reply in Chinese.

## Real local S6 attempt (2026-10-04) — three problems

1. **The publish endpoint returns 500 instead of a business error.** `POST /api/v1/skills/{id}/publish` → `publish_version` → `general_workflow_v2_service.assert_workflow_v2_publish_proof` → `match_workflow_v2_proof_runs` → `table_review_service.resolve_model` raises `NodeFailure('workflow_table_model_unqualified', ...)`, which is not mapped, so the client gets 500. It must be a clear 4xx business error ("路由未配置/健康检查未通过/需先完整测试").
2. **The Studio saved-version preview of the PPI workflow fails with `workflow_table_freeze_drift`.** Path: `POST /api/v1/skill-editor/{skill_id}/versions/{version_id}/preview-stream` with inputs `{file, mapping}` (a run with run_purpose studio_eval).
   - I compared the failed run's frozen marker (`general_runs.inputs_json._table_review`) with fresh values: `version_fingerprint`, `content_hash`, `sources`, `model_snapshot` and `budget` all match, but **`workflow_v2_hashes(stored compiled_dsl) != marker['hashes']`**.
   - So the freeze and `revalidate()` (`table_review_service.py:128-140`) hash different definitions. Likely the freeze uses the runtime execution definition (with frozen dependencies injected, or the preview's definition), while revalidate reads `skill_versions.compiled_dsl_json`.
   - Make both sides hash the same canonical definition, in the preview path and in the formal run path. The run must still fail when the version really changes.
3. **The publish gate needs a proof run**, and the PPI version cannot run formally until it is published. Confirm that a successful studio_eval preview of the exact version satisfies `assert_workflow_v2_publish_proof` for this table profile. If it does not, fix the proof matching for the table profile without weakening it: it must be the same version, a successful full run, and the same model/route snapshot.

Add tests that go through the real preview-stream path in mock mode with a synthetic table: preview succeeds → the proof is recognised → publish succeeds → the formal table-review start works. Also a test that a definition change still raises drift. Run the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`; you have network access) and compare against origin/main.

No `.env`, no real models, no commit. Write the detailed report to `tasks/ppi-review/prompts/ppi-studio-preview-fix.report.md`.
