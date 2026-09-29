"""Private JSONL recording and database-free replay of exact QA requests.

Usage: python -m app.services.patient_record_qa_replay --recording FILE --output FILE
One file per run; includes PHI, store under access-controlled patient storage.
"""
import argparse
import asyncio
import copy
import hashlib
import json
import os
from pathlib import Path
from app.services.patient_record_qa_service import QAService, encoded
from app.llm.prompt_loader import load_prompt


def sha(value):return hashlib.sha256(encoded(value).encode()).hexdigest()
def fingerprint(task,payload,schema):
    return sha({'task':task,'context':payload,'schema':schema.model_json_schema(),
        'prompts':[load_prompt(k,n) for k,n in [('system','patient_record_qa'),('tasks',task),('templates','json_output')]]})


class Recording:
    def __init__(self,directory,context,state):
        self.path=Path(directory)/f"{context['qa_run_id']}.jsonl"
        self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.write({'kind':'snapshot','context':context,'question':state['question'],
                    'focus':state['focus'],'recent':state['recent'],
                    'model_name':state.get('model_name'),'comparison':state.get('comparison',False)})
    def write(self,row):
        row=copy.deepcopy(row); row['hash']=sha(row)
        fd=os.open(self.path,os.O_CREAT|os.O_APPEND|os.O_WRONLY,0o600)
        with os.fdopen(fd,'a') as stream:stream.write(encoded(row)+'\n')
    def tool(self,name,params,result,**error):self.write({'kind':'tool','name':name,'params':params,'result':result,**error})
    def model(self,task,payload,schema,result=None,error=None):
        self.write({'kind':'model','fingerprint':fingerprint(task,payload,schema),
                    'task':task,'context':payload,'result':result,'error':error})
    def finish(self,result):self.write({'kind':'final','result':result})


def raise_recorded(row):
    if row.get('status_code'):
        from fastapi import HTTPException
        raise HTTPException(row['status_code'],'RECORDED_TOOL_FAILURE')
    from app.services.patient_record_qa_service import Cancelled
    error={'ValueError':ValueError,'ValidationError':ValueError,'TimeoutError':TimeoutError,
           'OSError':OSError,'Cancelled':Cancelled}.get(row['error'],RuntimeError)
    raise error('RECORDED_FAILURE')


async def replay(path):
    rows=[]
    for line in Path(path).read_text().splitlines():
        row=json.loads(line);expected=row.pop('hash')
        if sha(row)!=expected:raise ValueError('RECORDING_CORRUPT')
        rows.append(row)
    snapshots=[r for r in rows if r['kind']=='snapshot']
    if len(snapshots)!=1:raise ValueError('RECORDING_SNAPSHOT_INVALID')
    snapshot=snapshots[0];queue=[r for r in rows if r['kind'] in ('tool','model')];used=[];missing=[]
    def take(kind):
        if not queue or queue[0]['kind']!=kind:missing.append(kind);raise RuntimeError('REPLAY_MISSING')
        row=queue.pop(0);used.append(kind);return row
    async def tool(name,**params):
        row=take('tool')
        if row['name']!=name or row['params']!=params:missing.append(name);raise RuntimeError('REPLAY_TOOL_MISMATCH')
        if row.get('error'):raise_recorded(row)
        return row['result']
    async def model(task,payload,schema,**limits):
        row=take('model')
        if row['fingerprint']!=fingerprint(task,payload,schema):missing.append(task);raise RuntimeError('REPLAY_PROMPT_MISMATCH')
        if row['error']:raise_recorded(row)
        return row['result']
    async def progress(_):pass
    async def cancelled():return False
    engine=QAService(snapshot['context'],tool,model,progress,cancelled)
    result=await engine.run(snapshot['question'],focus=snapshot['focus'],recent=snapshot['recent'])
    if snapshot.get('model_name'):
        result.update(model_name=snapshot['model_name'],comparison=snapshot['comparison'])
    return {'result':result,'replay':{'matched':len(used),'unconsumed':len(queue),'missing':missing,
                                     'complete':not missing and not queue}}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--recording',required=True)
    parser.add_argument('--output',required=True);args=parser.parse_args()
    result=asyncio.run(replay(args.recording));Path(args.output).write_text(encoded(result)+'\n')
    print(encoded(result['replay']))
if __name__=='__main__':main()
