Worktree /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planA, uncommitted C/D/E changes + fix1. I ran the FULL backend suite (from backend/: `python -m unittest discover -s tests -p 'test_*.py'`, TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_plana_test) and compared it with origin/main. 22 tests fail only on this branch; the list is in `tasks/platform-capability/prompts/catalog-CDE-fix2-failures.txt`.

Distinct errors seen:
- NameError: name 'user_id' is not defined (test_skill_authoring_external_operations revise path). This is a code bug.
- runtime_tool_unavailable:search_skill_kb when creating a skill version (test_tool_runtime_tools_plumbing). A core tool is falsely unavailable.
- runtime_adapter_unavailable:clinical_case / clinical_table_batch on package import/materialize (portable roundtrip, PPI table batch package v2, table batch smoke tests).
- workflow_node_unavailable:start_input / knowledge_retrieval, workflow_resource_unavailable:doc-1 (v1→v2 upgrade owner contract).
- external_operation_unavailable:create_ticket (external operation authoring tests).
- 'Depends' object has no attribute 'execute' (workflow V2 catalog endpoint called directly in a test).
- uncovered catalog source keys … material_templates fixture (test_patient_record_templates).
- users query failing in integration test_agent_runtime_phase5_pg; ProviderNotConfigured in an ambiguous binding test.

For each failure, find the root cause and decide, citing catalog-unify-plan.v1.md:
- (a) code bug → fix the code; or
- (b) the test encodes behaviour the confirmed plan intentionally changed → update the test, and say which plan section.

Constraints:
- Do not weaken the write gate to make tests pass.
- A capability that is live and accepted must never be reported unavailable because the gate built the catalog without the right conn, flags, resources or actor. Fix that at the source.
- Old versions must still load and run.
- Retired items: follow the plan exactly. If the plan does not clearly say that new declarations of a retired adapter (e.g. clinical_table_batch import of an existing package) must be rejected, keep accepting them and report this as an open question for the user.

Then rerun the FULL suite and diff against origin/main (I will also verify). Save the full-suite failure list to tasks/platform-capability/prompts/catalog-CDE-fix2-fullsuite.txt.

No .env, no real models, no commit. Reply in Chinese, short; list every (b) decision.
