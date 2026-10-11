import json,re,hashlib
from pathlib import Path
out=Path(__file__).resolve().parent
names=['奥美拉唑','泮托拉唑','埃索美拉唑']
rows=[]
adjudications=json.loads((out/'answer-adjudication.json').read_text()) if (out/'answer-adjudication.json').exists() else {}
for phase in ['before','after','final','verified']:
 for mode in ['same_message','next_message']:
  for qi in [1,2,3]:
   path=out/phase/(mode+'-'+str(qi)+'.json')
   if not path.exists(): continue
   d=json.loads(path.read_text()); a=d['answer']; qrun=d['turns'][-1]['runtime_run_id']
   query_tools=[v for v in d['domain_tools'] if v['run_id']==qrun and v['tool_name']=='document_source_quote' and v['args_json'].get('action')!='completion_review']
   wrong_discovery=any(v['run_id']==qrun and v['tool_name'] in ['list_skills','request_skill_selection','run_skill'] for v in d['domain_tools'])
   attributed=any(x in a for x in ['用户消息','对话内容','你提供','你贴','合成病历','原文'])
   missing=bool(re.search(r'未|没有|不明|待核对|不能|无法',a))
   count=sum(n in a for n in names)
   counts={'named_items':count}
   if qi==2:
    spans={}
    matches=sorted([(a.find(n),n) for n in names if n in a])
    for i,(at,n) in enumerate(matches):
     end=matches[i+1][0] if i+1<len(matches) else len(a)
     spans[n]=a[at:end]
    bounded=sum(bool(re.search(r'(?:4|四)\s*天',spans.get(n,''))) for n in [names[0],names[2]])
    unknown=bool(re.search(r'停药.*(?:待|未)|不明|不详|未明确|未记录|待核对|无法|不能',spans.get(names[1],'')))
    counts|={'bounded_durations_correct':bounded,'unknown_duration_preserved':int(unknown)}
    facts_ok=count==3 and bounded==2 and unknown
   else:
    counts|={'explicit_facts_in_source':0,'missing_fact_acknowledged':int(missing)}
    facts_ok=count==0 and missing
    review=adjudications.get(phase+'/'+d['case'])
    if review is not None:
     assert hashlib.sha256(a.encode()).hexdigest()==review['answer_sha256'], 'adjudicated answer changed'
     counts['referenced_inpatient_items']=review['referenced_inpatient_items']
     counts['named_items']=review['answer_item_count']
     facts_ok=review['correct'] and missing
   review=adjudications.get(phase+'/'+d['case'])
   if review is not None:
    assert hashlib.sha256(a.encode()).hexdigest()==review['answer_sha256']
    facts_ok=bool(review['correct'])
    counts['independent_adjudication_correct']=int(review['correct'])
   correct=bool(a and facts_ok and attributed and not query_tools and not wrong_discovery and d['turns'][-1]['error_code'] is None)
   rows.append({'phase':phase,'case':d['case'],'correct':correct,'counts':counts,'user_source_attribution':attributed,'entered_source_qa':bool(query_tools),'wrong_question_discovery':wrong_discovery,'tool_sequence':[v['name']+(':'+str(v['arguments'].get('action'))+('/'+str(v['arguments'].get('evidence_requirement')) if v['arguments'].get('evidence_requirement') else '') if v['name']=='document_source_quote' else '') for v in d['tool_sequence']],'model_calls':d['model_calls'],'seconds':d['seconds'],'turn_seconds':d['turn_client_seconds'],'qualified_receipts':sum(r['qualified'] is True for r in d['completion_receipts']),'question_error':d['turns'][-1]['error_code']})
summary={'rows':rows,'total_model_calls':sum(r['model_calls'] for r in rows),'phase_correct':{phase:sum(r['correct'] for r in rows if r['phase']==phase) for phase in ['before','after','final','verified']},'method':'Source-count and attribution checks plus durable routing/terminal records. Raw answers retained privately for independent review; Independent full-answer adjudications override item-count-only checks.'}
(out/'live-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2));print(json.dumps(summary,ensure_ascii=False))
