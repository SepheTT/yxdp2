"""Explicit whitelist summary of private baseline evidence; no clinical strings."""
from collections import Counter
import hashlib,json
from pathlib import Path
PRIVATE=Path.home()/'.yxdp2/record-packpr2-20261010'
OUT=Path(__file__).resolve().parent

def obj(value):return json.loads(value) if isinstance(value,str) else value or {}
x=json.loads((PRIVATE/'s4-evidence.json').read_text())
report=obj(x['runs'][0]['output_object_json']);snapshot=report['coverage_snapshot'];ids=snapshot['object_ids']
shape_failures=[];serialized=0;owner_checks=[];original_counts=[];finish_counts=Counter()
for ledger in x['ledger']:
    if ledger['profile']!='per_check_packet/v1':continue
    resource=obj(ledger['frozen_input_json']);result=obj(ledger['result_json'])
    original_counts.append(len(resource['input']['originals']))
    for attempt in obj(ledger['attempts_json']):
        for pr in attempt['packet_responses']:
            response=pr['response'];finish_counts[response.get('finish_reason')]+=1
            args=json.loads(response['tool_calls'][0]['function']['arguments']);rows=args['rows']
            if isinstance(rows,str):serialized+=1
            if ledger['error_code']=='packet_submission_shape':
                valid=True
                if isinstance(rows,str):
                    try:json.loads(rows)
                    except ValueError:valid=False
                shape_failures.append(dict(object_no=ids.index(resource['object']['object_id'])+1,
                    check_id=resource['check']['check_id'],round=pr['round'],rows_type=type(rows).__name__,
                    nested_json_valid=valid,tool_call_count=len(response['tool_calls']),finish_reason=response['finish_reason']))
    for item in result['submission']['output_object']['items']:
        if item['basis_status']['object_original']!='verified' or 'object_original_not_for_object' not in item['gap_reasons']:continue
        claims=[]
        for basis in item['basis']:
            if basis['role']!='object_original':continue
            window=next(w for w in resource['input']['windows']['windows'] if w['source_ref']==basis['source_ref'])
            row_nos=[r['row_no'] for r in window['source']['table_rows'] if r['start']<=basis['start']<basis['end']<=r['end']]
            owners=[n for n,o in enumerate(snapshot['objects'],1) if any(s.get('unit_id')==basis['unit_id'] and
                s.get('page_no')==basis['page_no'] and s.get('row_no') in row_nos for s in o['sources'])]
            claims.append(dict(frozen_owner_nos=owners,own_object=ids.index(resource['object']['object_id'])+1 in owners,
                exact_quote_in_packet=any(r['source']['source_ref']==basis['source_ref'] and
                    r['source']['start']<=basis['start']<basis['end']<=r['source']['end'] for r in resource['input']['originals'])))
        owner_checks.append(dict(object_no=ids.index(resource['object']['object_id'])+1,check_id=resource['check']['check_id'],claims=claims))
summary=dict(baseline_format_failures=sum(r['error_code']=='packet_submission_shape' for r in x['ledger']),
    baseline_not_for_object_items=sum('object_original_not_for_object' in i['gap_reasons'] for i in report['items']),
    http_attempts=len(x['audits']),logical_calls=len({a['logical_call_id'] for a in x['audits']}),
    input_tokens=sum(a['prompt_tokens'] or 0 for a in x['audits']),http_status_counts=dict(Counter(str(a['status_code']) for a in x['audits'])),
    finish_counts=dict(finish_counts),serialized_rows_responses=serialized,failed_packet_round_shapes=shape_failures,
    packet_original_counts=dict(Counter(map(str,original_counts))),verified_but_wrong_object=owner_checks,
    file_hashes={name:hashlib.sha256((PRIVATE/name).read_bytes()).hexdigest() for name in ['s4-evidence.json','s4.stream','backend.log']},
    stream_code_occurrences={code:(PRIVATE/'s4.stream').read_bytes().count(code.encode()) for code in ['packet_submission_shape','object_original_not_for_object']})
(OUT/'prior-diagnosis.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
print(json.dumps({k:v for k,v in summary.items() if k in ['baseline_format_failures','baseline_not_for_object_items','http_attempts','logical_calls','input_tokens','finish_counts','serialized_rows_responses','packet_original_counts']}))
