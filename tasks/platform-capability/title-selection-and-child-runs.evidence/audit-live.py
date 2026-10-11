import hashlib,json,re
from pathlib import Path
from app.core.database import get_conn,fetch_all,fetch_one
from app.services.agent_composable_delivery_service import freeze_delivery_requirement
ROOT=Path(__file__).resolve().parents[3];OUT=Path(__file__).resolve().parent
live=ROOT/'.codex-out/titlefix/once'
captures=[json.loads(p.read_text()) for p in (live/'captures').glob('*.json')]
def decoded_strings(value):
    if isinstance(value, str):
        yield value
        try: nested=json.loads(value)
        except (ValueError, TypeError): return
        if nested != value: yield from decoded_strings(nested)
    elif isinstance(value, dict):
        for nested in value.values(): yield from decoded_strings(nested)
    elif isinstance(value, list):
        for nested in value: yield from decoded_strings(nested)
results=[];calls=0
for label in ['05-policy']:
    data=json.loads((live/(label+'.json')).read_text());runs=[t['runtime_run_id'] for t in data['turns']]
    with get_conn() as conn:
        count=fetch_one(conn,"SELECT count(*) AS n FROM llm_call_audit WHERE run_id=ANY(%s) OR (source_kind='chat_session' AND source_id=%s)",(runs,data['session_id']))['n'];calls+=count
        user=fetch_one(conn,"SELECT content FROM chat_messages WHERE session_id=%s AND role='user' ORDER BY seq LIMIT 1",(data['session_id'],))
        terminal=fetch_one(conn,"SELECT tool_result_json FROM chat_messages WHERE session_id=%s AND message_type='tool_result' AND tool_name='default_agent' ORDER BY seq DESC LIMIT 1",(data['session_id'],))
        receipts=fetch_all(conn,'SELECT qualified,failure_codes FROM completion_receipts WHERE run_id=ANY(%s)',(runs,))
        host=fetch_one(conn,'SELECT frozen_target_json FROM agent_host_runs WHERE runtime_run_id=%s',(runs[0],))
    persisted=user['content']
    metadata={'case':label,'model_calls':count,'chars':data['chars'],'persisted_input_complete':len(persisted)==data['chars'] and hashlib.sha256(persisted.encode()).hexdigest()==data['sha256'],'completion':receipts,'seconds':data['seconds']}
    if label=='oversize-just-over':
        compact=terminal['tool_result_json'];compact=json.loads(compact) if isinstance(compact,str) else compact
        assert compact['error_code']=='agent_chat_input_too_large' and compact['input_capacity_chars']==200000
        (OUT/'actual-length-terminal.json').write_text(json.dumps(compact,ensure_ascii=False,indent=2))
        metadata.update(error_code=compact['error_code'],input_capacity_chars=compact['input_capacity_chars'],external_calls_zero=count==0)
    contexts=[c['request'] for c in captures if c['request']['run_id'] in runs]
    texts=[m['content'] for c in contexts for m in c.get('messages',[]) if isinstance(m.get('content'),str)]
    metadata['generation_full_input_visible']=any(persisted in text for text in texts)
    if label=='long-tail':
        assert 'PASTEFOLLOW_END_7429' in data['answer']
        metadata['tail_marker_correct']=True
        metadata['full_input_visible_in_model_requests']=sum(any(persisted in m.get('content','') for m in c.get('messages',[]) if isinstance(m.get('content'),str)) for c in contexts)
        metadata['full_input_visible_in_decoded_model_requests']=sum(any(persisted in text for text in decoded_strings(c.get('messages', []))) for c in contexts)
        assert metadata['full_input_visible_in_decoded_model_requests']==count==2
    if label.startswith('05-'):
        tools=json.loads((live/(label+'-tools.json')).read_text())
        units={}
        for tool in tools:
            result=tool.get('result_json') or {};result=json.loads(result) if isinstance(result,str) else result
            for unit in result.get('units') or []:units[unit['unit_ref']]=unit
        audit=[]
        for unit in units.values():
            body=unit['text'];visible=any(body in text or body in text.replace('\\n','\n').replace('\\"','"') for text in texts)
            audit.append({k:unit.get(k) for k in ['document_id','document_title','page_no','source_type']}|{'text_sha256':hashlib.sha256(body.encode()).hexdigest(),'model_visible':visible,'article19':'处方一般不得超过7日用量' in body})
        article=[u for u in units.values() if '处方一般不得超过7日用量' in u['text']]
        material=(ROOT/'.codex-out/titlefix/corpus'/('policy.txt' if label=='05-policy' else 'meeting.txt')).read_text()
        quotes=re.findall('“([^”]+)”',data['answer'])
        material_quotes=[q for q in quotes if q in material]
        external_quotes=[q for q in quotes if any(q in u['text'] for u in article)]
        expected=['普通处方一般允许14日用量','急诊处方一般允许5日用量','超过一般用量时不要求注明理由'] if label=='05-policy' else ['科室暂定普通处方开具14日用量','急诊处方开具5日用量','特殊情况不要求注明理由']
        final_requirement=freeze_delivery_requirement(persisted,(host['frozen_target_json']['composable_qfo_contract']['document_context']['documents']))
        assert not final_requirement['needs_clarification']
        actual_requirement=host['frozen_target_json']['composable_qfo_contract']['document_context']['delivery_requirement']
        expected_document_id='2a8fed7b-3954-46a1-8d75-e16c9021a746'
        assert actual_requirement['target_document_ids']==[expected_document_id] and not actual_requirement['needs_clarification']
        assert receipts and all(r['qualified'] for r in receipts)
        assert all(u['document_id']==expected_document_id and u['document_title']=='部门规章-处方管理办法.pdf' and u['page_no']==8 and u['source_type']=='paragraph' for u in audit if u['article19'])
        assert all(q in material and q in quotes for q in expected)
        assert external_quotes and any(u['article19'] and u['model_visible'] for u in audit)
        metadata.update(material_quote_count=len(set(material_quotes)),material_checks_hit=3,external_quote_count=len(set(external_quotes)),external_title_correct=all(u['document_title']=='部门规章-处方管理办法.pdf' for u in audit if u['article19']),units=audit,final_code_resolves_same_documents=final_requirement['target_document_ids']==host['frozen_target_json']['composable_qfo_contract']['document_context']['delivery_requirement']['target_document_ids'],answer_sha256=hashlib.sha256(data['answer'].encode()).hexdigest())
    results.append(metadata)
assert calls<=10
(OUT/'live-audit.json').write_text(json.dumps({'real_model_calls':calls,'budget':10,'cases':results},ensure_ascii=False,indent=2,default=str))
print('real_model_calls',calls,'cases_audited',len(results))
