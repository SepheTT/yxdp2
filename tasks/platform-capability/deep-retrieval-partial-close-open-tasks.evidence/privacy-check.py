import json
import os
from pathlib import Path

out = Path(__file__).resolve().parent
values = {v for k, v in os.environ.items() if len(v) >= 12 and any(word in k.upper() for word in ['KEY', 'TOKEN', 'SECRET', 'PASSWORD', 'DSN', 'STUDIO_PASS'])}
files = [p for p in out.rglob('*') if p.is_file() and p.suffix in {'.json', '.jsonl', '.log'}]
matches = []
for p in files:
    text = p.read_text(errors='replace')
    if any(value in text for value in values):
        matches.append(str(p.relative_to(out)))
result = {'files_scanned': len(files), 'sensitive_environment_value_matches': matches,
          'method': 'Exact environment sensitive-value strings of length >=12; neither names nor values emitted.'}
(out / 'privacy-check.json').write_text(json.dumps(result, indent=2))
print(json.dumps({'files_scanned': len(files), 'matching_files': len(matches)}))
raise SystemExit(bool(matches))
