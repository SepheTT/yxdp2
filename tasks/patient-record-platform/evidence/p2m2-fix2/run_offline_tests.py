"""Offline runner: disable the repository's automatic database/service bootstrap.

Run from repo root with YXDP2_TEST_MODE=1 PYTHONPATH=backend. Explicitly skips
DB-dependent tests and forbids all network connections. No .env is loaded.
"""
import builtins
import importlib
import os
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch

os.environ['YXDP2_TEST_MODE']='1'
os.environ['LLM_MOCK_MODE']='true'
os.environ['MODEL_REGISTRY_ENABLED']='false'
os.environ['STORAGE_ROOT']='/tmp/prp-fix2-offline/storage'
os.environ['EXTERNAL_ARTIFACT_ROOT']='/tmp/prp-fix2-offline/artifacts'
os.environ['SKILL_ASSET_REPO_ROOT']='/tmp/prp-fix2-offline/skills'
builtins._yxdp2_test_mode=True
builtins._yxdp2_test_bootstrap_done=True

def deny(*args,**kwargs):raise AssertionError('FIX2_OFFLINE_EXTERNAL_IO_FORBIDDEN')

# Patch before importing tests: the normal bootstrap creates a test database.
import psycopg
import subprocess
patches=[patch.object(socket.socket,'connect',deny),patch.object(socket.socket,'connect_ex',deny),
         patch.object(psycopg,'connect',deny),patch.object(psycopg.Connection,'connect',deny),
         patch.object(psycopg.AsyncConnection,'connect',deny)]
for p in patches:p.start()

names=sys.argv[1:] or ['test_patient_record_p2m2','test_patient_record_p2m2_fix1','test_patient_record_p2m2_fix2','test_patient_record_p2m1']
if names==['--patient-module']:
    names=[p.stem for p in sorted(Path('backend/tests/unit').glob('test_patient_record*.py'))]
suite=unittest.TestSuite()
for name in names:
    mod=importlib.import_module('tests.unit.'+name)
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(mod))

def cases(s):
    for t in s:
        if isinstance(t,unittest.TestSuite):yield from cases(t)
        else:yield t

# Every PostgreSQL integration class inherits one of these fixtures.
for t in cases(suite):
    cls=type(t)
    db=any(c.__name__ in {'PatientRecordApiTests','PatientRecordAuditTests',
        'PatientRecordDocumentOwnershipTests','CoverageBackfillTests'} for c in cls.__mro__)
    # Detect additional direct database fixtures, without executing setUpClass.
    for c in cls.__mro__:
        method=c.__dict__.get('setUpClass')
        fn=getattr(method,'__func__',method)
        if fn and hasattr(fn,'__code__') and {'create_engine','dsn'} & set(fn.__code__.co_names):db=True
    if db:
        cls.__unittest_skip__=True;cls.__unittest_skip_why__='User forbids database connections; Claude must run integration tests'
result=unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(not result.wasSuccessful())
