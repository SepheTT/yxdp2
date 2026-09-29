"""Replay the frozen 114-module plus offline_tests.py list under the offline guard."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time


root = Path(__file__).resolve().parents[5]
out = Path(__file__).resolve().parent
partial = root / 'tasks/patient-record-platform/evidence/p2-partial-publish'
paths = (partial / 'fix5/all-modules.txt').read_text().splitlines()
if len(paths) != 114 or len(set(paths)) != 114:
    raise RuntimeError('frozen module list changed')
items = [(path, ['-m', 'unittest', path.removesuffix('.py').replace('/', '.')]) for path in paths]
items.append(('offline_tests.py', ['tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py']))
(out / 'logs').mkdir(exist_ok=True)
(out / 'results').mkdir(exist_ok=True)
results = []
for index, (path, args) in enumerate(items, 1):
    name = Path(path).stem
    result_path = out / 'results' / f'{name}.json'
    env = dict(os.environ, PYTHONPYCACHEPREFIX='/tmp/pycache-prp-sourceqa-fix1',
               PYTHONPATH=f"{partial / 'fix3/guard'}:{root / 'backend'}:{root / 'scripts'}",
               FIX3_RESULT=str(result_path), YXDP2_TEST_MODE='1', LLM_MOCK_MODE='true',
               MODEL_REGISTRY_ENABLED='false')
    started = time.monotonic()
    with (out / 'logs' / f'{name}.log').open('w') as log:
        try:
            code = subprocess.run([sys.executable, *args], cwd=root, env=env, stdout=log,
                                  stderr=subprocess.STDOUT, timeout=90).returncode
        except subprocess.TimeoutExpired:
            code = 'timeout'
    record = {'path': path, 'exit_code': code, 'seconds': round(time.monotonic() - started, 2)}
    if result_path.exists():
        record.update(json.loads(result_path.read_text()))
    results.append(record)
    print(f'{index}/{len(items)} {name} run={record.get("run")} exit={code}', flush=True)
(out / 'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2) + '\n')
totals = {key: sum(len(row[key]) if key in {'failures', 'errors', 'skipped'} else row.get(key, 0)
                   for row in results)
          for key in ('run', 'passed', 'failures', 'errors', 'skipped')}
(out / 'summary.json').write_text(json.dumps(totals, ensure_ascii=False, indent=2) + '\n')
baseline = json.loads((out.parent / 'results.json').read_text())
def identities(rows, key):
    return sorted((row['path'], item[0]) for row in rows for item in row.get(key, []))
comparison = {key: identities(results, key) == identities(baseline, key)
              for key in ('failures', 'errors', 'skipped')}
(out / 'baseline-comparison.json').write_text(json.dumps(comparison, ensure_ascii=False, indent=2) + '\n')
print(totals, comparison, flush=True)
