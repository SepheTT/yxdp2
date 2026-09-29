from pathlib import Path
import json
import re
root=Path(__file__).resolve().parent
baseline=root.parent/'baseline/backend-failing-before-M1.txt'
current=root/'backend-final.txt'
def entries(path):
    return set(re.findall(r'^(?:FAIL|ERROR): (.+)$',path.read_text(),re.M))
before,after=entries(baseline),entries(current)
known={
    'test_a_live_self_written_receipt_verifies (unit.test_document_distillation_process_identity.ReceiptVerificationTests.test_a_live_self_written_receipt_verifies)',
    'test_pid_reuse_is_caught_by_the_recorded_start_time (unit.test_document_distillation_process_identity.ReceiptVerificationTests.test_pid_reuse_is_caught_by_the_recorded_start_time)',
    'test_receipt_written_before_the_process_started_is_rejected (unit.test_document_distillation_process_identity.ReceiptVerificationTests.test_receipt_written_before_the_process_started_is_rejected)',
    'test_receipt_written_by_a_fresh_subprocess_binds_to_that_process (unit.test_document_distillation_process_identity.LiveSubprocessBindingTests.test_receipt_written_by_a_fresh_subprocess_binds_to_that_process)',
    'test_two_worktrees_resolve_disjoint_worker_settings_and_live_receipts (integration.test_document_distillation_runtime_queue_e2e.DocumentDistillationRuntimeQueueE2ETests.test_two_worktrees_resolve_disjoint_worker_settings_and_live_receipts)',
}
log=current.read_text()
assert re.search(r'^Ran \d+ tests',log,re.M), 'full suite has not completed'
result={'baseline_failures_and_errors':len(before),'current_failures_and_errors':len(after),
        'new_functional_failures':sorted(after-before-known),'known_ps_environment_differences':sorted((after-before)&known),
        'baseline_entries_not_failing_now':sorted(before-after),
        'suite_summary':re.findall(r'^(?:Ran .+|FAILED \(.+\)|OK.*)$',log,re.M)}
(root/'baseline-comparison.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(result,ensure_ascii=False,indent=2))
raise SystemExit(bool(result['new_functional_failures']))
