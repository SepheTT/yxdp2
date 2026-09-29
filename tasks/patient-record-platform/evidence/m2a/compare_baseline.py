"""Compare unittest failure identities, preserving subtest distinctions."""
import json
from pathlib import Path
import re

OUT = Path(__file__).parent
BASELINE = OUT.parent / 'baseline/backend-failing-before-M1.txt'


def failures(text):
    return {line for line in text.splitlines()
            if re.match(r'^(ERROR|FAIL): .* \([^()]+\)', line)}


def main():
    text = (OUT / 'backend-full.txt').read_text()
    baseline = failures(BASELINE.read_text())
    current = failures(text)
    summary = re.findall(r'^Ran \d+ tests? in .*|^FAILED \(.*\)|^OK(?: \(.*\))?$', text, re.M)
    report = {'run_summary': summary, 'baseline_failure_entries': len(baseline),
              'current_failure_entries': len(current), 'new_entries': sorted(current-baseline),
              'absent_baseline_entries': sorted(baseline-current)}
    (OUT / 'baseline-comparison.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != 'absent_baseline_entries'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
