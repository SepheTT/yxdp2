"""Offline publication replay and per-question evidence report."""
import builtins
from collections import Counter
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[5]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
os.environ['YXDP2_TEST_MODE']='1'
os.environ['LLM_MOCK_MODE']='true'
builtins._yxdp2_test_bootstrap_done=True
builtins._yxdp2_test_mode=True

def guard(event,args):
    if event in {'socket.connect','socket.bind','subprocess.Popen','os.system'}:
        raise RuntimeError('offline replay forbids external effects: '+event)
    if event=='open' and isinstance(args[0],(str,bytes,Path)):
        path=str(args[0])
        if Path(path).name=='.env' or 'prp-phase2-gold' in path:
            raise RuntimeError('offline replay forbids private input')

sys.addaudithook(guard)
import psycopg
def no_db(*args,**kwargs):
    raise RuntimeError('offline replay forbids database connections')
psycopg.connect=no_db
psycopg.Connection.connect=no_db
from app.services.patient_record_sourceqa_service import publication

report={}
for question in ('Q06','Q03','Q09','Q18'):
    path=ROOT/'tasks/patient-record-platform/evidence/p2-sourceqa-trial/smoke'/f'{question}-smoke3-replay.json'
    replay=json.loads(path.read_text())
    result=publication(json.loads(replay['final_raw']),replay['sources'])
    lines=result['answer_body'].splitlines()
    report[question]={
        'question':replay['question'],
        'answer_body':result['answer_body'],
        'first_15_lines':lines[:15],
        'kept_lines':sum(bool(line.strip()) for line in lines),
        'gap_counts':dict(Counter(gap.get('kind','unspecified') for gap in result['gaps'])),
        'gaps':result['gaps'],
        'status':result['status'],
    }
output=Path(sys.argv[1])
output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
