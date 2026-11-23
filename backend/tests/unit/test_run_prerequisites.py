"""EX-012: entry availability follows the saved version's input declaration."""
import unittest
from unittest.mock import MagicMock, patch
from app.services.skill_run_service import resolve_public_run_target
from app.services.material_blocks.templates import ADMISSION_ORIGINAL
from copy import deepcopy


class RunPrerequisites(unittest.TestCase):
    def version(self, original=False):
        return dict(skill_id='s', skill_version_id='v', runtime_mode='default',
            input_schema_json={'fields':[dict(key='encounter',type='encounter',required=True)]},
            skill_config_json=dict(record_reading_contract='skill_loop_v1', material_plan=dict(
                schema_version='material_plan_v1',ledger_mode='not_applicable',blocks=[deepcopy(ADMISSION_ORIGINAL)])) if original else {})

    def target(self, version, enabled):
        decision = dict(skill=dict(skill_id='s',visibility_scope='system'), version=version,can_run=True)
        with patch('app.services.skill_run_service.fetch_one', side_effect=[decision['skill'], {'version_label': 'v1'}]), \
             patch('app.services.skill_run_service.resolve_runtime_policy', return_value=decision), \
             patch('app.services.patient_record_facts_storage.facts_enabled', return_value=enabled):
            return resolve_public_run_target(MagicMock(), 's', user_id='u')

    def test_paused_required_capability_blocks_before_start(self):
        result = self.target(self.version(), False)
        self.assertFalse(result['can_run'])
        self.assertEqual(result['block_reason'], 'PATIENT_RECORD_FACTS_PAUSED')
        self.assertIn('只读原文', result['block_message'])
        self.assertEqual(result['version']['skill_version_id'], 'v')

    def test_original_only_and_unrelated_versions_are_available(self):
        self.assertTrue(self.target(self.version(original=True),False)['can_run'])
        self.assertTrue(self.target(self.version(),True)['can_run'])
        self.assertTrue(self.target(dict(runtime_mode='default'),False)['can_run'])

    def test_selected_records_use_actual_snapshot_readiness_even_while_generation_is_paused(self):
        from app.services import patient_record_run_context as contexts
        actor=object(); selected={'encounter_id':'e','version_id':'record-v1'}
        with patch.object(contexts,'load_user',return_value=actor), \
             patch.object(contexts.access,'version',return_value=selected), \
             patch.object(contexts,'authorized_version',return_value=(selected,{'parse_run_id':'parse'})), \
             patch.object(contexts.facts,'facts_enabled',return_value=False), \
             patch.object(contexts.facts,'current_selection',return_value={'generation': {'generation_id':'ready'}}) as facts:
            conn = object()
            self.assertIsNone(contexts.version_prerequisite(self.version(),conn=conn,record_version_ids=['record-v1'],user_id='u'))
            facts.assert_called_once_with(conn, selected, {'parse_run_id':'parse'}, light=True)
            facts.return_value={'generation': None}
            block=contexts.version_prerequisite(self.version(),conn=object(),record_version_ids=['record-v1'],user_id='u')
            self.assertEqual(block['code'],'PATIENT_RECORD_FACTS_PAUSED')
            contexts.facts.facts_enabled.return_value=True
            self.assertEqual(contexts.version_prerequisite(self.version(),conn=object(),record_version_ids=['record-v1'],user_id='u')['code'],'PATIENT_RECORD_FACTS_NOT_READY')
            facts.side_effect = ValueError('medication_generation_scope_mismatch')
            self.assertEqual(contexts.version_prerequisite(self.version(),conn=object(),record_version_ids=['record-v1'],user_id='u')['code'],
                             'PATIENT_RECORD_FACTS_SCOPE_MISMATCH')


