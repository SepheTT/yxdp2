"""Compare completed unittest output by exact failed test identity (stdlib only)."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
baseline = ROOT.parent / 'baseline/backend-failing-before-M1.txt'
current = ROOT / 'backend-full.txt'


def failures(path):
    return {line for line in re.findall(r'^(?:FAIL|ERROR): (.+)$', path.read_text(), re.M) if ' (' in line}


known_ps_names = {
    'test_a_live_self_written_receipt_verifies',
    'test_pid_reuse_is_caught_by_the_recorded_start_time',
    'test_receipt_written_before_the_process_started_is_rejected',
    'test_receipt_written_by_a_fresh_subprocess_binds_to_that_process',
    'test_two_worktrees_resolve_disjoint_worker_settings_and_live_receipts',
}
a, b = failures(baseline), failures(current)
added = b - a
known = {item for item in added if item.split(' ', 1)[0] in known_ps_names}
source = current.read_text()
summary = re.findall(r'^Ran \d+ tests in .+$|^FAILED \(.+\)$|^OK(?: \(.+\))?$', source, re.M)
if len(summary) < 2:
    raise SystemExit('Full suite is not complete')
result = {
    'summary': summary,
    'baseline_unique_failed_test_ids': len(a),
    'current_unique_failed_test_ids': len(b),
    'added_vs_baseline': sorted(added),
    'known_ps_sandbox_failures': sorted(known),
    'unexpected_added_failures': sorted(added - known),
    'absent_vs_baseline': sorted(a - b),
    'interpretation': 'Unique failure IDs differ from unittest counts when subtests share an ID.',
}
(ROOT / 'baseline-comparison.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
print(json.dumps(result, ensure_ascii=False, indent=2))
