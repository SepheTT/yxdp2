#!/usr/bin/env python3
"""Use unchanged M4 scorer on compressed or plain replay artifacts."""
import argparse
import gzip
import importlib.util
import json
from pathlib import Path
import tempfile

ROOT=Path(__file__).resolve().parents[4]
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--baseline-dir',type=Path,required=True)
p.add_argument('--current-dir',type=Path,required=True)
p.add_argument('--output',type=Path,required=True)
p.add_argument('--publication-order',action='store_true')
a=p.parse_args()
spec=importlib.util.spec_from_file_location('regress',ROOT/'tasks/patient-record-platform/evaluation/regress_m4.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
def read(folder,name):
    path=folder/name
    return json.loads(path.read_text() if path.exists() else gzip.decompress(path.with_suffix(path.suffix+'.gz').read_bytes()))
with tempfile.TemporaryDirectory(prefix='prp-fix9-score-') as td:
    dirs={};stats={}
    for label,folder in [('baseline',a.baseline_dir),('current',a.current_dir)]:
        target=Path(td)/label;target.mkdir();dirs[label]=target
        for s in ('s1','s2','s3'):
            facts=read(folder,s+'.json')
            if a.publication_order:facts.sort(key=lambda x:(x['page_no'],x['occurrence_id']))
            (target/(s+'.json')).write_text(json.dumps(facts,ensure_ascii=False))
            if label=='current':stats[s]=read(folder,s+'.replay.json')
    result=m.compare(ROOT/'tasks/patient-record-platform/evaluation',dirs['current'],dirs['baseline'],stats)
a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
regressions=[]
for s,v in result.items():
    for dimension,metrics in v['delta'].items():
        for metric,value in metrics.items():
            if value is not None and value < -1e-10:regressions.append([s,dimension,metric,value])
print(json.dumps({'missing_requests':{s:v['missing_request_count'] for s,v in result.items()},'regressions':regressions}))
if regressions:raise SystemExit(1)
