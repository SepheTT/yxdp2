"""Repeat fix1's requested offline modules, storing each result in fix2."""
import os
from pathlib import Path
import subprocess


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
FIX1 = HERE.parent / "fix1"
PYTHON = "/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python"
MODULES = (FIX1 / "modules.txt").read_text().splitlines()

for module in [*MODULES, "offline_tests"]:
    env = {**os.environ,
           "PYTHONPYCACHEPREFIX": "/tmp/pycache-prp-fix2",
           "PYTHONPATH": f"{FIX1 / 'guard'}:{ROOT / 'backend'}",
           "FIX1_RESULT": str(HERE / f"{module}.json")}
    command = ([PYTHON, "-m", "unittest", f"backend.tests.unit.{module}"]
               if module != "offline_tests" else
               [PYTHON, str(FIX1.parent.parent / "p2-sourceqa-trial/offline_tests.py")])
    with (HERE / f"{module}.log").open("w") as log:
        result = subprocess.run(command, cwd=ROOT, env=env, stdout=log,
                                stderr=subprocess.STDOUT)
    print(module, result.returncode, flush=True)

with (HERE / "PartialPublication.log").open("w") as log:
    result = subprocess.run(["node", "--import", "tsx",
                             "src/components/chat/PartialPublication.test.tsx"],
                            cwd=ROOT / "frontend", stdout=log,
                            stderr=subprocess.STDOUT)
print("PartialPublication", result.returncode, flush=True)
