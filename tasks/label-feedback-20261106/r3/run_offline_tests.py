"""Run pure/mocked regressions with all real database connections disabled.

Use the repository test defaults but suppress database creation/init; this is
not a substitute for the full integration suite on an authorized test database.
"""
import builtins
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ['PGOPTIONS'] = '-c default_transaction_read_only=on'
os.environ['TEST_REDIS_URL'] = 'redis://127.0.0.1:26379/15'
builtins._yxdp2_test_bootstrap_done = True
spec = importlib.util.spec_from_file_location('tests.support.test_env', ROOT / 'backend/tests/support/test_env.py')
env = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = env
sys.modules['backend.tests.support.test_env'] = env
spec.loader.exec_module(env)
builtins._yxdp2_test_bootstrap_done = False
from app.core import database
with patch.object(env, '_ensure_test_database'), patch.object(database, 'init_db'):
    env.bootstrap()

def forbidden_connection(*args, **kwargs):
    raise RuntimeError('offline validation forbids real database connections')

import psycopg
psycopg.connect = forbidden_connection
psycopg.Connection.connect = classmethod(forbidden_connection)
psycopg.AsyncConnection.connect = classmethod(forbidden_connection)
print('Offline validation: DB bootstrap disabled; all real PG connections rejected.', flush=True)
from app.services import agent_composable_delivery_service as resolver
assert Path(resolver.__file__).resolve().is_relative_to(ROOT / 'backend')
print('Code under test:', resolver.__file__, flush=True)
names = sys.argv[1:] or [
    'backend.tests.unit.test_label_title_resolution',
    'backend.tests.unit.test_composable_delivery_boundary',
    'backend.tests.unit.test_selected_copy_title',
    'backend.tests.unit.test_source_qa_whole_document',
    'backend.tests.unit.test_source_qa_whole_document_view',
    'backend.tests.unit.test_source_qa_table_positions',
    'backend.tests.unit.test_runtime_limit_delivery_edges',
]
suite = unittest.defaultTestLoader.loadTestsFromNames(names)
result = unittest.TextTestRunner(verbosity=1).run(suite)
import json
summary = dict(run=result.testsRun, failures=[t.id() for t,_ in result.failures],
    errors=[t.id() for t,_ in result.errors], skipped=len(result.skipped))
(Path(__file__).parent / 'related-offline-results.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
sys.exit(not result.wasSuccessful())
