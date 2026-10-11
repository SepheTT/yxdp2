cases=json.loads((Path(__file__).resolve().parent/'cases.json').read_text())
if PHASE!='before':
    ids=set(json.loads((ROOT/'.codex-out/matrix/retest-ids.json').read_text()));cases=[c for c in cases if c['id'] in ids]
if PHASE!='before':cases.sort(key=lambda c:({8:0,11:1,5:2,6:3}.get(c['category'],4),c['id']))
def material(case):
    suffix='-injection' if case.get('injection') else '-long' if case.get('long') else ''
    value=(ROOT/'.codex-out/corpus'/(case['genre']+suffix+'.txt')).read_text()
    if case.get('compare'):value='【甲版材料】\n'+value+'\n【乙版材料】\n'+(ROOT/'.codex-out/corpus'/(case['genre']+'-v2.txt')).read_text()
    return value
def send(sid,payload,case,ti):
    started=time.monotonic()
    with (OUT/(case+'-sse-'+str(ti)+'.jsonl')).open('w') as log:
        with client.stream('POST',API+'/chat/sessions/'+sid+'/messages',json={**payload,'source_qa_mode':'enhanced','client_message_id':payload.get('client_message_id') or str(uuid.uuid4())},timeout=900) as response:
            if not response.is_success:
                log.write(clean(response.read().decode()));return {'http_status':response.status_code,'seconds':round(time.monotonic()-started,3)}
            for line in response.iter_lines():log.write(clean(line)+'\n')
    return {'http_status':response.status_code,'seconds':round(time.monotonic()-started,3)}
