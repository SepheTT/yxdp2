"""Final parser on persisted responses, with code-only output; no re-execution."""
import json,sys
from collections import Counter
from pathlib import Path
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[2];sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
from app.services.per_check_packet_service import parse
from app.core.database import get_conn,fetch_all,fetch_one,loads_json as obj
rid=json.loads((HERE/'real-identity.json').read_text())['run_id']
with get_conn() as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    live=fetch_all(conn,'SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(rid,))
    parent=fetch_one(conn,'SELECT output_object_json FROM general_runs WHERE run_id=%s',(rid,))
    report=obj(parent['output_object_json'],{})
prior=json.loads((Path.home()/'.yxdp2/record-packpr2-20261010/s4-evidence.json').read_text())
summary={}
for label,ledger in [('prior',prior['ledger']),('real',live)]:
    failed=0;fixed=0;count=0
    for row in ledger:
        if row['profile']!='per_check_packet/v1':continue
        attempts=obj(row['attempts_json'],[])
        resource=obj(row['frozen_input_json'],{})
        response=attempts[-1]['packet_responses'][-1]['response'];count+=1
        try:parse(response,resource)
        except ValueError:failed+=1
        else:fixed+=row['error_code']=='packet_submission_shape'
    summary[label]=dict(final_rounds=count,final_parser_shape_rejections=failed,previously_failed_shapes_accepted=fixed)
summary['remaining_live_not_for_object']=[dict(object_no=report['coverage_snapshot']['object_ids'].index(i['object_id'])+1,
    check_id=i['check_id'],basis_status=i['basis_status'],accepted_object_citations=sum(b['role']=='object_original' for b in i['basis']),
    rejected_codes=dict(Counter(c['code'] for c in i['rejected_citations']))) for i in report['items'] if 'object_original_not_for_object' in i['gap_reasons']]
summary['real_packet_original_counts']=dict(Counter(str(len(obj(r['frozen_input_json'],{})['input']['originals'])) for r in live if r['profile']=='per_check_packet/v1'))
(HERE/'shape-replay.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
print(json.dumps(summary,ensure_ascii=False))
