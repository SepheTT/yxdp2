# M1.2 fix1 backend verification

Command: `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test PYTHONPYCACHEPREFIX=/tmp/pycache-prp PYTHONPATH=$PWD/backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p "test_*.py" -v`

Focused run: 132 tests, OK (`targeted-tests.txt`). Red phase: 3 tests, 2 failures and 1 error (`red-tests.txt`).

Full run: 10330 tests in 175.207s; 91 failures, 219 errors, 63 skipped (`backend-full.txt`).

Comparison uses failure headers with multiplicity, including subtest duplicates:
- M1 baseline: 307 entries, 306 unique; current: 311 entries, 310 unique.
- Current minus M1 baseline: 5 entries; baseline minus current: 1 entries.
- Previous M1.2/M1.5 worktree run: 311 entries; current has 0 new entries and 0 resolved entries.
- Previous worktree run was 10326 tests, 91 failures, 219 errors, 63 skipped; the 4 additional tests in this run all passed.

Current failures absent from M1 baseline:
- test_a_live_self_written_receipt_verifies (unit.test_document_distillation_process_identity.ReceiptVerificationTests.test_a_live_self_written_receipt_verifies) (1x)
- test_pid_reuse_is_caught_by_the_recorded_start_time (unit.test_document_distillation_process_identity.ReceiptVerificationTests.test_pid_reuse_is_caught_by_the_recorded_start_time) (1x)
- test_receipt_written_before_the_process_started_is_rejected (unit.test_document_distillation_process_identity.ReceiptVerificationTests.test_receipt_written_before_the_process_started_is_rejected) (1x)
- test_receipt_written_by_a_fresh_subprocess_binds_to_that_process (unit.test_document_distillation_process_identity.LiveSubprocessBindingTests.test_receipt_written_by_a_fresh_subprocess_binds_to_that_process) (1x)
- test_two_worktrees_resolve_disjoint_worker_settings_and_live_receipts (integration.test_document_distillation_runtime_queue_e2e.DocumentDistillationRuntimeQueueE2ETests.test_two_worktrees_resolve_disjoint_worker_settings_and_live_receipts) (1x)

M1 baseline failure absent now:
- test_pilot_operations_pack_reports_candidate_smoke_batch_hold (unit.test_medication_order_safety_readiness_scripts.PharmacyReadinessScriptTests.test_pilot_operations_pack_reports_candidate_smoke_batch_hold) (1x)

Sandbox check: `ps -p $$ -o lstart=` returned exit 127, `zsh:1: operation not permitted: ps`. The five current-only failures above all exercise `process_started_at`/receipt verification, which invokes `ps` in `backend/app/services/document_distillation_process_identity.py:70`; the same five failures already occur in the previous worktree run.
