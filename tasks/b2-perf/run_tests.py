"""Run the bounded packet/bridge/source-reader regression suite in isolation."""
import json
from pathlib import Path
import re
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT/'backend')]
from backend.tests.support import test_env  # noqa: E402,F401

pattern = re.compile(r'test_(?:packet_|per_check_packet_|b2_fix|bound_|patient_record_(?:run_context|reading|sourceqa_snapshot_session)|his_snapshot_|authoring_runtime_bridge|common_result_exit|snapshot_manifest_linear|runtime_capability_catalog_packet_v2)')
names = ['backend.tests.unit.'+p.stem for p in sorted((ROOT/'backend/tests/unit').glob('test_*.py')) if pattern.match(p.stem)]
started = time.monotonic()
result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromNames(names))
receipt = dict(modules=names,tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),
    skipped=[dict(test=str(t),reason=r) for t,r in result.skipped],passed=result.wasSuccessful(),
    elapsed_seconds=time.monotonic()-started)
(ROOT/'tasks/b2-perf/tests-final.json').write_text(json.dumps(receipt,indent=2)+'\n')
print(json.dumps({k:v for k,v in receipt.items() if k != 'modules'}))
raise SystemExit(not result.wasSuccessful())
