"""Run mocked unit tests without the package's DB/Redis startup fixture.

No network, .env, subprocess services or real model calls are permitted. Tests
that actually need infrastructure fail visibly and must be rerun by Claude.
"""
import builtins
import importlib.util
import os
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch
root=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(root))
sys.path.insert(0,str(root/'backend'))
os.environ['PYTHONPATH']=str(root/'backend')
os.environ.update(YXDP2_TEST_MODE='1',LLM_MOCK_MODE='true',MODEL_REGISTRY_ENABLED='false',
    PG_DSN='postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test')
builtins._yxdp2_test_mode=True
builtins._yxdp2_test_bootstrap_done=True

def denied(*args,**kwargs):raise RuntimeError('OFFLINE_TEST_INFRASTRUCTURE_DISABLED')
patterns=sys.argv[1:] or ['test_patient_record_p2m2.py']
files=sorted({p for pattern in patterns for p in (root/'backend/tests/unit').glob(pattern)})
suite=unittest.TestSuite()
import psycopg
with patch.object(socket.socket,'connect',denied),patch.object(socket.socket,'bind',denied), \
     patch.object(psycopg.Connection,'connect',denied),patch.object(psycopg.AsyncConnection,'connect',denied), \
     patch.object(psycopg,'connect',denied):
    for path in files:
        spec=importlib.util.spec_from_file_location(path.stem,path);module=importlib.util.module_from_spec(spec)
        sys.modules[path.stem]=module
        try:
            spec.loader.exec_module(module)
            selector=os.getenv('PRP_TEST_SELECTOR')
            suite.addTests(unittest.defaultTestLoader.loadTestsFromName(selector,module) if selector else unittest.defaultTestLoader.loadTestsFromModule(module))
        except Exception as exc:
            def fail(error=exc):raise error
            suite.addTest(unittest.FunctionTestCase(fail,description=path.name+' import'))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