class SourceRequirement(unittest.TestCase):
    """A skill that reads structured source rows states its input need before launch."""
    SKILL = dict(skill_id='s', skill_version_id='sv', runtime_mode='deep_agent',
        input_schema_json={'fields':[dict(key='encounter',type='encounter',required=True)]},
        authoring_meta_json={'form_source':{'runtime_bridge':True}})
    RECORDS = {
        'his-v3': dict(version_id='his-v3', source_kind='mda_medcase', uploaded_by='owner',
                       source_metadata_json={'directory_types_version':'mda-source-types/v3'}),
        'his-v2': dict(version_id='his-v2', source_kind='mda_medcase', uploaded_by='owner',
                       source_metadata_json={'directory_types_version':'mda-source-types/v2'}),
        'his-old': dict(version_id='his-old', source_kind='mda_medcase', uploaded_by='owner',
                        source_metadata_json={'mapping_version':'mda-rows/v1'}),
        'pdf-1': dict(version_id='pdf-1', source_kind='pdf', uploaded_by='owner', source_metadata_json=None),
        'pdf-2': dict(version_id='pdf-2', source_kind='pdf', uploaded_by='owner', source_metadata_json=None),
    }

    def check(self, ids, *, user='u', collection='record_source_rows', skill=None, refreshable=True, prerequisite=False):
        from app.services import patient_record_run_context as contexts
        actor = MagicMock(user_id=user, role='admin')
        contract = {'object_collection': collection} if collection else None
        with patch.object(contexts, 'load_user', return_value=actor), \
             patch.object(contexts.access, 'version', side_effect=lambda conn, vid, who: self.RECORDS[vid]), \
             patch('app.services.check_items_contract.declaration', return_value=contract), \
             patch('app.services.patient_record_report_presentation.record_identity',
                   side_effect=lambda conn, vid: {'label': f'病案号 {vid} · 2026-01-01 入院'}), \
             patch.object(contexts, 'version_requires_facts', return_value=False):
            if prerequisite:
                return contexts.version_prerequisite(skill or self.SKILL, conn=object(), record_version_ids=ids, user_id=user)
            return contexts.source_requirement(object(), skill or self.SKILL, ids, user_id=user, refreshable=refreshable)

    def test_uploaded_pdf_is_rejected_before_start_in_plain_words(self):
        from app.services.patient_record_run_context import SOURCE_UNSUPPORTED
        block = self.check(['pdf-1'], prerequisite=True)
        self.assertEqual(block['code'], SOURCE_UNSUPPORTED)
        self.assertIn('上传的 PDF 病历', block['message'])
        self.assertIn('院内系统导入', block['message'])
        self.assertNotIn('病案号', block['message'])
        self.assertNotRegex(block['message'], r'[a-z]+_[a-z]+')

    def test_batch_selection_names_each_record_to_remove(self):
        message = self.check(['his-v3', 'pdf-1', 'pdf-2'])['message']
        self.assertIn('有 2 份是上传的 PDF 病历', message)
        self.assertIn('病案号 pdf-1 · 2026-01-01 入院', message)
        self.assertIn('病案号 pdf-2 · 2026-01-01 入院', message)
        self.assertNotIn('病案号 his-v3', message)
        self.assertIn('请去掉这几份后再运行', message)
        self.assertIn('请去掉这份', self.check(['his-v3', 'pdf-1'])['message'])

    def test_whole_unsupported_selection_is_counted_not_listed(self):
        message = self.check(['pdf-1', 'pdf-2'])['message']
        self.assertIn('所选的 2 份病历都是上传的 PDF 病历', message)
        self.assertNotIn('病案号', message)

    def test_early_import_blocks_other_accounts_but_not_the_importer_before_refresh(self):
        for vid in ('his-old', 'his-v2'):
            with self.subTest(vid=vid):
                block = self.check(['his-v3', vid])
                self.assertIn('有 1 份是早期导入的版本', block['message'])
                self.assertIn(f'病案号 {vid}', block['message'])
                self.assertIn('原导入账号', block['message'])
                # The importer's launch refreshes the record first (prerun refresh).
                self.assertIsNone(self.check([vid], user='owner'))
                # Launch-time gates run after that refresh, so nobody is exempt there.
                self.assertIn('早期导入', self.check([vid], user='owner', refreshable=False)['message'])

    def test_reviewed_imports_and_other_skills_are_unaffected(self):
        self.assertIsNone(self.check(['his-v3']))
        self.assertIsNone(self.check(['pdf-1'], collection='medication_entries'))
        self.assertIsNone(self.check(['pdf-1'], collection=None))
        # Without the inspected-scope bridge only the record source matters.
        plain = {**self.SKILL, 'authoring_meta_json': {}}
        self.assertIsNone(self.check(['his-old'], skill=plain))
        self.assertIsNotNone(self.check(['pdf-1'], skill=plain))

    def test_mixed_problems_are_both_explained(self):
        message = self.check(['his-v3', 'pdf-1', 'his-old'])['message']
        self.assertIn('上传的 PDF 病历', message)
        self.assertIn('早期导入的版本', message)

    def test_launch_binding_is_the_hard_gate(self):
        import json
        from fastapi import HTTPException
        from contextlib import ExitStack
        from app.services import patient_record_run_context as contexts
        frozen = {'options_json': json.dumps({'_packet_execution': {'object_collection': 'record_source_rows'}})}
        def rows(conn, sql, params=None):
            return frozen if 'options_json' in sql else self.SKILL if 'skill_versions' in sql else {'skill_version_snapshot_json': '{}'}
        directory = {'structure_id': 's', 'items': [{'document_id': 's:0'}], 'document_structure': {'status': 'complete'}}
        for record, code in (('pdf-1', contexts.SOURCE_UNSUPPORTED), ('his-old', contexts.SOURCE_UNSUPPORTED), ('his-v3', None)):
            with self.subTest(record=record), ExitStack() as stack:
                stack.enter_context(patch.object(contexts, 'host_user', return_value=MagicMock(user_id='owner', role='admin')))
                stack.enter_context(patch.object(contexts, 'authorized_version', return_value=(dict(self.RECORDS[record], document_id='d', file_id='f', file_sha256='h', revision=1), {'parse_run_id': 'p'})))
                stack.enter_context(patch.object(contexts, 'fetch_one', side_effect=rows))
                stack.enter_context(patch('app.services.check_items_contract.declaration',
                                          return_value={'object_collection': 'record_source_rows'}))
                stack.enter_context(patch.object(contexts.structures, 'directory', return_value=directory))
                stack.enter_context(patch.object(contexts.facts, 'current_selection', return_value={'generation': None}))
                stack.enter_context(patch.object(contexts, 'facts_required', return_value=False))
                stack.enter_context(patch.object(contexts.chat, 'page_manifest', return_value=[]))
                stack.enter_context(patch('app.services.patient_record_runtime_source.source_context', return_value={}))
                insert = stack.enter_context(patch.object(contexts, 'execute'))
                if code is None:
                    self.assertEqual(contexts.bind_run(None, 'r', 'e', record)['object_collection'], 'record_source_rows')
                    insert.assert_called_once()
                    continue
                with self.assertRaises(HTTPException) as error:
                    contexts.bind_run(None, 'r', 'e', record)
                self.assertEqual(error.exception.status_code, 409)
                self.assertEqual(error.exception.detail['code'], code)
                self.assertNotIn('病案号', error.exception.detail['message'])
                insert.assert_not_called()

    def test_batch_is_rejected_before_any_child_with_named_records(self):
        from fastapi import HTTPException
        from contextlib import ExitStack
        from app.services import batch_check_service as batch
        from app.services import general_workflow_v2_service as workflow
        from app.services import workflow_v2_encounter_input as inputs
        from app.services import patient_record_publish_service as publish
        from app.services import patient_record_run_context as contexts
        definition = {'nodes':[{'id':'check_records','config':{'body':{'nodes':[{'config':{'input_mapping':{}}}]}}}]}
        frozen = dict(skill_id='s', skill_version_id='sv', content_hash='hash')
        block = {'code': contexts.SOURCE_UNSUPPORTED, 'message': '所选病历中有 1 份是上传的 PDF 病历：病案号 X'}
        with ExitStack() as stack:
            stack.enter_context(patch.object(batch, 'fixed_batch_child', return_value=frozen))
            stack.enter_context(patch.object(batch, 'fetch_one', side_effect=[dict(user_id='u', skill_version_id='wrapper'),
                                                                              {'skill_id':'s'}, {'is_published':1}]))
            stack.enter_context(patch.object(workflow, 'coerce_workflow_v2_start_inputs', return_value={}))
            stack.enter_context(patch.object(workflow, 'workflow_v2_hashes', return_value={}))
            stack.enter_context(patch.object(inputs, 'resource_start_inputs', return_value={'encounters':[
                {'encounter_id':'e1','version_id':'his-v3'}, {'encounter_id':'e2','version_id':'pdf-1'}]}))
            stack.enter_context(patch.object(publish, 'version_fingerprint', return_value='hash'))
            stack.enter_context(patch.object(batch, 'child_wait_budget', return_value=10))
            stack.enter_context(patch.object(batch, 'batch_concurrency', return_value=1))
            stack.enter_context(patch.object(batch.launch, 'eligible_child', return_value=self.SKILL))
            stack.enter_context(patch.object(contexts, 'fetch_one', return_value=dict(user_id='u',role='member',is_active=True)))
            stack.enter_context(patch.object(contexts.access, 'encounter', side_effect=lambda conn, identity, user: dict(encounter_id=identity)))
            stack.enter_context(patch.object(contexts.access, 'version', side_effect=lambda conn, identity, user:
                dict(encounter_id={'his-v3':'e1','pdf-1':'e2'}[identity],status='active')))
            stack.enter_context(patch.object(contexts.versions, 'resolve', side_effect=lambda conn, identity: identity))
            requirement = stack.enter_context(patch.object(contexts, 'source_requirement', return_value=block))
            create = stack.enter_context(patch.object(batch.launch, 'create_child'))
            insert = stack.enter_context(patch.object(batch.store, 'insert'))
            with self.assertRaises(HTTPException) as error:
                batch.freeze_batch_if_eligible(MagicMock(), 'r', definition, {}, user_id='u')
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(error.exception.detail, block)
        requirement.assert_called_once()
        self.assertEqual(requirement.call_args.args[2], ['his-v3', 'pdf-1'])
        self.assertIs(requirement.call_args.kwargs['refreshable'], False)
        create.assert_not_called()
        insert.assert_not_called()


