"""Create the authorized unpublished test clone through the existing owner.

No parser, publisher, model call, bundle write or schema initialization.
Executable content must match the source after removing object_scope; otherwise
the transaction rolls back. The evidence contains skill material only.
"""
import os
import json
import hashlib
import sys
import urllib.request
from copy import deepcopy
from pathlib import Path
import psycopg
from psycopg.rows import dict_row

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
from app.core.database import loads_json
from app.services.skill_service import create_skill_version
from app.services.patient_record_publish_service import version_fingerprint
from app.services.per_check_packet_contract import validate_object_scope
from app.services.check_items_contract import declaration as check_declaration

SKILL='2b37e769-dfcf-42e3-8e2c-32dddb510e1c'
SOURCE='3fb15a5f-9f71-476d-99f1-bbf9e3b195c2'
EVIDENCE=Path(__file__).parent/'draft.json'

def main():
    if EVIDENCE.exists():
        raise RuntimeError('draft_already_recorded_no_duplicate_creation')
    request=urllib.request.Request('http://127.0.0.1:8000/api/v1/auth/login',
        data=json.dumps(dict(username=os.environ['STUDIO_USER'],password=os.environ['STUDIO_PASS'])).encode(),
        headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=30) as response:
        auth=json.load(response)['data']['token']
    request=urllib.request.Request('http://127.0.0.1:8000/api/v1/auth/me',headers={'Authorization':'Bearer '+auth})
    with urllib.request.urlopen(request,timeout=30) as response:
        actor=json.load(response)['data']
    if actor['role']!='admin':
        raise RuntimeError('admin_trial_author_required')
    with psycopg.connect(dbname='pharmacy_review',user='postgres',row_factory=dict_row) as conn:
        version=conn.execute('SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',(SKILL,SOURCE)).fetchone()
        if not version or version['is_published']:
            raise RuntimeError('exact_unpublished_source_required')
        before=version_fingerprint(version)
        text='针对本次住院就诊，逐台手术、逐种围手术期抗菌药物核对以下6项：'
        original=version['logic_notes'];start=original.index(text)
        config=loads_json(version['skill_config_json'],{})
        if 'object_scope' in config:
            raise RuntimeError('source_already_declared_scope')
        config['object_scope']=dict(mode='scope_first/v1',text=text,
            source_locator=dict(path='logic_notes',start=start,end=start+len(text),text_hash=hashlib.sha256(text.encode()).hexdigest()),
            check_ids=[c['check_id'] for c in check_declaration(version)['checks']],input_scope='object_original_rows')
        payload={k:version.get(k) for k in ('clinical_intent','logic_notes','contraindication_notes','runtime_mode',
            'execution_protocol','runtime_adapter','bundle_root_path','package_id','entry_shell_policy','method_version','method_compile_hash')}
        for field in ('input_schema','output_schema','agent_policy','section_schema','facts_contract','report_template',
            'authoring_meta','reasoning_schema','rule_templates','risk_mapping_rules','compiled_dsl','validation_messages',
            'runtime_bundle','authoring_bundle','launch_contract','output_object_types','evidence_convergence','tool_runtime_tools'):
            payload[field]=loads_json(version.get(field+'_json'),None)
        payload.update(skill_config=config,version_label='PACK-PR2a scope-first 测试资料 Claude 代确认',validation_result=version['validation_result'])
        new_id=create_skill_version(conn,SKILL,payload,caller_is_admin=True,caller_user_id=actor['user_id'],catalog_privileged=True)
        clone=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(new_id,)).fetchone()
        declaration=validate_object_scope(clone)
        comparison=deepcopy(clone);comparison_config=loads_json(comparison['skill_config_json'],{})
        comparison_config.pop('object_scope');comparison['skill_config_json']=json.dumps(comparison_config,ensure_ascii=False)
        if version_fingerprint(comparison)!=before or clone['is_published']:
            raise RuntimeError('clone_changed_executable_content_rollback')
        source_after=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(SOURCE,)).fetchone()
        if version_fingerprint(source_after)!=before or source_after['is_published']:
            raise RuntimeError('source_drift_rollback')
        result=dict(skill_id=SKILL,source_version_id=SOURCE,draft_version_id=new_id,is_published=False,
            source_unchanged=True,only_executable_change='skill_config.object_scope',
            source_fingerprint=before,draft_fingerprint=version_fingerprint(clone),declaration=declaration,
            note='测试资料 Claude 代确认；范围逐字摘自原稿，无新增医学阈值。真实运行尚未完成。')
        EVIDENCE.write_text(json.dumps(result,ensure_ascii=False,indent=2))
        conn.commit()
    print('unpublished_test_draft_created_source_unchanged')

if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('draft_creation_stopped',type(exc).__name__)
        raise SystemExit(1)
