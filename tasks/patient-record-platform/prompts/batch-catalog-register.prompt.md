Worktree /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planC, branch docs/batch-check-plan. I just merged the unified capability catalog branch (origin/docs/catalog-unify-plan, slices A–E) into it. On the combined code one test fails:

unit.test_runtime_capability_catalog.PolicyTests.test_all_registered_keys_are_covered_and_new_keys_fail
ValueError: uncovered catalog source keys: input_value_types input:encounter, input:list<encounter>, value:encounter

These types were added by batch slices S1/S2. Register them in the unified catalog the way catalog-unify-plan.v1.md prescribes for new code keys:
- regenerate the policy/acceptance JSON via scripts/build_runtime_capability_catalog_policy.py if that is the documented path; do not hand-edit generated files unless the plan says so;
- category "输入类型";
- plain-language four-part text for the least IT-literate pharmacist;
- correct status: encounter is used by the already accepted check_one_record template; list<encounter> / the batch composition has no real acceptance yet → trial (admin/dev only) unless the plan says otherwise. Give your reasoning.

Also confirm that the fixed batch composition (encounter_batch_workflow) passes assert_new_catalog_declarations for admin trial and for formal launch with a published child, or explain what blocks it. Add a test if missing.

Run the FULL backend suite (from backend/, TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_planc_test) and list failures that are not on origin/main. No .env, no real models, no commit. Reply in Chinese, short.