class StreamBatchLaunchGate(unittest.TestCase):
    """The public streaming batch launch freezes (and so checks) before its parent run commits."""
    DEFINITION = {'format': 'general_workflow_v2', 'nodes': []}
    INPUTS = {'encounters': [{'encounter_id': 'record', 'version_id': 'pdf-1'}]}

    def launch(self, purpose, *, published=True, gate=None):
        import asyncio, json, socket
        from contextlib import ExitStack
        from app.services import skill_run_service as streams
        version = {'skill_id': 'wrapper', 'skill_version_id': 'wrapper-v', 'runtime_mode': 'workflow',
                   'is_published': 1 if published else 0, 'compiled_dsl_json': json.dumps(self.DEFINITION)}
        conn = MagicMock()
        with ExitStack() as stack:
            stack.enter_context(patch.object(socket.socket, 'connect', side_effect=AssertionError('network disabled')))
            for name, value in {
                'app.services.general_task_service._validate_launch_contract_runtime_files': None,
                'app.services.patient_record_skill_input.parse_input': (self.INPUTS, None),
                'app.services.skill_reference_scope_service.freeze': ([], []),
                'app.services.general_workflow_v2_service.workflow_v2_start_fields': [{'key': 'encounters', 'type': 'list<encounter>'}],
                'app.services.general_task_service._build_file_role_context': {},
                'app.services.general_task_service._resolve_execution_protocol': 'tool_runtime_v1',
                'app.services.auth_service.get_user_by_id': {},
                'app.services.general_workflow_v2_service.coerce_workflow_v2_start_inputs': self.INPUTS,
                'app.services.general_task_service.freeze_packet_run_options': None,
                'app.services.general_task_service.build_skill_version_snapshot': {},
                'app.services.skill_run_service.resolve_eligible_version_bindings': [],
                'app.services.launch_contract_service.freeze_encounter_supplements': [],
                'app.services.content_deployment_service.capture_content_release_run_proof': None,
                'app.services.material_blocks.templates.assert_template_selection': None,
            }.items():
                stack.enter_context(patch(name, return_value=value))
            stack.enter_context(patch.object(streams, 'execute'))
            freeze = stack.enter_context(patch('app.services.batch_check_service.freeze_batch_if_eligible',
                                               side_effect=gate))

            async def run():
                _, stream = await streams.stream_skill_run(conn, {'skill_id': 'wrapper', 'skill_name': 'batch'}, version,
                    user_id='u', is_admin=False, inputs=self.INPUTS, run_purpose=purpose)
                await stream.aclose()  # Never execute the workflow or a model.
            try:
                asyncio.run(run())
                error = None
            except Exception as exc:  # noqa: BLE001 - asserted below
                error = exc
        return error, freeze, conn

    def test_production_stream_rejects_before_parent_commit(self):
        from fastapi import HTTPException
        block = {'code': 'PATIENT_RECORD_SOURCE_UNSUPPORTED', 'message': '所选病历是上传的 PDF 病历。'}
        error, freeze, conn = self.launch('production_review', gate=HTTPException(409, block))
        self.assertIsInstance(error, HTTPException)
        self.assertEqual((error.status_code, error.detail), (409, block))
        freeze.assert_called_once()
        conn.commit.assert_not_called()

    def test_valid_production_and_studio_streams_keep_their_launch(self):
        for purpose in ('production_review', 'studio_eval'):
            with self.subTest(purpose=purpose):
                error, freeze, conn = self.launch(purpose, gate=lambda *a, **k: None)
                self.assertIsNone(error)
                freeze.assert_called_once()
                conn.commit.assert_called()
        # Same condition as the runtime's own freeze: an unpublished non-Studio version is not frozen here.
        error, freeze, _ = self.launch('production_review', published=False, gate=lambda *a, **k: None)
        self.assertIsNone(error)
        freeze.assert_not_called()
