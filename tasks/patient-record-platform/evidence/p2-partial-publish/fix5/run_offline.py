"""Run fix3 affected modules, all patient modules, and the Source QA offline runner."""
from pathlib import Path
import json
import os
import subprocess
import time

root = Path(__file__).resolve().parents[5]
out = Path(__file__).resolve().parent
fix3 = out.parent / 'fix3'
python = '/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python'
paths = set((fix3 / 'affected-modules.txt').read_text().splitlines())
paths.update(str(path.relative_to(root)) for path in (root / 'backend/tests').rglob('test_patient_record_*.py'))
paths.add('backend/tests/unit/test_patient_record_sourceqa_enhanced_fix4.py')
paths.add('backend/tests/unit/test_partial_publication_fix5.py')
paths = sorted(paths)
(out / 'all-modules.txt').write_text('\n'.join(paths) + '\n')
(out / 'logs').mkdir(exist_ok=True)
(out / 'results').mkdir(exist_ok=True)
items = [(path, ['-m', 'unittest', path.removesuffix('.py').replace('/', '.')]) for path in paths]
items.append(('offline_tests.py', ['tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py']))
summary = []
for index, (path, args) in enumerate(items, 1):
    name = Path(path).stem
    result_path = out / 'results' / f'{name}.json'
    result_path.unlink(missing_ok=True)
    env = dict(os.environ, PYTHONPYCACHEPREFIX='/tmp/pycache-prp-fix5',
               PYTHONPATH=f"{fix3 / 'guard'}:{root / 'backend'}:{root / 'scripts'}",
               FIX3_RESULT=str(result_path), YXDP2_TEST_MODE='1', LLM_MOCK_MODE='true')
    started = time.monotonic()
    with (out / 'logs' / f'{name}.log').open('w') as log:
        try:
            code = subprocess.run([python, *args], cwd=root, env=env, stdout=log,
                                  stderr=subprocess.STDOUT, timeout=90).returncode
        except subprocess.TimeoutExpired:
            code = 'timeout'
    record = {'path': path, 'exit_code': code, 'seconds': round(time.monotonic()-started, 2)}
    if result_path.exists():
        record.update(json.loads(result_path.read_text()))
    summary.append(record)
    (out / 'results.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f'{index}/{len(items)} {name} run={record.get("run")} pass={record.get("passed")} exit={code}', flush=True)
