"""Adapted from the frozen experiment runner: exact-run audit and source receipts."""
import json, os, sys, time, uuid
from pathlib import Path
import httpx, psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
ROOT=Path(__file__).resolve().parent
API='http://127.0.0.1:8017/api/v1'
MODE=sys.argv[1]
SCHEMA='agent_runtime_drdeadline_20261010_'+MODE

def read(statement, params=()):
    with psycopg.connect(get_settings().pg_dsn, row_factory=dict_row,options='-c default_transaction_read_only=on -c statement_timeout=20000') as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        return conn.execute(statement, params).fetchall()

def scrub(value):
    if isinstance(value, dict):
        return {k:scrub(v) for k,v in value.items() if not k.lower().endswith('_token') and not any(x in k.lower() for x in ('password','secret','api_key'))}
    if isinstance(value, list):return [scrub(v) for v in value]
    return value

def collect(sid):
    turns=read('SELECT state,runtime_run_id,error_code,created_at,terminal_at FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at DESC LIMIT 1',(sid,))
    if not turns:return {'state':'pending'}
    turn=turns[0];run=turn['runtime_run_id']
    calls=read('SELECT audit_call_id,logical_call_id,retry_index,model_name,error_kind,elapsed_ms,prompt_tokens,completion_tokens,created_at FROM llm_call_audit WHERE source_kind=%s AND source_id=%s ORDER BY created_at',('agent_runtime_run',run))
    tools=read('SELECT i.invocation_id,i.args_json,r.status,r.effect_committed,r.termination_eligible,r.result_json FROM domain_tool_invocations i JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at',(run,))
    msgs=read('SELECT seq,role,message_type,content,artifact_json FROM chat_messages WHERE session_id=%s ORDER BY seq',(sid,))
    final=[m for m in msgs if m['role']=='assistant' and m['message_type']=='text']
    host=read('SELECT runtime_session_id,state,current_round FROM agent_host_runs WHERE runtime_run_id=%s',(run,))
    completion=read('SELECT completion_receipt_id,completion_kind,qualified,failure_codes FROM completion_receipts WHERE run_id=%s ORDER BY created_at',(run,))
    finalization=read('SELECT receipt_id,finalization_kind,final_text_hash FROM assistant_finalization_receipts WHERE run_id=%s ORDER BY created_at',(run,))
    entries=read('SELECT * FROM '+SCHEMA+'.agent_entries WHERE session_id=%s ORDER BY seq',(host[0]['runtime_session_id'],)) if host else []
    return scrub({'session_id':sid,'run_id':run,'state':turn['state'],'error_code':turn['error_code'],
        'turn_seconds':(turn['terminal_at']-turn['created_at']).total_seconds() if turn['terminal_at'] else None,
        'calls':calls,'call_count':len(calls),'input_tokens':sum(c['prompt_tokens'] or 0 for c in calls),
        'tools':tools,'answer':final[-1]['content'] if final else None,'artifact':final[-1]['artifact_json'] if final else None,
        'host':host,'completion_receipts':completion,'finalization_receipts':finalization,'entries':entries})

def main():
    cases=json.loads((ROOT/'frozen-cases.json').read_text())
    cases=cases.get('cases') if isinstance(cases,dict) else cases
    wanted={'Q07'}
    with httpx.Client(timeout=60) as client:
        response=client.post(API+'/auth/login',json={'username':os.environ['STUDIO_USER'],'password':os.environ['STUDIO_PASS']})
        response.raise_for_status();body=response.json();body=body.get('data') or body
        client.headers['Authorization']='Bearer '+(body.get('access_token') or body['token'])
        for case in cases:
            if case['id'] not in wanted:continue
            target=ROOT/(MODE+'-'+case['id']+'-live.json');submitted=ROOT/(MODE+'-'+case['id']+'-submitted.json')
            if target.exists():continue
            if submitted.exists():raise RuntimeError('case already submitted; collect without rerun')
            r=client.post(API+'/chat/sessions',json={'session_type':'chat','title':'工具截止收尾验证 '+case['id']});r.raise_for_status()
            body=r.json().get('data') or r.json();sid=body['session_id']
            submitted.write_text(json.dumps({'id':case['id'],'session_id':sid}))
            print(case['id'],'started',flush=True);started=time.monotonic();lines=0
            with client.stream('POST',API+'/chat/sessions/'+sid+'/messages',json={'content':case['question'],'source_qa_mode':'enhanced','client_message_id':str(uuid.uuid4())},timeout=600) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():lines+=1
            for _ in range(300):
                result=collect(sid)
                if result['state']=='terminal':break
                time.sleep(1)
            result.update(id=case['id'],question=case['question'],stream_seconds=time.monotonic()-started,stream_lines=lines)
            target.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str))
            print(case['id'],'error',result['error_code'],'seconds',result['turn_seconds'],'calls',result['call_count'],'input_tokens',result['input_tokens'],flush=True)
if __name__=='__main__':main()
