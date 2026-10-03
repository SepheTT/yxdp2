Continue in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planA` (branch `docs/catalog-unify-plan`; slices A+B are committed). Implement **slices C, D and E** of `tasks/platform-capability/catalog-unify-plan.v1.md`. The user confirmed the plan; production changes are authorised for these slices.

Binding decisions are in the decisions doc (N supplement). In particular, N-7 applies **only to kinds that have a template**. Today only "检查一份病历" (`check_one_record`) has one. Members:
- cannot select trial templates or blocks;
- still create other kinds (non-encounter skills, workflows) exactly as now.

Do not block ordinary member creation of kinds without templates.

- **C.** Authoring and new-declaration validation share the same catalog: model context, candidate/Apply and direct version save reject unknown, retired or unavailable bindings the same way, while keeping the existing authority/shape/live-resolver checks. Runtime is unchanged.
- **D.** API and the existing capability page show the unified v2 entries:
  - seven categories, plain-language text, status;
  - existing node/operation/resource views become slices of the same result;
  - TS types in `frontend/src/lib/api.ts`;
  - old clinical pages get a clear "历史能力" marker instead of being presented as current platform capabilities;
  - no navigation/IA redesign.
- **E.** Regression record: full source coverage, zero retired or unwired recommendations, plus a short regression report under `tasks/platform-capability/acceptance/` (no real model runs).

Tests:
- From `backend/`: `-p 'test_*catalog*.py'`, `-p 'test_general_authoring*.py'`, `-p 'test_skill_service*.py'`, `-p 'test_local_skill_package*.py'` and `-p 'test_patient_record_material*.py'`, with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_plana_test`.
- Frontend: `npx tsc --noEmit -p .` and the relevant existing frontend tests.

Report anything that is not pre-existing on main. No `.env`, no real models, no main-DB writes, no commit, no other worktrees. Write the report to `tasks/platform-capability/prompts/catalog-impl-CDE.report.md`; final reply in Chinese.
