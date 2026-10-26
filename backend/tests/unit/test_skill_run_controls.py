from tests.support import test_env  # noqa: F401
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from app.services import skill_run_control_service as controls
from app.services.patient_record_publish_service import version_fingerprint


class FrozenRerunTests(unittest.TestCase):
    def setUp(self):
        self.row={'run_id':'old','skill_id':'skill','skill_version_id':'exact',
            'inputs_json':{'input_text':'synthetic','input_files':[],'options':{'kb_scope':{'doc_ids':['frozen-doc']}}}}
        self.target=self.enterContext(patch('app.services.skill_run_service.resolve_public_run_target',return_value={'can_run':True,'version':{
            'skill_version_id':'exact', 'runtime_mode':'workflow', 'logic_notes':'合成流程原文',
            'input_schema_json':'{"fields":[]}', 'output_schema_json':'{}', 'skill_config_json':'{}'}}))
        self.files=self.enterContext(patch('app.services.general_task_service._resolve_runtime_files',return_value=[]))

    def prepare(self):
        return controls.prepare_rerun(None,'general',self.row,user_id='owner',role='member')

    def test_precise_pin_and_scopes_are_preserved(self):
        payload=self.prepare()
        self.assertEqual(self.target.call_args.kwargs['version_id'],'exact')
        self.assertEqual(payload['options']['kb_scope'],{'doc_ids':['frozen-doc']})
        self.assertEqual(payload['input_text'],'synthetic')

    def test_workflow_resources_and_supplements_replay_frozen_inputs(self):
        inputs=self.row['inputs_json']; inputs['general_input']={'record':{'encounter_id':'one','version_id':'frozen'}}
        inputs['supplementary_files']=[{'file_id':'synthetic-file','field_key':'attachment'}]
        self.assertEqual(self.prepare()['general_input'],inputs['general_input'])
        self.files.assert_called_once_with(None,['synthetic-file'],'owner',is_admin=False)

    def test_packet_identity_is_not_reused(self):
        self.row['inputs_json']['options'].update(_packet_execution={'old':1},_workflow_inputs={'input':'fixed'})
        payload=self.prepare(); self.assertNotIn('_packet_execution',payload['options'])
        self.assertEqual(payload['general_input'],{'input':'fixed'})

    def test_pinned_chat_cannot_replay_without_context(self):
        self.row['run_purpose']='pinned_skill_chat'
        with self.assertRaisesRegex(ValueError,'上下文'):self.prepare()
        self.target.assert_not_called()

    def marker(self,kind):
        if kind == 'user_table_review/v1':
            marker = self.table_marker()
        else:
            fingerprint = version_fingerprint(self.target.return_value['version'])
            marker={'kind':kind,'inputs':{'file':'synthetic-file','mapping':'fixed'},'version_fingerprint':fingerprint,'wrapper_content_hash':fingerprint,'material_hash':'material'}
        key='_batch_check' if kind=='encounter_batch_v1' else '_table_review'
        self.row['inputs_json'][key]=marker
        return marker

    def table_marker(self, resume=False):
        from app.services import user_table_review as table
        obj = dict(item_key='one', rows=[dict(row=2, fields={'项目':'合成'})])
        material = dict(objects=[obj], structure_preview={})
        old = dict(material_hash='material', skills={})  # Historical marker without a fingerprint.
        original = dict(inputs_json={'_table_review':old}, skill_version_snapshot_json={})
        ctx = SimpleNamespace(conn_factory=lambda: nullcontext(MagicMock()), user_id='owner',
            parent_run_id='old', runtime_options={'_user_table_resume':resume}, manifest={},
            evidence_version=self.target.return_value['version'])
        with patch.object(table, 'read_material', return_value=material), \
             patch.object(table, 'fetch_one', return_value=original), \
             patch.object(table, 'execute') as write, \
             patch('app.services.table_review_service.digest', return_value='material'), \
             patch('app.services.workflow_v2_iteration_store.items', return_value=[dict(frozen_input_json=obj,status='success')] if resume else []), \
             patch('app.services.workflow_v2_iteration_store.insert_table'):
            table.prepare(ctx, {'file':'synthetic-file','mapping':'fixed'})
        from app.core.database import loads_json
        return loads_json(write.call_args.args[2][0], {})['_table_review']

    def test_formal_table_marker_freezes_the_same_version_as_rerun(self):
        for resume in (False, True):
            with self.subTest(resume=resume):
                marker = self.table_marker(resume)
                self.assertEqual(marker['version_fingerprint'], version_fingerprint(self.target.return_value['version']))

    def test_missing_fingerprint_has_specific_rerun_reason(self):
        self.marker('user_table_review/v1').pop('version_fingerprint')
        self.row.update(user_id='owner', status='success')
        with patch.object(controls, 'read_run', return_value=('general',self.row)), \
             patch.object(controls, 'get_settings', return_value=SimpleNamespace(skill_runs_create_accept=True)):
            result = controls.controls(None, 'old', user_id='owner', role='member')
        self.assertFalse(result['can_rerun'])
        self.assertEqual(result['rerun_reason'], '这次运行没有记录流程版本，无法按原版本重跑。')

    def test_changed_fingerprint_still_blocks_rerun(self):
        self.marker('user_table_review/v1')['version_fingerprint'] = 'changed'
        with self.assertRaisesRegex(ValueError, '原流程版本已变化'):
            self.prepare()

    def test_table_material_changes_fail_before_creation(self):
        self.marker('user_table_review/v1')
        with patch('app.services.user_table_review.read_material',return_value={}),patch('app.services.table_review_service.digest',return_value='changed'):
            with self.assertRaisesRegex(ValueError,'表格内容已变化'):self.prepare()

    def test_table_mapping_and_batch_inputs_replay_without_old_ledger(self):
        for kind in ('user_table_review/v1','ppi_table_review/v1','encounter_batch_v1'):
            self.row['inputs_json'].pop('_table_review',None); self.row['inputs_json'].pop('_batch_check',None)
            marker=self.marker(kind)
            with patch('app.services.user_table_review.read_material',return_value={}),patch('app.services.table_review_service.digest',return_value='material'):
                payload=self.prepare()
            self.assertEqual(payload['general_input'],marker['inputs'])
            self.assertNotIn('_table_review',payload); self.assertNotIn('_batch_check',payload)
