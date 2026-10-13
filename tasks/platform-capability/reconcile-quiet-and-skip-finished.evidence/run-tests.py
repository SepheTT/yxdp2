import os,sys,json,re,unittest,time,getpass
from pathlib import Path
ROOT=Path("/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-reconquiet")
E=ROOT/"tasks/platform-capability/reconcile-quiet-and-skip-finished.evidence"
def main():
 mode=sys.argv[1]
 os.chdir(ROOT)
 os.environ["YXDP2_TEST_MODE"]="1"
 os.environ["LIBRARY_PR1_INTEGRATION"]="1"
 os.environ["SKILL_REGRESSION_SUITE_PG_INTEGRATION"]="1"
 os.environ["TEST_ISOLATION_REPORT_DIR"]=str(E/(mode+"-isolation"))
 sys.path[:0]=[str(ROOT/"backend"),str(ROOT)]
 class SafeLog:
  def __init__(self): self.file=(E/(mode+".log")).open("w")
  def write(self,t):
   t=re.sub(r"(?i)(?:postgres(?:ql)?|redis)://[^\s\"']+","[connection redacted]",t)
   t=re.sub(r"(?i)((?:key|token|secret|password|dsn)\s*[:=]\s*)[^\s,;]+",r"\1[redacted]",t)
   return self.file.write(t)
  def flush(self):self.file.flush()
 log=SafeLog();sys.stdout=sys.stderr=log
 from tests.support import test_env
 if not os.environ.get("RECONQUIET_NAMED_TEST_DB"):
  from urllib.parse import urlsplit,urlunsplit
  import subprocess
  parts=urlsplit(os.environ["PG_"+"DSN"])
  os.environ["TEST_PG_"+"DSN"]=urlunsplit(parts._replace(path="/reconquiet_"+mode+"_20261013_test"))
  os.environ["RECONQUIET_NAMED_TEST_DB"]="1"
  log.flush();sys.stdout=sys.__stdout__;sys.stderr=sys.__stderr__
  return subprocess.call([sys.executable,__file__,*sys.argv[1:]])
 if mode in ('baseline','pg'):
  modules=['tests.unit.test_reconcile_lost_runtime_runs_pg','tests.unit.test_reconcile_stale_runtime_runs_pg']
  if mode=='pg':modules+=['tests.unit.test_reconcile_quiet_and_skip_finished_pg']
 elif mode=='debug':modules=sys.argv[2:]
 elif mode=='unit':modules=json.loads((E/'unit-modules.json').read_text())
 else:
  manifest=json.loads((ROOT/'scripts/acceptance/offline_manifest.json').read_text());modules=[m for g in manifest.values() for m in g]
 start=time.monotonic();suite=unittest.defaultTestLoader.loadTestsFromNames(modules)
 result=unittest.TextTestRunner(verbosity=2).run(suite)
 summary=dict(mode=mode,modules=len(modules),executed=result.testsRun,failures=len(result.failures),errors=len(result.errors),skipped=len(result.skipped),seconds=round(time.monotonic()-start,3),success=result.wasSuccessful() and not result.skipped)
 if mode=='acceptance':summary['groups']=len(manifest)
 (E/(mode+'-summary.json')).write_text(json.dumps(summary,indent=2)+'\n')
 log.flush();sys.stdout=sys.__stdout__;sys.stderr=sys.__stderr__;print(json.dumps(summary));return 0 if summary['success'] else 1
if __name__=='__main__':sys.exit(main())
