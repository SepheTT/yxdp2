"""Execute unittest without repository bootstrap's database/service side effects."""
import builtins, os, sys, runpy
from pathlib import Path
ROOT=Path(__file__).resolve().parents[4]
os.environ.update(YXDP2_TEST_MODE='1',LLM_MOCK_MODE='true',MODEL_REGISTRY_ENABLED='false',TEST_REDIS_URL='redis://127.0.0.1:16379/15',TEST_PG_DSN='postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test')
builtins._yxdp2_test_bootstrap_done=True
builtins._yxdp2_test_mode=True
sys.path.insert(0,str(ROOT/'backend'))
os.environ['PYTHONPATH']=str(ROOT/'backend')
def guard(event,args):
    if event=='open' and isinstance(args[0],(str,bytes)) and Path(os.fsdecode(args[0])).name=='.env':raise RuntimeError('ENV_READ_BLOCKED')
    if event in {'socket.connect','socket.getaddrinfo','socket.bind'}:raise OSError('OFFLINE_TASK_NETWORK_BLOCKED')
    if event=='subprocess.Popen' and any(x in str(args[1]) for x in ['redis-server','start-local-stack','stop-local-stack']):raise OSError('OFFLINE_TASK_SERVICE_BLOCKED')
sys.addaudithook(guard)
# libpq opens sockets in C, outside Python socket audit hooks. Block before it.
import psycopg, unittest
def no_database(*args,**kwargs):
    raise unittest.SkipTest('OFFLINE_TASK_DATABASE_BLOCKED: user prohibits database connections')
psycopg.connect=no_database
psycopg.Connection.connect=classmethod(no_database)
psycopg.AsyncConnection.connect=classmethod(no_database)
if '--baseline' in sys.argv:
    sys.argv.remove('--baseline')
    import subprocess
    from app.services import patient_record_facts as f
    exec(compile(subprocess.check_output(['git','show','476a5ceba:backend/app/services/patient_record_facts.py'],text=True),'baseline','exec'),f.__dict__)
sys.argv=['unittest',*sys.argv[1:]]
runpy.run_module('unittest',run_name='__main__')
