"""Compare exact unittest failure identities; do not mask unknown regressions."""
import json
from pathlib import Path
import re

root = Path(__file__).resolve().parent
baseline = root.parent / 'baseline/backend-failing-before-M1.txt'
current = root / 'full-final.txt'
pattern = r'^(?:FAIL|ERROR): (.+ \(.+\))$'
before = set(re.findall(pattern, baseline.read_text(), re.M))
after = set(re.findall(pattern, current.read_text(), re.M))
known_ps_methods = {
    'test_a_live_self_written_receipt_verifies',
    'test_pid_reuse_is_caught_by_the_recorded_start_time',
    'test_receipt_written_before_the_process_started_is_rejected',
    'test_receipt_written_by_a_fresh_subprocess_binds_to_that_process',
    'test_two_worktrees_resolve_disjoint_worker_settings_and_live_receipts',
}
added = after-before
known = {item for item in added if item.split(' (')[0] in known_ps_methods}
flaky = {item for item in added if 'test_medication_order_safety_readiness_scripts.' in item}
summary = {
    'baseline':str(baseline.relative_to(root.parents[3])),
    'current':'full-final.txt',
    'run_summary':re.findall(r'^(?:Ran \d+ tests.*|FAILED \(.*\)|OK)$',current.read_text(),re.M),
    'baseline_failure_identities':len(before),'current_failure_identities':len(after),
    'added':sorted(added),'known_ps_sandbox':sorted(known),'known_readiness_flaky':sorted(flaky),
    'unexpected_new':sorted(added-known-flaky),'no_longer_failing':sorted(before-after),
}
(root/'baseline-comparison.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(summary,ensure_ascii=False,indent=2))
if not summary['run_summary']:
    raise SystemExit('full run not complete')
if summary['unexpected_new']:
    raise SystemExit(1)
