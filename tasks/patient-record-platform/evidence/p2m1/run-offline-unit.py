"""Only mock-bound M1 unit tests; no Redis/bootstrap/DB/model/network.

The normal suite cannot start its private Redis in this sandbox. This runner
skips ONLY that fixture bootstrap and denies all socket/DB access. It is not
integration-test evidence and never reads .env.
"""
import builtins
import importlib.util
import os
from pathlib import Path
import socket
import unittest
from unittest.mock import patch
os.environ['YXDP2_TEST_MODE']='1'
os.environ['LLM_MOCK_MODE']='true'
os.environ['MODEL_REGISTRY_ENABLED']='false'
os.environ['PG_DSN']=os.environ['TEST_PG_DSN']
builtins._yxdp2_test_mode=True
builtins._yxdp2_test_bootstrap_done=True

def deny(*args,**kwargs):raise AssertionError('offline unit harness: network/database forbidden')
path=Path('backend/tests/unit/test_patient_record_p2m1.py')
spec=importlib.util.spec_from_file_location('prp_offline_unit',path)
module=importlib.util.module_from_spec(spec)
with patch.object(socket.socket,'connect',deny),patch.object(socket.socket,'bind',deny),patch('psycopg.connect',deny):
    spec.loader.exec_module(module)
    suite=unittest.defaultTestLoader.loadTestsFromModule(module)
    from tests.unit.test_patient_record_search_table import SearchTableTests
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(SearchTableTests))
    from tests.unit.test_patient_record_reading import PatientRecordReadingTests
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(PatientRecordReadingTests))
    from tests.unit.test_chat import TestChatServiceUnit, TestChatSchemas, TestDataStreamFormat
    for case in (TestChatServiceUnit,TestChatSchemas,TestDataStreamFormat):
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(case))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
