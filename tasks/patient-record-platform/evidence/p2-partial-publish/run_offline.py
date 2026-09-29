"""Use the existing offline_tests.py guards; refuse pools before worker creation."""
from pathlib import Path
import runpy
import sys
import psycopg_pool

def no_pool(*args, **kwargs):
    raise RuntimeError('offline test forbids database pool creation')
psycopg_pool.ConnectionPool.open = no_pool
psycopg_pool.ConnectionPool._open = no_pool
root = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(root / 'scripts'))
if len(sys.argv) == 1:
    modules = Path(__file__).with_name('backend-modules.txt').read_text().splitlines()
    sys.argv.extend(name.replace('/', '.').replace('.py:', '.').removesuffix('.py') for name in modules)
runpy.run_path(str(Path(__file__).parent.parent / 'p2-sourceqa-trial/offline_tests.py'), run_name='__main__')
