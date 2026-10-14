"""Publish the deterministic HIS projection in the caller's transaction, without LLM jobs."""
from app.core.database import execute, utc_now_iso
from app.services import patient_record_facts as facts
from app.services import patient_record_his_mapping as mapping
from app.services.patient_record_his_structured import temporary_duplicates


def publish(conn, version, generation_id, snapshot, work):
    duplicates=temporary_duplicates(snapshot['details']); entries=[]; results=[]; by_detail={}
    for w in work:
        result=mapping.advance(w);results.append(result)
        did=w['detail']['id']
        target=duplicates.get(did)
        if target:
            originals=by_detail.get(target,[])
            # Deterministic mapping equality is checked as well as the export key.
            if len(originals)!=len(result['facts']) or any(a['fields']!=b['fields'] for a,b in zip(originals,result['facts'])):
                raise ValueError('HIS_DUPLICATE_MAPPING_MISMATCH')
            for original,other in zip(originals,result['facts']):
                original['sources'].extend(other['sources'])
                original.setdefault('duplicate_detail_ids',[]).append(did)
        else:
            by_detail[did]=result['facts']
            entries.extend((f"{w['work_index']}:{i}",f) for i,f in enumerate(result['facts']))
    present=set()
    for _,fact in entries:
        fields=fact['fields'];dimension=fact['dimension']
        if fields.get('value')=='缺':continue
        if dimension in ('diagnosis','procedure','lab_result'):present.add(dimension)
        if dimension=='vital_sign' and fields['name']=='体重':present.add('weight')
        if dimension=='basic_info' and fields['name']=='药物过敏':present.add('allergy')
    coverage=facts.coverage(work,results)
    coverage['missing_sections']={key:'missing' for key in ('diagnosis','allergy','procedure','weight','lab_result') if key not in present}
    coverage['unstructured_detail_ids']=[w['detail']['id'] for w,r in zip(work,results) if not r['facts'] and w['detail']['data_type'] not in ('V_MEDICATION','V_TREATMENT')]

    coverage.update(source_kind='mda_medcase',mapping_version=mapping.MAPPING_VERSION,
        expected_detail_count=snapshot['expected_detail_count'],accounted_details=len(snapshot['details']),
        empty_detail_ids=[d['id'] for d in snapshot['details'] if not d['data_content']],
        processing_mode=snapshot['processing_mode'],hospital_completeness='not_established',
        temporary_duplicates=duplicates,model_calls=0)
    fact_rows=[];source_rows=[]
    for occurrence,f in facts.merge_identity_facts(entries):
        fact_rows.append((generation_id,occurrence,f['fact_id'],f['dimension'],f['quality'],
            facts.encode({k:v for k,v in f.items() if k not in {'source','sources'}})))
        for index,source in enumerate(f['sources']):
            source={**source,'source_id':facts.digest([generation_id,occurrence,index]),
                'version_id':version['version_id'],'parse_run_id':version['parse_run_id']}
            source_rows.append((generation_id,occurrence,index,source['source_id'],source['unit_id'],source['page_no'],source['row_no'],source['document_id'],facts.encode(source)))
    with conn.cursor() as cursor:
        cursor.executemany('INSERT INTO encounter_facts (generation_id,occurrence_id,fact_id,dimension,quality,payload_json) VALUES(%s,%s,%s,%s,%s,%s)',fact_rows)
        cursor.executemany('INSERT INTO encounter_fact_sources (generation_id,occurrence_id,source_index,source_id,unit_id,page_no,row_no,document_id,payload_json) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)',source_rows)
    execute(conn,"UPDATE encounter_fact_generations SET status='superseded' WHERE generation_id=%s AND generation_id<>%s",(version.get('current_fact_generation_id'),generation_id))
    # Dispatch reads this small marker instead of parsing per-detail coverage.
    execute(conn,"""UPDATE encounter_fact_generations SET status='published',coverage_json=%s,
        state_json=jsonb_set(state_json::jsonb,'{mapping_version}',%s::jsonb)::text,
        failures_json='[]',updated_at=%s WHERE generation_id=%s""",
        (facts.encode(coverage),facts.encode(mapping.MAPPING_VERSION),utc_now_iso(),generation_id))
    execute(conn,'UPDATE encounter_versions SET current_fact_generation_id=%s WHERE version_id=%s',(generation_id,version['version_id']))
