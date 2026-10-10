"""Recover code-only metrics for the one completed run; never starts a run."""
import importlib.util,json,sys,time,traceback
from pathlib import Path
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[2];sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
spec=importlib.util.spec_from_file_location('runner',HERE/'run_real_s4.py');runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
rid=json.loads((HERE/'real-identity.json').read_text())['run_id']
evidence=runner.capture(rid);parent=next(r for r in evidence['runs'] if r['run_id']==rid)
source=(HERE/'run_real_s4.py').read_text()
a=source.index("    report=obj(parent['output_object_json'])");b=source.index('\n\ndef main():',a)
body=source[a:b]
body='\n'.join(line for line in body.splitlines() if not line.startswith('    with open((PRIVATE/') and not line.startswith('    private_dump('))
namespace=dict(runner.__dict__,parent=parent,evidence=evidence,started=time.monotonic()-parent['duration_ms']/1000,run_id=rid,errors=[])
exec('def recover(label,version_id):\n'+body,namespace)
try:
 summary=namespace['recover']('s4','98ba2c3f-2f8b-4675-affc-cd0fd7359442')
 summary['timing_origin']='persisted duration_ms; client wall clock unavailable'
 summary['wall_seconds']=None
 summary['persisted_duration_ms']=parent['duration_ms']
 summary['persisted_seconds']=parent['duration_ms']/1000
 (HERE/'real-summary.json').write_text(json.dumps(dict(s4=summary),ensure_ascii=False,indent=2))
 print('summary_recovered')
except Exception as exc:
 print('summary_error',type(exc).__name__,[(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(exc.__traceback__)])
 if isinstance(exc,KeyError) and exc.args[0] in ['completion_tokens','prompt_tokens','profile','object_id_hash','status','execution_state','actually_sent','data']:print('missing_field',exc.args[0])
 raise SystemExit(1)
