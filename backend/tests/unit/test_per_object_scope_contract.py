from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import unittest
from app.services import per_check_packet_contract as contract
from app.services.general_task_service import freeze_packet_run_options, build_inputs_snapshot
from app.services.material_blocks.templates import normalize_material_config
from app.services.general_authoring_service import _draft_skill_config
from app.services.patient_record_publish_service import version_fingerprint
from app.services.check_items_contract import PER_OBJECT_MARKER
from tests.unit.test_check_items_contract import version as legacy


def declared(text='只纳入设备；明确标为家具的对象排除。'):
    v=legacy(4)
    v.update(input_schema=dict(fields=[dict(key='encounter',type='encounter',required=True)]),skill_version_id='v',runtime_mode='deep_agent',execution_protocol='tool_runtime_v1',
        evidence_required=True,logic_notes='用户原稿\n'+text,authoring_meta_json='{"evidence_required":true}')
    v['skill_config']['record_reading_contract']=PER_OBJECT_MARKER
    v['skill_config']['object_scope']=dict(mode='scope_first/v1',text=text,input_scope='object_original_rows',
        check_ids=[c['check_id'] for c in v['output_schema']['result_contract']['checks']],
        source_locator=dict(path='logic_notes',start=5,end=5+len(text),text_hash=hashlib.sha256(text.encode()).hexdigest()))
    return v


class ScopeContract(unittest.TestCase):
    def test_two_business_scopes_only_change_declaration_data(self):
        for text in ('只纳入设备；明确标为家具的对象排除。','只纳入采购单；明确标为销售单的对象排除。'):
            v=declared(text)
            scope=contract.validate_object_scope(v)
            self.assertEqual(scope['text'],text)
            cfg=normalize_material_config(v['skill_config'],v['input_schema'])
            self.assertEqual(cfg['object_scope'],scope)
            self.assertEqual(_draft_skill_config(dict(skill_spec=dict(object_scope=scope)))['object_scope'],scope)

    def test_locator_hash_full_check_set_and_mode_fail_closed(self):
        for change in ('original','hash','ids','duplicate','input','path','mode'):
            v=declared();s=v['skill_config']['object_scope']
            if change=='original':v['logic_notes']='同长度不同原文'
            if change=='hash':s['source_locator']['text_hash']='0'*64
            if change=='ids':s['check_ids'].pop()
            if change=='duplicate':s['check_ids'].append(s['check_ids'][0])
            if change=='input':s['input_scope']='summary'
            if change=='path':s['source_locator']['path']='../file'
            if change=='mode':s['mode']='scope_first/v2'
            with self.assertRaises(ValueError,msg=change):contract.validate_object_scope(v)

    def test_freeze_options_detached_and_tamper_rejected(self):
        v=declared();o={}
        freeze_packet_run_options(v,'r',o)
        saved=deepcopy(o[contract.SCOPE_KEY]);v['skill_config']['object_scope']['text']='live edit'
        self.assertEqual(saved,o[contract.SCOPE_KEY])
        contract.validate_scope_snapshot(saved,run_id='r',version_id='v',content_hash=saved['content_hash'])
        for key,value in [('run_id','foreign'),('skill_version_id','other'),('content_hash','changed')]:
            changed=deepcopy(saved);changed[key]=value
            with self.assertRaises(ValueError):contract.validate_scope_snapshot(changed,run_id='r',version_id='v',content_hash=saved['content_hash'])
        self.assertEqual(build_inputs_snapshot(options=o)['options'],{})
        for value in (o,dict(nested=[dict(object_scope={})])):
            with self.assertRaises(ValueError):contract.reject_external_packet_options(value)

    def test_absent_preserves_legacy_options_and_fingerprint_changes(self):
        v=legacy(4);before=deepcopy(v);o={'existing':1}
        freeze_packet_run_options(v,'r',o)
        self.assertEqual(v,before);self.assertEqual(o,{'existing':1})
        self.assertIsNone(contract.validate_object_scope(v))
        v=declared();v['skill_config_json']=v.pop('skill_config');v['output_schema_json']=v.pop('output_schema')
        h=version_fingerprint(v);v['skill_config_json']['object_scope']['text']+='修订'
        self.assertNotEqual(h,version_fingerprint(v))
