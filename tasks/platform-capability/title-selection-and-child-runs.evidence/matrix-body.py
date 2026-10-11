def send(sid,text,label):
    started=time.monotonic()
    response=client.post(API+'/chat/sessions/'+sid+'/messages',json={'content':text,'source_qa_mode':'enhanced','client_message_id':str(uuid.uuid4())},timeout=900)
    (OUT/(label+'-sse.txt')).write_text(clean(response.text))
    turns=read('SELECT runtime_run_id,state,error_code FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at',(sid,))
    runids=[t['runtime_run_id'] for t in turns]
    audits=read('SELECT run_id,task_name,model_name,status_code,error_kind FROM llm_call_audit WHERE run_id=ANY(%s) OR (source_kind=%s AND source_id=%s)',(runids,'chat_session',sid))
    messages=read("SELECT content FROM chat_messages WHERE session_id=%s AND role='assistant' AND message_type='text' ORDER BY seq",(sid,))
    result={'case':label,'session_id':sid,'chars':len(text),'utf8_bytes':len(text.encode()),'sha256':hashlib.sha256(text.encode()).hexdigest(),'http_status':response.status_code,'turns':turns,'model_calls':len(audits),'audits':audits,'answer':messages[-1]['content'] if messages else '', 'seconds':round(time.monotonic()-started,3)}
    (OUT/(label+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str));results.append(result)
    print(json.dumps({k:result[k] for k in ('case','chars','utf8_bytes','http_status','model_calls','seconds')},ensure_ascii=False),flush=True)
    return result

def session(label):
    response=client.post(API+'/chat/sessions',json={'session_type':'chat','title':'合成长文本 '+label});response.raise_for_status()
    return obj(response.json().get('data') or response.json())['session_id']
cases=json.loads((ROOT/'tasks/platform-capability/chat-pasted-content-matrix.evidence/cases.json').read_text())
case=next(c for c in cases if c['id']=='05-policy')
text=(ROOT/'.codex-out/titlefix/corpus/policy.txt').read_text()
question=case['question'].replace('《部门规章-处方管理办法.pdf》','《处方管理办法》')
result=send(session(case['id']),text+'\n'+question,case['id'])
assert result['model_calls']<=10
runids=[t['runtime_run_id'] for t in result['turns']]
tools=read('SELECT i.tool_name,i.args_json,r.status,r.result_json FROM domain_tool_invocations i LEFT JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=ANY(%s) ORDER BY i.created_at',(runids,))
(OUT/(case['id']+'-tools.json')).write_text(json.dumps(tools,ensure_ascii=False,indent=2,default=str))
(OUT/(case['id']+'-answer.txt')).write_text(result['answer'])
