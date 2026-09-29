"""Read-only control: run audit tests with working registry and HEAD registry."""
from tests.support import test_env  # noqa: F401
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
from tests.unit.test_product_capability_policy_mapping import TestProductCapabilityPolicyMapping as Case

ROOT = Path(__file__).resolve().parents[4]
path = 'frontend/src/lib/product-capability-registry.json'
head = json.loads(subprocess.check_output(['git', 'show', f'HEAD:{path}'], cwd=ROOT, text=True))
current = json.loads((ROOT / path).read_text())
results = {}
for name, registry in [('working_tree', current), ('HEAD_read_only_control', head)]:
    print(name, flush=True)
    with patch.object(Case, 'setUpClass', classmethod(lambda cls: setattr(cls, 'registry', registry))):
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Case))
    results[name] = {'run': result.testsRun, 'failures': len(result.failures), 'errors': len(result.errors)}
Path(__file__).with_name('registry-control.json').write_text(json.dumps(results, indent=2) + '\n')
