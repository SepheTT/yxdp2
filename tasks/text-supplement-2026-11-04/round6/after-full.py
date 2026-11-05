"""Run DB checks serially after the standard full suite has exited."""
from pathlib import Path
import subprocess
import sys
import time
out=Path(__file__).resolve().parent
while not (out/'backend-full.json').exists():
    time.sleep(1)
for mode in ('main','targeted'):
    subprocess.run([sys.executable,str(out/'run-checks.py'),mode],check=True)
subprocess.run([sys.executable,str(out/'collect-results.py')],check=True)
