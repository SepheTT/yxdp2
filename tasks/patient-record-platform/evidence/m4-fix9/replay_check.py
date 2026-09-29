#!/usr/bin/env python3
"""Offline evidence replay. No network, database, .env, or model fallback."""
import argparse
import collections
import gzip
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[4]
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output-dir',type=Path,required=True)
parser.add_argument('--inputs',type=Path,default=Path.home()/'.yxdp2/prp-gold/replay-r17')
parser.add_argument('--revision',help='Read these four historical modules with git show; no checkout')
parser.add_argument('--worker-boundary',action='store_true',help='Also serialize work when using historical replay')
args=parser.parse_args()
os.environ['YXDP2_TEST_MODE']='1'
sys.path.insert(0,str(ROOT/'backend'))
def guard(event,values):
    if event=='open' and isinstance(values[0],(str,bytes)) and Path(os.fsdecode(values[0])).name=='.env':
        raise RuntimeError('ENV_READ_BLOCKED')
    if event in {'socket.connect','socket.getaddrinfo'}:raise RuntimeError('NETWORK_BLOCKED')
sys.addaudithook(guard)
modules=['patient_record_fact_layout','patient_record_fact_text_rules','patient_record_facts','patient_record_facts_replay']
for name in modules:
    module=importlib.import_module('app.services.'+name)
    if args.revision:
        path='backend/app/services/'+name+'.py'
        source=subprocess.check_output(['git','show',args.revision+':'+path],cwd=ROOT,text=True)
        exec(compile(source,path,'exec'),module.__dict__)
from app.services import patient_record_facts as facts
from app.services.patient_record_facts_replay import replay
if args.worker_boundary:
    advance=facts.advance
    def persisted(work,*pos,**kw):return advance(json.loads(facts.encode(work)),*pos,**kw)
    facts.advance=persisted
args.output_dir.mkdir(parents=True,exist_ok=False)
manifest={'ruleset':facts.RULESET,'revision':args.revision,'worker_boundary':args.worker_boundary,'samples':{}}
for sample in ('s1','s2','s3'):
    snapshot=args.inputs/f'{sample}.snapshot.json';recording=args.inputs/f'{sample}.calls.jsonl'
    result=replay(json.loads(snapshot.read_text()),recording)
    for suffix,value in [('',result['facts']),('.replay',result['stats']),('.results',result['results'])]:
        raw=(facts.encode(value)+'\n').encode()
        (args.output_dir/f'{sample}{suffix}.json.gz').write_bytes(gzip.compress(raw,mtime=0))
    manifest['samples'][sample]={'fact_count':len(result['facts']),
        'matched_calls':result['stats']['matched_calls'],'missing_request_count':result['stats']['missing_request_count'],
        'snapshot_sha256':hashlib.sha256(snapshot.read_bytes()).hexdigest(),
        'recording_sha256':hashlib.sha256(recording.read_bytes()).hexdigest(),
        'facts_sha256':hashlib.sha256(facts.encode(result['facts']).encode()).hexdigest()}
    print(sample,manifest['samples'][sample]['fact_count'],result['stats']['missing_request_count'],flush=True)
(args.output_dir/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
