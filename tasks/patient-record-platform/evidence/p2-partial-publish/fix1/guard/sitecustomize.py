"""Offline-only process guard, loaded before unittest imports."""
import builtins
import json
import os
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[6] / "scripts"))
builtins._yxdp2_test_bootstrap_done = True
builtins._yxdp2_test_mode = True
os.environ["YXDP2_TEST_MODE"] = "1"
os.environ["LLM_MOCK_MODE"] = "true"
os.environ["YXDP2_MODEL_REFERENCE_PG_TEST"] = "0"

def guard(event, args):
    if event in {"socket.connect", "socket.bind", "socket.getaddrinfo", "subprocess.Popen", "os.system"}:
        raise unittest.SkipTest("offline restriction: " + event)
    if event == "open" and isinstance(args[0], (str, bytes, Path)):
        path = os.fsdecode(args[0])
        if Path(path).name == ".env" or "prp-phase2-gold" in path:
            raise RuntimeError("offline forbidden private input")
sys.addaudithook(guard)
import psycopg
import psycopg_pool
def no_db(*args, **kwargs):
    raise unittest.SkipTest("offline restriction: database connection/pool")
psycopg.connect = no_db
psycopg.Connection.connect = no_db
psycopg_pool.ConnectionPool.open = no_db
psycopg_pool.ConnectionPool._open = no_db
success_original = unittest.TextTestResult.addSuccess
def success(self, test):
    self.fix1_passed = getattr(self, "fix1_passed", 0) + 1
    success_original(self, test)
unittest.TextTestResult.addSuccess = success
original = unittest.TextTestResult.stopTestRun
def stop(self):
    original(self)
    target = os.environ.get("FIX1_RESULT")
    if target:
        Path(target).write_text(json.dumps({
            "run": self.testsRun,
            "passed": getattr(self, "fix1_passed", 0),
            "failures": [(str(t), s) for t,s in self.failures],
            "errors": [(str(t), s) for t,s in self.errors],
            "skipped": [(str(t), s) for t,s in self.skipped],
            "expected_failures": len(self.expectedFailures),
            "unexpected_successes": len(self.unexpectedSuccesses),
        }, ensure_ascii=False, indent=2))
unittest.TextTestResult.stopTestRun = stop
