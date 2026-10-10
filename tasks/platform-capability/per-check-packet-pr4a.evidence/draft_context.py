"""Test declarations only. No clinical platform code or publication."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path


def field(key, types, terms, associated=False):
    source=dict(document_types=types, keywords=terms)
    if associated:
        source['association_document_types']=['手术记录']
        source['association_keywords']=['手术名称']
    return dict(field_key=key, scope='context', record_source=source)


DECLARATIONS={
    'selection':[
        field('incision_category',['手术记录'],['切口','切口类别'],True),
        field('procedure_name',['手术记录'],['手术名称','手术日期','手术时间'],True)],
    'duration':[
        field('procedure_end',['手术记录','麻醉记录'],['结束时间','手术结束','术毕','手术起止'],True)],
    'first_dose_timing':[
        field('incision_start',['手术记录','麻醉记录'],['开始时间','切皮','手术开始','手术起止'],True),
        field('anesthesia_start',['麻醉记录'],['麻醉开始','开始时间','麻醉时间'],True)],
    'pediatric_dose':[
        field('age',['入院记录','病案首页'],['年龄','岁']),
        field('weight',['体温单','入院记录','病案首页'],['体重'])],
}


def clone_draft(saved, auth, api, here, rows):
    marker=here/'test-draft.json'
    if marker.exists():
        draft=json.loads(marker.read_text())
        if draft.get('base_version_id') != (saved.get('skill_version_id') or saved.get('version_id')):
            raise RuntimeError('draft_base_changed')
        if not all(draft.get(k) for k in ('other_content_unchanged','bundle_preserved','bundle_survives_private_cleanup')):
            raise RuntimeError('draft_failed_verification')
        return draft['version_id']
    from app.schemas.skills import CreateSkillVersionRequest
    payload={key:deepcopy(saved[key]) for key in CreateSkillVersionRequest.model_fields if key in saved}
    payload['version_label']='PR4a 病历上下文 测试资料 Claude 代确认'
    before=deepcopy(payload)
    checks=payload['output_schema']['result_contract']['checks']
    if {c['check_id'] for c in checks} != set(DECLARATIONS):
        raise RuntimeError('draft_check_identity_changed')
    for c in checks:
        c['input_scope']['fields']=[*(c['input_scope'].get('fields') or []),*deepcopy(DECLARATIONS[c['check_id']])]
        # The original complete_object includes stop_time_raw already; do not
        # guess a field-source mapping or introduce a derived medication time.
    created=api('/api/v1/skills/'+saved['skill_id']+'/versions',payload,auth)
    vid=created.get('version_id') or created.get('skill_version_id')
    if not vid:raise RuntimeError('draft_creation_identity_missing')
    versions=api('/api/v1/skills/'+saved['skill_id']+'/versions',auth=auth)
    if isinstance(versions,dict):versions=versions.get('items',versions.get('versions',[]))
    new=next(v for v in versions if (v.get('skill_version_id') or v.get('version_id'))==vid)
    if new.get('is_published'):raise RuntimeError('draft_must_be_unpublished')
    normalized={key:deepcopy(new[key]) for key in before if key in new}
    for c in normalized['output_schema']['result_contract']['checks']:
        old=next(x for x in before['output_schema']['result_contract']['checks'] if x['check_id']==c['check_id'])
        if 'fields' in old['input_scope']:c['input_scope']['fields']=old['input_scope']['fields']
        else:c['input_scope'].pop('fields',None)
    normalized['version_label']=before.get('version_label')
    unchanged=normalized==before
    base_id=saved.get('skill_version_id') or saved.get('version_id')
    stored=rows('SELECT skill_version_id,bundle_root_path,is_published FROM skill_versions WHERE skill_version_id=ANY(%s)',([base_id,vid],))
    base_row=next(r for r in stored if r['skill_version_id']==base_id)
    new_row=next(r for r in stored if r['skill_version_id']==vid)
    bundle=Path(new_row['bundle_root_path']).resolve() if new_row['bundle_root_path'] else None
    bundle_ok=bool(bundle and bundle.is_dir() and not bundle.is_relative_to(here.parents[2]/'.private-run'))
    bundle_same=base_row['bundle_root_path']==new_row['bundle_root_path']
    marker.write_text(json.dumps(dict(base_version_id=(saved.get('skill_version_id') or saved.get('version_id')),version_id=vid,
        published=False,other_content_unchanged=unchanged,context_fields=7,
        bundle_preserved=bundle_same,bundle_survives_private_cleanup=bundle_ok,
        declaration_hash=hashlib.sha256(json.dumps(DECLARATIONS,sort_keys=True,ensure_ascii=False).encode()).hexdigest()),indent=2))
    if not unchanged or not bundle_same:raise RuntimeError('draft_unrelated_content_changed')
    if not bundle_ok:raise RuntimeError('draft_bundle_not_durable')
    return vid