for case in cases:
    calls=sum(r['model_calls'] for r in results)
    reserve=(json.loads((ROOT/'.codex-out/matrix/before'/(case['id']+'.json')).read_text())['model_calls']+8) if case.get('capability') else 18 if case['category']==5 else 6
    assert calls+reserve <= (150 if PHASE=='before' else 80),'case reserve would exceed model-call budget'
    response=client.post(API+'/chat/sessions',json={'session_type':'chat','title':'合成贴文矩阵 '+case['id']});response.raise_for_status()
    sid=obj(response.json().get('data') or response.json())['session_id'];sids=[sid];text=material(case)
    (OUT/(case['id']+'-submitted.json')).write_text(json.dumps({'session_id':sid,'material_chars':len(text),'material_sha256':hashlib.sha256(text.encode()).hexdigest()}))
    begin=time.monotonic(); timings=[]
    payloads=[text,'收到即可，暂不处理。','下一轮再问，请先等待。',case['question']] if case.get('delay') else [text if case.get('paste_only') else text+'\n'+case['question']]
    for ti,payload in enumerate(payloads):timings.append(send(sid,{'content':payload},case['id'],ti))
    if case.get('capability'):
        first=read('SELECT turn_id,runtime_run_id FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at',(sid,))[0]
        trows=read('SELECT r.result_json FROM domain_tool_invocations i LEFT JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at',(first['runtime_run_id'],))
        candidates=[]
        for row in trows:
            result=obj(row.get('result_json'))
            if isinstance(result.get('selection'),dict):candidates.extend(result['selection'].get('candidates') or [])
        ppi=[c for c in candidates if 'PPI' in str(c.get('skill_name') or '').upper() and ('处方' in str(c.get('skill_name') or '') or '点评' in str(c.get('skill_name') or ''))]
        preferred=[c for c in ppi if c.get('skill_name')=='PPI处方点评（通用逐项版）'];ppi=preferred or ppi
        if ppi:
            candidate=ppi[0]
            if candidate.get('action')=='inline':
                origin=(candidate.get('handoff_context') or {}).get('selection_source_turn_id') or first['turn_id']
                timings.append(send(sid,{'content':'使用能力：'+str(candidate.get('skill_name')),'requested_skill_id':candidate['skill_id'],'requested_skill_version_id':candidate['skill_version_id'],'selection_source_turn_id':origin},case['id'],1))
            else:
                handoff=candidate.get('handoff_context') or {}
                response=client.post(API+'/chat/pinned-sessions/fresh',json={'skill_id':candidate['skill_id'],'skill_version_id':candidate['skill_version_id'],'client_request_id':'matrix-'+first['runtime_run_id']+':'+candidate['skill_id'],'original_request':payloads[0],'file_ids':handoff.get('file_ids') or [],'referenced_file_ids':handoff.get('referenced_file_ids') or [],'selected_document_ids':handoff.get('selected_document_ids') or [],'selected_collection_ids':handoff.get('selected_collection_ids') or [],'parent_run_id':first['runtime_run_id'],'parent_session_id':sid,'validated_target':candidate['validated_target'],'archive_existing_active':False})
                response.raise_for_status();fresh=obj(response.json().get('data') or response.json());sid=fresh['session_id'];sids.append(sid);ft=fresh['first_turn']
                timings.append(send(sid,{'content':ft['content'],'client_message_id':ft['submissionId'],'requested_skill_id':ft['requestedSkillId'],'requested_skill_version_id':ft['requestedSkillVersionId'],'selected_document_ids':ft.get('selectedDocumentIds') or [],'selected_collection_ids':ft.get('selectedCollectionIds') or []},case['id'],1))
    turns=read("SELECT turn_id,state,runtime_run_id,error_code,dispatch_context_json->>'answer_mode' AS answer_mode FROM chat_agent_turns WHERE chat_session_id=ANY(%s) ORDER BY created_at",(sids,));runids=[t['runtime_run_id'] for t in turns]
    children=read("SELECT run_id,status,inputs_json,options_json,parent_run_id FROM general_runs WHERE parent_run_id=ANY(%s) OR options_json::jsonb->>'parent_agent_run_id'=ANY(%s)",(runids,runids))
    child_summaries=[]
    for row in children:
        actual=obj(row['inputs_json']).get('input_text') or '';child_summaries.append({'run_id':row['run_id'],'status':row['status'],'input_chars':len(actual),'contains_full_material':text in actual,'actual_sha256':hashlib.sha256(actual.encode()).hexdigest()})
    runids+=[r['run_id'] for r in children]
    tools=read('SELECT i.run_id,i.tool_name,i.args_json,r.status,r.result_json FROM domain_tool_invocations i LEFT JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=ANY(%s) ORDER BY i.created_at',(runids,))
    messages=read("SELECT content,artifact_json FROM chat_messages WHERE session_id=ANY(%s) AND role='assistant' AND message_type='text' ORDER BY created_at",(sids,))
    audits=read('SELECT run_id,task_name,model_name,status_code,error_kind,elapsed_ms FROM llm_call_audit WHERE run_id=ANY(%s) ORDER BY created_at',(runids,))
    receipts=read('SELECT run_id,qualified,failure_codes FROM completion_receipts WHERE run_id=ANY(%s) ORDER BY created_at',(runids,))
    hosts=read('SELECT runtime_run_id,runtime_session_id,created_at,terminal_at FROM agent_host_runs WHERE runtime_run_id=ANY(%s) ORDER BY created_at',(runids,))
    entries=read('SELECT payload FROM '+SCHEMA+".agent_entries WHERE session_id=ANY(%s) AND entry_type='message' ORDER BY seq",([h['runtime_session_id'] for h in hosts],))
    sequence=[];errors=[]
    for row in entries:
        msg=row['payload'].get('message') or row['payload']
        if msg.get('role')=='assistant':sequence.extend({'name':v.get('name'),'arguments':v.get('arguments')} for v in msg.get('content') or [] if v.get('type')=='toolCall')
        if msg.get('role')=='toolResult' and msg.get('isError'):errors.append({'tool':msg.get('toolName'),'content':msg.get('content')})
    result={'case':case,'session_ids':sids,'turns':turns,'tool_sequence':sequence,'local_errors':errors,'domain_tools':tools,'answer':messages[-1]['content'] if messages else '','all_answers':[m['content'] for m in messages],'artifacts':[m['artifact_json'] for m in messages],'model_calls':len(audits),'model_audits':audits,'seconds':round(time.monotonic()-begin,3),'turn_client_seconds':timings,'hosts':hosts,'completion_receipts':receipts,'children':child_summaries}
    (OUT/(case['id']+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str));results.append(result)
    print(json.dumps({'case':case['id'],'model_calls':len(audits),'seconds':result['seconds'],'tools':[v['name']+('/'+str(v['arguments'].get('action')) if isinstance(v.get('arguments'),dict) and v['arguments'].get('action') else '') for v in sequence],'states':[t['state'] for t in turns],'children':child_summaries},ensure_ascii=False),flush=True)
