"""Explicit offline runner: bypass test package's service-starting bootstrap."""
import builtins
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
os.environ['YXDP2_TEST_MODE'] = '1'
os.environ['LLM_MOCK_MODE'] = 'true'
builtins._yxdp2_test_bootstrap_done = True
builtins._yxdp2_test_mode = True

def guard(event, args):
    if event in {'socket.connect', 'socket.bind', 'subprocess.Popen', 'os.system'}:
        raise RuntimeError('offline test forbids external effects: ' + event)
    if event == 'open' and isinstance(args[0], (str, bytes, Path)):
        path = str(args[0])
        if Path(path).name == '.env' or 'prp-phase2-gold' in path:
            raise RuntimeError('offline test forbids private input')

sys.addaudithook(guard)
import psycopg
def no_db(*a, **kw):
    raise RuntimeError('offline test forbids database connections')
psycopg.connect = no_db
psycopg.Connection.connect = no_db
unittest.main(module=None, argv=[sys.argv[0], *(sys.argv[1:] or [
    'backend.tests.unit.test_patient_record_sourceqa_isolation']), '-v'])
