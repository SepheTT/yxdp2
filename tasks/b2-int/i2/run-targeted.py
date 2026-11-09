"""Run only the explicit I2 regression selection, using the existing test guards."""
from pathlib import Path
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
modules = (HERE / 'targeted-modules.txt').read_text().splitlines()
env = dict(os.environ, PYTHONPATH=str(ROOT / 'backend'),
           PYTHONPYCACHEPREFIX='/tmp/yxdp2-b2-i2-pycache',
           TEST_PG_DSN='postgresql://postgres:postgres@127.0.0.1:5432/b2_i2_regression_test',
           TEST_ISOLATION_REPORT_DIR=str(HERE / 'targeted-isolation'))
for key in ('B1_BURDEN_EVIDENCE_PATH', 'B2_JUNCTION1_EVIDENCE'):
    env.pop(key, None)
started = time.monotonic()
with (HERE / 'targeted-tests.log').open('w') as log:
    result = subprocess.run([sys.executable, '-m', 'unittest', *modules, '-v'],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
log = (HERE / 'targeted-tests.log').read_text()
receipt = dict(exit_code=result.returncode, elapsed_seconds=time.monotonic() - started,
               selections=modules, test_count=re.findall(r'^Ran (\d+) tests? in ', log, re.M),
               log_sha256=hashlib.sha256(log.encode()).hexdigest())
(HERE / 'targeted-receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
print(json.dumps(receipt))
raise SystemExit(result.returncode)
