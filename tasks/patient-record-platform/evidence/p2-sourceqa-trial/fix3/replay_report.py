"""Offline publication replay for the two fixed fix2 model answers."""
import builtins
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
def no_db(*a,**kw):
    raise RuntimeError('offline replay forbids database connections')
psycopg.connect=no_db
psycopg.Connection.connect=no_db

from app.services.patient_record_sourceqa_service import publication

for question in ('Q03','Q06'):
    path=ROOT/'tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix2/smoke'/f'{question}-replay.json'
    data=json.loads(path.read_text())
    result=publication(json.loads(data['final_raw']),data['sources'])
    print(f'## {question}')
    print(f"发布行数：{sum(line.startswith('| 2026-02-26') for line in result['answer_body'].splitlines()) if question=='Q03' else sum(line.startswith('- 2026-02-26') for line in result['answer_body'].splitlines())}")
    print(f"状态：{result['status']}；拒绝项：{len(result['gaps'])}")
    print('```text')
    print(result['answer_body'])
    print('```')
