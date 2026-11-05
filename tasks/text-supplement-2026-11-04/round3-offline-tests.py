"""Use repository isolation defaults, with PostgreSQL completely denied.
No DB initialization, DSN alias, or application port access is permitted.
"""

import importlib.util
import os
from pathlib import Path
import sys
import unittest

root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root / "backend"), str(root), str(root / "backend/tests/support")]
p = root / "backend/tests/support/test_env.py"
# Load the bootstrap definitions without its automatic initialization.
name = "backend.tests.support.test_env"
import types

module = types.ModuleType(name)
module.__file__ = str(p)
sys.modules[name] = module
code = p.read_text()
assert code.endswith("bootstrap()\n")
exec(compile(code[: -len("bootstrap()\n")], str(p), "exec"), module.__dict__)
import psycopg


def deny(*args, **kwargs):
    raise RuntimeError("offline suite: PostgreSQL access denied")


psycopg.connect = deny
psycopg.Connection.connect = classmethod(deny)
psycopg.AsyncConnection.connect = classmethod(deny)
module._ensure_test_database = lambda _: None
from app.core import database

original_init = database.init_db
database.init_db = lambda: None
module.bootstrap()
database.init_db = original_init
if sys.argv[1:2] == ["-c"]:
    exec(compile(sys.argv[2], "<offline-python-child>", "exec"), {"__name__": "__main__"})
    sys.exit(0)
suite = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:])
result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(not result.wasSuccessful())
