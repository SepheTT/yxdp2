"""Exact unittest failure identity comparison; known sandbox failures remain visible."""
import json
import re
from pathlib import Path
OUT=Path(__file__).parent

def entries(text):
    return {line for line in text.splitlines() if re.match(r'^(ERROR|FAIL): .* \([^()]+\)',line)}

text=(OUT/'backend-full.txt').read_text()
base=entries((OUT.parent/'baseline/backend-failing-before-M1.txt').read_text())
current=entries(text)
known=('test_two_worktrees_resolve_disjoint_worker_settings_and_live_receipts',
       'test_receipt_written_by_a_fresh_subprocess_binds_to_that_process',
       'test_a_live_self_written_receipt_verifies','test_pid_reuse_is_caught_by_the_recorded_start_time',
       'test_receipt_written_before_the_process_started_is_rejected')
new=sorted(current-base)
report={'summary':re.findall(r'^Ran \d+ tests? in .*|^FAILED \(.*\)|^OK(?: \(.*\))?$',text,re.M),
        'baseline_entries':len(base),'current_entries':len(current),'new_entries':new,
        'known_ps_entries':[s for s in new if any(n in s for n in known)],
        'other_new_entries':[s for s in new if not any(n in s for n in known)],
        'absent_baseline_entries':sorted(base-current)}
(OUT/'baseline-comparison.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print(json.dumps(report,ensure_ascii=False,indent=2))
