"""Normal member HTTP acceptance through the isolated frontend proxy. No tokens on disk."""
import json
import os
import urllib.request
import uuid
from pathlib import Path
from app.core.database import get_conn, fetch_one, fetch_all
from app.services.patient_record_snapshots import run_snapshot_sync


def verify():
    base='http://127.0.0.1:3014/api/v1'
    token=None
    def call(path,body=None,extra=None):
        headers={'Content-Type':'application/json',**(extra or {})}
        if token:headers['Authorization']='Bearer '+token
        request=urllib.request.Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
        with urllib.request.urlopen(request,timeout=120) as r:return json.load(r)['data']
    login=call('/auth/login',{'username':os.environ['STUDIO_USER']+'-his-member','password':os.environ['STUDIO_PASS']})
    if login['role']!='member':raise ValueError('MEMBER_ACCOUNT_REQUIRED')
    token=login['token']
    output={'role':login['role'],'cases':[]}
    for cid in ('C00132','C00011','C00061'):
        with get_conn() as conn:
            code=fetch_one(conn,'SELECT mc_code FROM mda_medcase_info WHERE id=%s',(cid,))['mc_code']
            source_ids={r['id'] for r in fetch_all(conn,'SELECT id FROM mda_medcase_data WHERE mcid=%s',(cid,))}
        directory=call('/patient-records/his-records/query',{'mc_code':code})
        if not any(x['source_record_id']==cid for x in directory['items']):raise ValueError('DIRECTORY_SELECTION_MISSING')
        op=call('/patient-records/his-records/read',{'source_record_id':cid},{'Idempotency-Key':'his-structured-api-'+uuid.uuid4().hex})
        run_snapshot_sync(op['operation_id'])
        # A reused readable version receives the v2 projection in read_his_record.
        version_id=op['version_id'];path='/patient-records/versions/'+version_id+'/facts'
        summary=call(path+'/summary')
        if not summary['has_published']:raise ValueError('FACTS_NOT_PUBLISHED')
        states={};dimensions={}
        for dim in ('diagnosis','basic_info','procedure','vital_sign','lab_result','medication_order'):
            page=1;items=[]
            while True:
                batch=call(path+f'?dimension={dim}&page={page}&page_size=200')
                items.extend(batch['items'])
                if len(items)>=batch['total']:break
                page+=1
            dimensions[dim]=len(items)
            for fact in items:
                for source in fact['sources']:
                    if source['version_id']!=version_id or source['locator']['detail_id'] not in source_ids:raise ValueError('CROSS_SOURCE_LOCATOR')
                if fact['fields']['name']=='药物过敏':states['allergy_missing']=fact['fields'].get('value')=='缺';states['allergen_visible_payload']=bool(fact.get('his_metadata',{}).get('allergen'))
                if dim=='medication_order' and fact.get('missing_fields',{}).get('start_time_clock'):states['clock_missing']=True
        output['cases'].append({'case_id':cid,'version_id':version_id,'dimensions':dimensions,'states':states,'uncovered':summary['coverage']['uncovered']})
    Path('tasks/platform-capability/his-structured-api-2026-10-14.json').write_text(json.dumps(output,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(output,ensure_ascii=False))


if __name__=='__main__':verify()
