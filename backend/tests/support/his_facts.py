"""Synthetic labelled MDA snapshots. No private patient material."""
import copy
from app.services import patient_record_snapshots as snapshots
from app.services.patient_record_his_mapping import LABELS, LEGACY_MAPPING_VERSION as MAPPING_VERSION
from app.services.patient_record_medication_projection import catalog_from_text

CATALOG=catalog_from_text('甲药\n乙药\n','')

def detail(did='a',typ='MEDICATION',source='LONGTERM_ORDER',**changes):
    fields=(dict(drug_name='甲药',dose='1 mg',route='口服',frequency='每日一次') if 'MEDICATION' in typ
            else dict(treatment_name='合成操作',treatment_type='操作',frequency='每日一次'))
    fields.update(order_start_date='2026-01-01',order_end_date='2026-01-05') if source=='LONGTERM_ORDER' else fields.update(execution_date='2026-01-02')
    fields.update(changes)
    body='- '+('用药医嘱' if 'MEDICATION' in typ else '治疗医嘱')+'\n'+'\n'.join('- '+LABELS[k][0]+': '+v for k,v in fields.items() if isinstance(v,str))
    return dict(id=did,mcid='info',data_source=source,data_type=typ,visit_date='2026-01-01',data_content=body,data_json=fields)

def snapshot(*rows,mode='readable_only'):
    raw=dict(info=dict(id='info',instid='synthetic',mc_code='synthetic',visit_type=2),data=list(copy.deepcopy(rows)))
    payload=snapshots.normalize_payload(raw,'2026-01-01','2026-01-01')
    version=dict(version_id='v',parse_run_id='p',file_sha256='a'*64)
    units=snapshots.build_units(payload,version); manifest=snapshots.build_manifest(payload,version,units)
    directory=snapshots.build_directory(payload,version,units,'s')
    owners={uid:d['document_id'] for d in directory['items'] for uid in d['unit_ids']}
    for u in units:u['source']['locator'].update(manifest_sha256='b'*64,record_document_id=owners[u['unit_id']],json_pointer=None)
    return dict(**version,encounter_id='e',structure_id='s',generation_id='g',source_kind='mda_medcase',
        units=units,documents=directory['items'],details=payload.data,source_manifest=manifest,manifest_ref='b'*64,
        expected_detail_count=len(rows),processing_mode=mode,mapping_version=MAPPING_VERSION,failed_pages=[],facts=[])
