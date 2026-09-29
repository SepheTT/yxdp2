"""Compare terminal unittest failure identities, excluding incidental application ERROR logs."""
import json
import re
from pathlib import Path
root=Path(__file__).resolve().parent
baseline=root.parent/'baseline/backend-failing-before-M1.txt'
full=root/'backend-full-final.txt'

def failures(path):
    return {re.sub(r'\btests\.', '', line).strip() for line in path.read_text().splitlines()
            if re.match(r'^(?:FAIL|ERROR): .*\([^)]*\)',line)}
base,current=failures(baseline),failures(full)
text=full.read_text()
result={'baseline':str(baseline.relative_to(root.parents[3])),
        'baseline_failure_entries':len(base),'current_failure_entries':len(current),
        'new_failures':sorted(current-base),'resolved_baseline_failures':sorted(base-current),
        'summary':re.findall(r'^(?:Ran \d+ tests in .+|FAILED \(.+\)|OK(?: \(.+\))?)$',text,re.M)}
(root/'full-comparison.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps(result,ensure_ascii=False,indent=2))
