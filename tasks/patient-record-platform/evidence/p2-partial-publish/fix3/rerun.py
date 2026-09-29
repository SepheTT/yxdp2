from pathlib import Path
import os, subprocess,json,shutil
root=Path.cwd(); out=root/'tasks/patient-record-platform/evidence/p2-partial-publish/fix3'
records=[]
for module,scripts in [('test_chat_review_delta_recovery',False),('test_composable_review_citation_recovery',False),('test_document_source_limited_explanation_service',True),('test_limited_explanation_review_pair_contract',True)]:
    for sub,suffix in [('logs','.log'),('results','.json')]:
        p=out/sub/(module+suffix); shutil.copyfile(p,p.with_name(module+'.first'+suffix))
    env=dict(os.environ,PYTHONPYCACHEPREFIX='/tmp/pycache-prp',PYTHONPATH=str(out/'guard')+':'+str(root/'backend')+(':'+str(root/'scripts') if scripts else ''),FIX3_RESULT=str(out/'results'/(module+'.json')))
    with (out/'logs'/(module+'.log')).open('w') as log:
        r=subprocess.run(['/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python','-m','unittest','backend.tests.unit.'+module],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=90)
    record=dict(path='backend/tests/unit/'+module+'.py',exit_code=r.returncode,supplemental_scripts_path=scripts,**json.loads((out/'results'/(module+'.json')).read_text()))
    records.append(record); print(module,record['run'],record['passed'],r.returncode,flush=True)
(out/'rerun-results.json').write_text(json.dumps(records,ensure_ascii=False,indent=2))
