import builtins, os, sys, unittest, json
from pathlib import Path
builtins._yxdp2_test_bootstrap_done = True
builtins._yxdp2_test_mode = True
os.environ['YXDP2_TEST_MODE']='1'
os.environ['LLM_MOCK_MODE']='true'
os.environ['MODEL_REGISTRY_ENABLED']='false'
def guard(event, args):
    if event in {'socket.connect','socket.bind','subprocess.Popen','os.system'}:
        raise RuntimeError('FIX3_OFFLINE_BLOCKED: '+event)
    if event == 'open' and isinstance(args[0], (str, bytes, Path)):
        path=str(args[0])
        if Path(path).name == '.env' or 'prp-phase2-gold' in path or '/gold/' in path or '/golden/' in path:
            raise RuntimeError('FIX3_OFFLINE_BLOCKED: private input')
sys.addaudithook(guard)
import psycopg
def no_db(*a, **kw):
    raise RuntimeError('FIX3_OFFLINE_BLOCKED: database connection')
psycopg.connect=no_db
psycopg.Connection.connect=no_db
psycopg.AsyncConnection.connect=no_db
class Result(unittest.TextTestResult):
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw)
        self.passed=0
    def addSuccess(self,test):
        self.passed+=1
        super().addSuccess(test)
    def stopTestRun(self):
        super().stopTestRun()
        if os.environ.get('FIX3_RESULT'):
            Path(os.environ['FIX3_RESULT']).write_text(json.dumps(dict(run=self.testsRun,passed=self.passed,failures=[(str(t),s) for t,s in self.failures],errors=[(str(t),s) for t,s in self.errors],skipped=[(str(t),s) for t,s in self.skipped],expected_failures=len(self.expectedFailures),unexpected_successes=len(self.unexpectedSuccesses)),ensure_ascii=False,indent=2))
unittest.TextTestRunner.resultclass=Result
