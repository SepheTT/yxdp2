"""Compare terminal unittest identities against the frozen pre-M1 baseline."""
import json
import re
from pathlib import Path

here = Path(__file__).resolve().parent
baseline = here.parent / 'baseline/backend-failing-before-M1.txt'
current = here / 'backend-full.txt'


def failures(path):
    return {re.sub(r'\btests\.', '', line).strip()
            for line in path.read_text().splitlines()
            if re.match(r'^(?:FAIL|ERROR): .*\([^)]*\)', line)}


before, after = failures(baseline), failures(current)
text = current.read_text()
result = {
    'baseline_failure_entries': len(before),
    'current_failure_entries': len(after),
    'new_failures': sorted(after - before),
    'resolved_baseline_failures': sorted(before - after),
    'summary': re.findall(r'^(?:Ran \d+ tests in .+|FAILED \(.+\)|OK(?: \(.+\))?)$', text, re.M),
}
(here / 'baseline-comparison.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
print(json.dumps(result, ensure_ascii=False, indent=2))
