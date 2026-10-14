"""Read-only member API acceptance against retained versions, without servers.

FastAPI routing and role/ownership checks run in-process against the local DB.
Authentication identity is injected from the persisted member owner; login and
browser behavior remain Claude's manual verification responsibility.
"""
import json
import logging
from pathlib import Path
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user
from app.api.v1.patient_records import router
from app.core.database import get_conn, fetch_one, fetch_all
from app.schemas.auth import CurrentUser
from app.services import patient_record_facts_storage as store

CASES = {'C00132':'877e2fe3-ee49-46db-9d2c-ebec84188a6e',
         'C00011':'d4ef0dc2-3fd9-4d67-a348-3f7a2311a16a',
         'C00061':'0407486c-adc5-44be-8690-04e2b2171341'}


def verify():
    logging.disable(logging.CRITICAL)
    app = FastAPI()
    app.include_router(router, prefix='/api/v1')
    output = {'mode':'in_process_member_routes_existing_versions', 'new_versions':[], 'cases':[]}
    for cid, version_id in CASES.items():
        with get_conn() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            owner = fetch_one(conn, 'SELECT u.user_id,u.role FROM users u JOIN encounter_versions v ON v.uploaded_by=u.user_id WHERE v.version_id=%s', (version_id,))
            source_ids = {r['id'] for r in fetch_all(conn, 'SELECT id FROM mda_medcase_data WHERE mcid=%s', (cid,))}
        if owner['role'] != 'member':
            raise ValueError('MEMBER_ACCOUNT_REQUIRED')
        user = CurrentUser(owner['user_id'], 'member', 'HIS验收', 'debug')
        app.dependency_overrides[get_current_user] = lambda: user
        with patch.object(store, 'call_model', side_effect=AssertionError('LLM_FORBIDDEN')) as model:
            with TestClient(app) as client:
                path='/api/v1/patient-records/versions/'+version_id+'/facts'
                response=client.get(path+'/summary')
                if response.status_code != 200:raise ValueError('SUMMARY_HTTP_FAILED')
                summary=response.json()['data']
                if not summary['has_published']:raise ValueError('FACTS_NOT_PUBLISHED')
                states={}; dimensions={};source_count=0;field_count=0;first_locator=None
                for dim in ('diagnosis','basic_info','procedure','vital_sign','lab_result','medication_order'):
                    page=1;items=[]
                    while True:
                        response=client.get(path, params={'dimension':dim,'page':page,'page_size':200})
                        if response.status_code != 200:raise ValueError('FACTS_HTTP_FAILED')
                        batch=response.json()['data'];items.extend(batch['items'])
                        if len(items)>=batch['total']:break
                        page+=1
                    dimensions[dim]=len(items)
                    for fact in items:
                        for source in fact['sources']:
                            loc=source['locator'];source_count+=1
                            if source['version_id']!=version_id or loc['detail_id'] not in source_ids:raise ValueError('CROSS_SOURCE_LOCATOR')
                            first_locator=first_locator or loc
                            for refs in source.get('field_sources',{}).values():
                                refs=refs if isinstance(refs,list) else [refs]
                                for ref in refs:
                                    binding=ref.get('locator',ref)
                                    local_start=binding['detail_start']-loc['detail_start'];local_end=binding['detail_end']-loc['detail_start']
                                    if source['excerpt'][local_start:local_end]!=ref['excerpt']:raise ValueError('FIELD_BINDING_MISMATCH')
                                    field_count+=1
                        if fact['fields']['name']=='药物过敏':
                            states['allergy_missing']=fact['fields'].get('value')=='缺'
                            states['allergen_visible_payload']=bool(fact.get('his_metadata',{}).get('allergen'))
                        if dim=='medication_order' and fact.get('missing_fields',{}).get('start_time_clock'):states['clock_missing']=True
                if first_locator:
                    response=client.get('/api/v1/patient-records/versions/'+version_id+'/snapshot/details/'+first_locator['detail_id'])
                    if response.status_code!=200:raise ValueError('DETAIL_NAVIGATION_FAILED')
                    states['detail_navigation_verified']=True
                other=CurrentUser('his-acceptance-unrelated-member','member','其他成员','debug')
                app.dependency_overrides[get_current_user]=lambda: other
                if client.get(path).status_code!=404:raise ValueError('ACL_FAILED')
            model.assert_not_called()
        output['cases'].append(dict(case_id=cid,version_id=version_id,dimensions=dimensions,
            states=states,uncovered=summary['coverage']['uncovered'],source_bindings_verified=source_count,
            field_bindings_verified=field_count,other_member_status=404))
    Path('tasks/platform-capability/his-structured-api-2026-10-14.json').write_text(json.dumps(output,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(output,ensure_ascii=False))


if __name__=='__main__':
    try:verify()
    except Exception as exc:
        print(json.dumps({'error_type':type(exc).__name__}))
        raise SystemExit(1)
