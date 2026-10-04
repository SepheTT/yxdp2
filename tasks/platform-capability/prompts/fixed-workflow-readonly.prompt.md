Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-roview` (branch `feat/fixed-workflow-readonly-view`, from main). Production change authorised (user, 2026-10-05). Reply in Chinese.

Problem: opening the PPI prescription-review workflow in Skill Studio (`/skill-studio/flow/{skill_id}?format=general_workflow_v2&version_id=...`) shows only "这个流程里有当前版本无法编辑的步骤，已停止编辑以免改坏它。请联系信息中心升级后再试。" The fixed composition uses node types that the frontend editor does not know (table_prepare, table_review_result, the table iteration profile; the batch encounter composition may be similar). Fixed compositions must not be edited, but admins and authors must be able to SEE them.

Do:
- When a workflow has unknown or host-fixed node types, or is a recognised fixed composition (PPI table review, encounter batch), the editor opens in **read-only view mode**:
  - show the graph with every node, using the existing catalog projection for labels and plain descriptions;
  - unknown types are shown as read-only cards with their type label;
  - all editing controls are disabled;
  - a clear banner says 这是固定流程，只能查看，不能修改;
  - link to the run page.
- Keep the safety guarantee: no save, autosave or mutation is possible from this view. Back it with a frontend test, and confirm that the backend still rejects edits.
- Check with the existing catalog/projection code which node types are fixed-only, and do not hard-code a second list if one exists.

Tests: frontend `npx tsc --noEmit` and vitest for the read-only view; backend tests if you touch backend; the FULL backend suite only if backend changed (from `backend/`, `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`; you have network access).

No `.env`, no commit. Write the detailed report to `tasks/platform-capability/prompts/fixed-workflow-readonly.report.md`.
