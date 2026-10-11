import fcntl,json,os,subprocess,sys,time
from pathlib import Path
out=Path(__file__).resolve().parent;root=out.parents[2]
print('WAIT shared test lock',flush=True)
with open('/tmp/yxdp2-test-all.lock','w') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX)
 print('ACQUIRED shared test lock',flush=True)
 previous=json.loads((out/'offline-summary-retry.json').read_text())
 assert previous['database_deleted'] and all(r['exit_code']==0 for r in previous['results']), 'final related tests must pass before real calls'
 (out/'final-related-offline-summary.json').write_text(json.dumps(previous,indent=2))
 env=dict(os.environ);env['PASTEQA_SHARED_LOCK_FD']=str(lock.fileno())
 stages=[('final-live',[sys.executable,str(out/'run-live.py'),'final']),('score',[sys.executable,str(out/'score-live.py')]),('final-platform',[sys.executable,str(out/'run-offline.py'),'acceptance'])]
 results=[]
 for label,cmd in stages:
  if label=='final-platform':
   summary=json.loads((out/'live-summary.json').read_text())
   if summary['phase_correct']['final']!=6:
    results.append({'stage':label,'not_started':'final live questions not all correct'});break
  print('START',label,flush=True);begin=time.monotonic()
  with (out/(label+'-sequence.log')).open('w') as log:
   code=subprocess.run(cmd,cwd=root,env=env,pass_fds=(lock.fileno(),),stdout=log,stderr=subprocess.STDOUT).returncode
  results.append({'stage':label,'exit_code':code,'seconds':round(time.monotonic()-begin,3)})
  (out/'final-sequence-summary.json').write_text(json.dumps(results,indent=2))
  print('DONE',results[-1],flush=True)
  if code and label!='final-platform':break
 (out/'final-sequence-summary.json').write_text(json.dumps(results,indent=2))
