from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch
from app.services import skill_run_control_service as controls


class FrozenRerunTests(unittest.TestCase):
    def setUp(self):
        self.row={'run_id':'old','skill_id':'skill','skill_version_id':'exact',
            'inputs_json':{'input_text':'synthetic','input_files':[],'options':{'kb_scope':{'doc_ids':['frozen-doc']}}}}
        self.target=self.enterContext(patch('app.services.skill_run_service.resolve_public_run_target',return_value={'can_run':True,'version':{'skill_version_id':'exact'}}))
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
        marker={'kind':kind,'inputs':{'file':'synthetic-file','mapping':'fixed'},'version_fingerprint':'frozen','wrapper_content_hash':'frozen','material_hash':'material'}
        key='_batch_check' if kind=='encounter_batch_v1' else '_table_review'
        self.row['inputs_json'][key]=marker
        self.enterContext(patch('app.services.patient_record_publish_service.version_fingerprint',return_value='frozen'))
        return marker

    def test_table_material_changes_fail_before_creation(self):
        self.marker('user_table_review/v1')
        with patch('app.services.user_table_review.read_material',return_value={}),patch('app.services.table_review_service.digest',return_value='changed'):
            with self.assertRaisesRegex(ValueError,'表格内容已变化'):self.prepare()

    def test_table_mapping_and_batch_inputs_replay_without_old_ledger(self):
        for kind in ('user_table_review/v1','ppi_table_review/v1','encounter_batch_v1'):
            self.row['inputs_json'].pop('_table_review',None); self.row['inputs_json'].pop('_batch_check',None)
            marker=self.marker(kind)
            with patch('app.services.user_table_review.read_material',return_value={}),patch('app.services.table_review_service.read_material',return_value={}),patch('app.services.table_review_service.digest',return_value='material'):
                payload=self.prepare()
            self.assertEqual(payload['general_input'],marker['inputs'])
            self.assertNotIn('_table_review',payload); self.assertNotIn('_batch_check',payload)
