"""Persisted delivery and accepted basis: explicit code/count/hash projection."""
import hashlib, json, logging, sys
from pathlib import Path
from collections import Counter
HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parents[2]/'backend')]
logging.disable(logging.CRITICAL)
from app.core.database import get_conn, fetch_one, fetch_all, loads_json
RUN=json.loads((HERE/'real-identity.json').read_text())['run_id']
DOC='3c5ba92b-8d35-4fab-a53c-bfec1e42d687'
def obj(v):return loads_json(v,{})
def sha(v):return hashlib.sha256(v.encode()).hexdigest()
with get_conn() as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    parent=fetch_one(conn,'SELECT output_object_json FROM general_runs WHERE run_id=%s',(RUN,))
    report=obj(parent['output_object_json']);objects=report['coverage_snapshot']['objects']
    packets=fetch_all(conn,"SELECT frozen_input_json,result_json FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='per_check_packet/v1'",(RUN,))
    windows={}
    deliveries=[]
    for packet in packets:
        frozen=obj(packet['frozen_input_json']);saved=obj(packet['result_json'])
        no=next(n for n,o in enumerate(objects,1) if o['object_id']==frozen['object']['object_id'])
        for w in saved.get('delivery',{}).get('windows',[]):
            windows[(no,frozen['check']['check_id'],w['source_ref'])]=w
            s=w['source'];text=w['text']
            if no not in (2,7) or frozen['check']['check_id'] not in ('selection','duration') or s.get('source_role')!='reference':continue
            related=s.get('document_id')==DOC and s.get('page_no') in (7,8,9) and ('围手术期' in text or '切口' in text)
            deliveries.append(dict(object_no=no,check_id=frozen['check']['check_id'],document_id=s.get('document_id'),page_no=s.get('page_no'),actually_sent=w['actually_sent'],sent_chars=sum(b-a for a,b in w['sent_ranges']),text_hash=sha(text),perioperative_clause=related,term_counts={t:text.count(t) for t in ('围手术期','切口','预防','选择','头孢','24','48','疗程','手术')}))
    conclusions=[]
    for n,o in enumerate(objects,1):
        for item in report['items']:
            if item['object_id']!=o['object_id']:continue
            basis=[]
            for b in item.get('basis',[]):
                w=windows.get((n,item['check_id'],b['source_ref']))
                q=b['quote'];ranges=(w or {}).get('sent_ranges',[])
                covered=None if w is None else bool(w['actually_sent'] and any(q in w['text'][a-w['start']:z-w['start']] for a,z in ranges))
                basis.append(dict(role=b.get('role'),page_no=b.get('page_no'),quote_chars=len(q),quote_hash=sha(q),actually_sent_and_verbatim=covered))
            conclusions.append(dict(object_no=n,check_id=item['check_id'],conclusion_code=item['conclusion_code'],basis=basis))
    result=dict(run_id=RUN,basis_verification_stage='packet_delivery_only',deliveries=deliveries,conclusions=conclusions,per_check_codes=[dict(check_id=cid,codes=dict(Counter(i['conclusion_code'] for i in report['items'] if i['check_id']==cid))) for cid in dict.fromkeys(i['check_id'] for i in report['items'])])
(HERE/'delivery-quality.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print('delivery_projection_saved')
