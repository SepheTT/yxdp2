"""Unpublished test-only declaration changes; retain all unrelated content."""
from copy import deepcopy
import hashlib,json
from pathlib import Path
BASE='48a93a9a-a6d1-49ad-8640-da8209224c5c'
EXECUTION_TYPES={'护理执行单','给药记录','手术护理记录','护理记录','护理记录单','输液记录','医嘱执行单'}

def supplemented_payload(saved, execution_types):
 from app.schemas.skills import CreateSkillVersionRequest
 payload={k:deepcopy(saved[k]) for k in CreateSkillVersionRequest.model_fields if k in saved}
 payload['version_label']='表头与上下文检索 测试资料 Claude 代确认'
 checks=payload['output_schema']['result_contract']['checks']
 by_id={c['check_id']:c for c in checks}
 if set(by_id)!={'selection','duration','first_dose_timing','pediatric_dose'}:raise RuntimeError('draft_check_identity_changed')
 incision=next(s for s in by_id['selection']['input_scope']['fields'] if s['field_key']=='incision_category' and s.get('record_source'))
 fields=by_id['duration']['input_scope'].setdefault('fields',[])
 if not any(s['field_key']=='incision_category' for s in fields):fields.append(deepcopy(incision))
 kinds=sorted(set(execution_types)&EXECUTION_TYPES)
 if kinds:
  by_id['first_dose_timing']['input_scope'].setdefault('fields',[]).append(dict(field_key='actual_administration_time',scope='context',record_source=dict(document_types=kinds,keywords=['实际给药','给药时间','执行时间','输注时间','输液开始'],association_document_types=['手术记录'],association_keywords=['手术名称'])))
 return payload

def clone_draft(saved, auth, api, here, rows, execution_types):
 marker=here/'test-draft.json'
 if marker.exists():
  data=json.loads(marker.read_text())
  if data['base_version_id']!=BASE or not data['other_content_unchanged']:raise RuntimeError('draft_failed_verification')
  return data['version_id']
 if (saved.get('skill_version_id') or saved.get('version_id'))!=BASE:raise RuntimeError('draft_base_changed')
 payload=supplemented_payload(saved,execution_types)
 created=api('/api/v1/skills/'+saved['skill_id']+'/versions',payload,auth)
 vid=created.get('version_id') or created.get('skill_version_id')
 if not vid:raise RuntimeError('draft_creation_identity_missing')
 versions=api('/api/v1/skills/'+saved['skill_id']+'/versions',auth=auth)
 if isinstance(versions,dict):versions=versions.get('items',versions.get('versions',[]))
 new=next(v for v in versions if (v.get('skill_version_id') or v.get('version_id'))==vid)
 if new.get('is_published'):raise RuntimeError('draft_must_be_unpublished')
 normalized={k:deepcopy(new[k]) for k in payload if k in new}
 verified=normalized==payload
 before=supplemented_payload(saved,execution_types)
 # API equality validates all DTO fields. Compare the baseline after restoring
 # exactly the two authorized declaration fields and the label.
 for c in before['output_schema']['result_contract']['checks']:
  old=next(o for o in saved['output_schema']['result_contract']['checks'] if o['check_id']==c['check_id'])
  c['input_scope']=deepcopy(old['input_scope'])
 before['version_label']=saved.get('version_label')
 unchanged=all(before[k]==saved[k] for k in before)
 stored=rows('SELECT skill_version_id,bundle_root_path,is_published FROM skill_versions WHERE skill_version_id=ANY(%s)',([BASE,vid],))
 b=next(r for r in stored if r['skill_version_id']==BASE);n=next(r for r in stored if r['skill_version_id']==vid)
 bundle=Path(n['bundle_root_path']).resolve() if n['bundle_root_path'] else None
 bundle_ok=bool(bundle and bundle.is_dir() and not bundle.is_relative_to(here.parents[2]/'.private-run'))
 bundle_same=b['bundle_root_path']==n['bundle_root_path']
 marker.write_text(json.dumps(dict(base_version_id=BASE,version_id=vid,published=False,other_content_unchanged=unchanged and verified,bundle_preserved=bundle_same,bundle_survives_private_cleanup=bundle_ok,duration_incision_added=True,actual_administration_declared=bool(set(execution_types)&EXECUTION_TYPES),actual_administration_gap=None if set(execution_types)&EXECUTION_TYPES else 'record_execution_document_unavailable',payload_hash=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()),indent=2))
 if not unchanged or not verified or not bundle_same or not bundle_ok:raise RuntimeError('draft_failed_verification')
 return vid
