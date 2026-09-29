"""Run the frozen fix5 module list under the existing fix3 offline guard."""
from pathlib import Path
import json
import os
import subprocess
import sys
import time

root = Path(__file__).resolve().parents[4]
out = Path(__file__).resolve().parent
partial = root / 'tasks/patient-record-platform/evidence/p2-partial-publish'
paths = (partial / 'fix5/all-modules.txt').read_text().splitlines()
if len(paths) != 114 or len(set(paths)) != 114:
    raise RuntimeError('fix5 module list changed')
(out / 'all-modules.txt').write_text('\n'.join(paths) + '\n')
(out / 'logs').mkdir(exist_ok=True)
(out / 'results').mkdir(exist_ok=True)
items = [(path, ['-m', 'unittest', path.removesuffix('.py').replace('/', '.')]) for path in paths]
items.append(('offline_tests.py', ['tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py']))
summary = json.loads((out / 'results.json').read_text()) if '--refresh' in sys.argv else []
selected = {name.removesuffix('.py') for name in sys.argv[2:]} if '--refresh' in sys.argv else None
for index, (path, args) in enumerate(items, 1):
    name = Path(path).stem
    if selected is not None and name not in selected:
        continue
    result_path = out / 'results' / f'{name}.json'
    result_path.unlink(missing_ok=True)
    env = dict(os.environ, PYTHONPYCACHEPREFIX='/tmp/pycache-prp-sourceqa-degrade',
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
    summary = [row for row in summary if row['path'] != path]
    summary.append(record)
    (out / 'results.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"{index}/{len(items)} {name} run={record.get('run')} pass={record.get('passed')} exit={code}", flush=True)

totals = {key: sum(len(row[key]) if key in {'failures', 'errors', 'skipped'} else row.get(key, 0)
                   for row in summary)
          for key in ('run', 'passed', 'failures', 'errors', 'skipped')}
(out / 'summary.json').write_text(json.dumps(totals, ensure_ascii=False, indent=2) + '\n')
print(totals, flush=True)
