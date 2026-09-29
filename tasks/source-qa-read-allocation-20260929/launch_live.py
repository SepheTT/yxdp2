"""Build stdin payload locally. One bounded execution; no remote file writes."""
import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path
p=Path(__file__).parent
preflight='--preflight' in sys.argv
q1=json.loads(Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/source-qa-lookup-diagnosis-20260929/q1-frozen-original.json').read_text())['turns'][0]['dispatch_context_json']
old_script=Path('/Users/ryan/.codex/worktrees/source-qa-figure-text-20260929/yxdp2/tasks/source-qa-lexical-perf-fix-20260929/rollout/04-gateway-live.py').read_text()
turn_ids=ast.literal_eval(ast.parse(old_script).body[0].value)
modules={name:Path('backend',name.replace('.','/')+'.py').read_text() for name in (
    'app.services.source_qa_model_view','app.services.source_qa_contract','app.services.source_qa_service')}
data={'q1':q1,'turn_ids':turn_ids,'modules':modules,'preflight_only':preflight,'remaining_only':True,
      'baseline_service':subprocess.check_output(['git','show','3e6a8d126:backend/app/services/source_qa_service.py'],text=True)}
script='INPUT='+repr(data)+'\n'+(p/'live_measure.py').read_text()
compile(script,'diagnostic','exec')
if not preflight:
    with (p/'remaining-started.json').open('x') as f:
        json.dump({'script_sha256':hashlib.sha256(script.encode()).hexdigest(),
            'module_sha256':{n:hashlib.sha256(s.encode()).hexdigest() for n,s in modules.items()},
            'limits':{'lookup':3,'initial':20},'turn_ids':turn_ids},f,indent=2)
name='preflight' if preflight else 'remaining-results'
with (p/(name+'.jsonl')).open('w') as out,(p/(name+'.stderr')).open('w') as err:
    result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','-i','/Users/ryan/Downloads/id_rsa',
        '-p','22322','root@123.182.124.194','docker','exec','-i','medai-os-prod-backend-1','python','-B','-'],
        input=script,text=True,stdout=out,stderr=err)
print('exit',result.returncode)
sys.exit(result.returncode)
