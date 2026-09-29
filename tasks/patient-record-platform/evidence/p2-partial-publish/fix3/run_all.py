from pathlib import Path
import os, subprocess, json, time
ROOT=Path.cwd()
OUT=ROOT/'tasks/patient-record-platform/evidence/p2-partial-publish/fix3'
(OUT/'logs').mkdir(exist_ok=True)
(OUT/'results').mkdir(exist_ok=True)
paths=(OUT/'all-modules.txt').read_text().splitlines()
items=[(p, ['-m','unittest',p.removesuffix('.py').replace('/','.')]) for p in paths]
items.append(('offline_tests.py',['tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py']))
summary=[]
for index,(path,args) in enumerate(items):
    name=Path(path).stem
    env=dict(os.environ, PYTHONPYCACHEPREFIX='/tmp/pycache-prp', PYTHONPATH=str(OUT/'guard')+':'+str(ROOT/'backend'), FIX3_RESULT=str(OUT/'results'/f'{name}.json'), YXDP2_TEST_MODE='1', LLM_MOCK_MODE='true')
    started=time.monotonic()
    with (OUT/'logs'/f'{name}.log').open('w') as log:
        try:
            result=subprocess.run(['/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python',*args],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=90)
            code=result.returncode
        except subprocess.TimeoutExpired: code='timeout'
    entry=dict(path=path,exit_code=code,seconds=round(time.monotonic()-started,2))
    result_path=OUT/'results'/f'{name}.json'
    if result_path.exists(): entry.update(json.loads(result_path.read_text()))
    summary.append(entry)
    (OUT/'results.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print(f"{index+1}/{len(items)} {name}: run={entry.get('run')} pass={entry.get('passed')} exit={code}",flush=True)
