"""Read only C-numbered cases; emit aggregates and short clinical fields, never prose."""
import collections
import json
import re
import time
from pathlib import Path
from app.core.database import get_conn, fetch_all
from app.schemas.patient_record_snapshots import decode_json
from app.services.patient_record_his_structured import map_detail
from app.services.patient_record_his_mapping import map_treatment


def collect():
    counts={stage:{k:set() for k in ('diagnosis','allergy','procedure','weight','lab_result')} for stage in ('before','after')}
    missing=collections.Counter(); fact_rows=collections.Counter(); source_lab_rows=0; cases={}; started=time.monotonic();n=0
    with get_conn() as conn:
        # All source rows are counted, but only potentially relevant templates
        # are transferred. Daily medical/treatment expansions are not deleted.
        total=fetch_all(conn,"SELECT count(*) n,count(DISTINCT mcid) cases FROM mda_medcase_data WHERE mcid ~ '^C[0-9]{5}$'")[0]
        total['info_cases']=fetch_all(conn,"SELECT count(*) n FROM mda_medcase_info WHERE id ~ '^C[0-9]{5}$'")[0]['n']
        total['cases_without_details']=total['info_cases']-total['cases']
        with conn.cursor(name='his_structured_coverage') as cursor:
            cursor.execute("SELECT id,mcid,data_source,data_type,visit_date::text AS visit_date,data_content,data_json FROM mda_medcase_data WHERE mcid ~ '^C[0-9]{5}$' AND data_type NOT IN ('MEDICATION','V_MEDICATION','V_TREATMENT') ORDER BY mcid,id")
            for r in cursor:
                n+=1;raw,status=decode_json(r['data_json']);d={**r,'data_json':raw,'decode_status':status}
                cid=d['mcid'];case=cases.setdefault(cid,{'id':cid,'surgery':[],'allergy':[],'weight':[],'age':[]})
                if d['data_type']=='TREATMENT':
                    mapped=map_treatment(d)
                    if mapped['dimension'] and mapped['field_sources'].get('name'):counts['before']['procedure'].add(cid);counts['after']['procedure'].add(cid)
                    continue
                if d['data_source']=='LABORATORY_REPORT' and d['data_type']=='LAB_ITEM':source_lab_rows+=1
                for fact in map_detail(d):
                    fact_rows[fact['dimension']]+=1
                    fields=fact['fields'];dim=fact['dimension'];item={'detail_id':d['id'],'fields':fields,'missing_fields':fact['missing_fields'],'metadata':fact['extra']}
                    key=dim if dim in ('diagnosis','procedure','lab_result') else 'allergy' if fields['name']=='药物过敏' else 'weight' if dim=='vital_sign' and fields['name']=='体重' else None
                    if key and fields.get('value')!='缺':counts['after'][key].add(cid)
                    if key and fields.get('value')=='缺':missing[key]+=1
                    if dim=='procedure':case['surgery'].append(item)
                    if key=='allergy':case['allergy'].append(item)
                    if key=='weight' and fields.get('value')!='缺':case['weight'].append(item)
                    if dim=='basic_info' and fields['name']=='年龄':case['age'].append(item)
    return {'counts':{s:{k:len(v) for k,v in ds.items()} for s,ds in counts.items()},'totals':total,'source_lab_rows':source_lab_rows,'mapped_fact_rows':dict(fact_rows),'missing_rows':dict(missing),'seconds':round(time.monotonic()-started,3)},cases


def medications(cases):
    # Drug-name family filter enumerates the imported antibacterial order names;
    # excludes antiviral/antifungal drugs. It is sample selection, not runtime policy.
    pattern=r'头孢|青霉素|阿莫西林|氨苄西林|哌拉西林|美洛西林|阿洛西林|苯唑西林|氯唑西林|碳青霉|美罗培南|亚胺培南|厄他培南|万古霉素|替考拉宁|利奈唑胺|克林霉素|林可霉素|阿奇霉素|红霉素|克拉霉素|罗红霉素|左氧氟沙星|莫西沙星|环丙沙星|诺氟沙星|甲硝唑|奥硝唑|替硝唑|庆大霉素|阿米卡星|多西环素|米诺环素|复方磺胺|氨曲南|多黏菌素|磷霉素'
    antibiotic_cases=set();names=collections.Counter()
    with get_conn() as conn:
        with conn.cursor(name='his_structured_antibiotics') as cursor:
            cursor.execute("SELECT id,mcid,data_source,data_type,visit_date::text AS visit_date,data_content,data_json FROM mda_medcase_data WHERE mcid ~ '^C[0-9]{5}$' AND data_type='MEDICATION'")
            for r in cursor:
                raw,status=decode_json(r['data_json']);name=(raw or {}).get('drug_name','')
                if not re.search(pattern,name):continue
                antibiotic_cases.add(r['mcid']);names[name]+=1
                case=cases.get(r['mcid'])
                if not case or not case['surgery']:continue
                fields={k:raw.get(k) for k in ('drug_name','dose','route','frequency','execution_date','order_start_date','order_end_date')}
                item={'detail_id':r['id'],'source':r['data_source'],'fields':fields}
                case.setdefault('antibiotics',[]).append(item)
    return {'antibiotic_cases':len(antibiotic_cases),'selection_basis':'explicit drug-name families, orders only; not a runtime classifier','drug_names':dict(names)}


if __name__=='__main__':
    summary,cases=collect();summary.update(medications(cases))
    selected=[c for c in cases.values() if c['surgery'] and c.get('antibiotics')]
    root=Path('tasks/platform-capability');root.mkdir(parents=True,exist_ok=True)
    (root/'his-structured-coverage-2026-10-14.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    # No prose or patient identity fields are persisted, even in temporary output.
    Path('/private/tmp/his-surgical-candidates.json').write_text(json.dumps(selected,ensure_ascii=False))
    print(json.dumps({'summary':summary,'surgical_antibiotic_cases':len(selected)},ensure_ascii=False))
