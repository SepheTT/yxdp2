"""Run the final suites serially after live-trial resource cleanup."""
from pathlib import Path
import subprocess,time,sys
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
for _ in range(3600):
    if (HERE/'live-cleanup.json').exists() and not (ROOT/'.private-local-rules').exists():break
    time.sleep(1)
else:sys.exit(2)
# The live process exits immediately after cleanup; no test body overlaps it.
time.sleep(2)
for mode in ('platform-final','legacy'):
    result=subprocess.run([sys.executable,str(HERE/'run_offline.py'),mode],cwd=ROOT)
    if result.returncode:sys.exit(result.returncode)
