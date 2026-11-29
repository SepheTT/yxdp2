"""Ordinary async launch must execute its persisted host-owned options."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack, nullcontext
from copy import deepcopy
from unittest.mock import MagicMock, patch
from types import SimpleNamespace
import json
import unittest

from app.services import general_task_service as tasks
from tests.unit import test_packet_v2_pg as fixture
from tests.support.packet_v2 import frozen


class DispatchReached(BaseException):
    """Stop at the executor boundary without writing a synthetic result."""


class SavedOptionsDispatch(unittest.TestCase):
    def test_all_async_branches_use_saved_options_instead_of_request(self):
        saved = dict(_packet_execution=frozen(),
                     _table_object_binding=dict(parent_run_id='parent', item_key='item'),
                     _workflow_inputs=dict(input='saved'), kb_scope=dict(doc_ids=['frozen-doc']))
        for mode, fmt, target in [
            ('deep_agent', '', 'app.services.general_task_service._execute_deep_agent'),
            ('default', '', 'app.services.general_task_service._build_skill_runtime_tools'),
            ('workflow', 'general_workflow_v2', 'app.services.general_workflow_v2_runtime.execute_general_workflow_v2'),
            ('workflow', 'general_workflow_v1', 'app.services.general_workflow_runtime.execute_general_workflow'),
        ]:
            with self.subTest(mode=mode, format=fmt), ExitStack() as stack:
                version = dict(skill_id='synthetic-skill', skill_version_id='synthetic-version',
                               runtime_mode=mode, compiled_dsl_json=dict(format=fmt))
                row = dict(options_json=json.dumps(saved), run_purpose='studio_eval',
                           file_role_context_snapshot=json.dumps(dict(system='synthetic context')))
                stack.enter_context(patch.object(tasks, 'get_conn', return_value=nullcontext(MagicMock())))
                stack.enter_context(patch.object(tasks, 'run_heartbeat_sync', return_value=nullcontext()))
                stack.enter_context(patch.object(tasks, 'fetch_one', side_effect=[dict(run_id='synthetic-run'), row]))
                stack.enter_context(patch.object(tasks, 'append_general_run_event'))
                stack.enter_context(patch.object(tasks, '_enrich_version_with_skill_metadata', return_value=version))
                stack.enter_context(patch('app.services.per_check_packet_contract.require_packet_executor'))
                stack.enter_context(patch('app.services.per_check_packet_contract.packet_enabled', return_value=False))
                stack.enter_context(patch('app.services.record_per_object_fanout.enabled', return_value=False))
                stack.enter_context(patch('app.services.general_workflow_v2_service.require_workflow_v2_enabled'))
                executor = stack.enter_context(patch(target, side_effect=DispatchReached))
                with self.assertRaises(DispatchReached):
                    tasks._run_task('synthetic-run', dict(options=dict(
                        _packet_execution={'forged': True}, _table_object_binding={'forged': True},
                        _workflow_inputs={'input': 'forged'}, kb_scope={'doc_ids': ['forged-doc']})), version)
                if fmt == 'general_workflow_v1':
                    self.assertEqual(executor.call_args.kwargs['workflow_inputs'], saved['_workflow_inputs'])
                else:
                    self.assertEqual(executor.call_args.kwargs['runtime_options'], saved)

    def test_saved_packet_identity_and_integrity_are_rechecked(self):
        options = dict(_packet_execution=frozen())
        for run_id, version_id, damage in [
            ('another-run', 'synthetic-version', False),
            ('synthetic-run', 'another-version', False),
            ('synthetic-run', 'synthetic-version', True),
        ]:
            with self.subTest(run_id=run_id, version_id=version_id, damage=damage):
                value = deepcopy(options)
                if damage:
                    value['_packet_execution']['checks'][0]['instruction'] = 'changed'
                with self.assertRaisesRegex(ValueError, 'packet_snapshot_identity_invalid'):
                    tasks._load_saved_run_options(dict(options_json=value), run_id=run_id, version_id=version_id)

    def test_no_frozen_request_fallback_and_decoded_options_are_detached(self):
        self.assertEqual(tasks._load_saved_run_options({}, run_id='r', version_id='v'), {})
        restored = tasks._load_saved_run_options({}, run_id='r', version_id='v', runtime_options=dict(
            _packet_execution={'forged': True}, _object_scope={'forged': True},
            _table_object_binding={'forged': True}, _runtime_input_pool={'forged': True},
            _workflow_runtime_limits={'forged': True}, _resume_attempts=99,
            _workflow_inputs={'input': 'internal resume input'}, _user_table_resume=True))
        self.assertEqual(restored, dict(_workflow_inputs={'input': 'internal resume input'}, _user_table_resume=True))
        row = dict(options_json=dict(_table_object_binding=dict(item_key='original')))
        restored = tasks._load_saved_run_options(row, run_id='r', version_id='v')
        restored['_table_object_binding']['item_key'] = 'changed'
        self.assertEqual(row['options_json']['_table_object_binding']['item_key'], 'original')

    def test_host_material_keys_are_private_and_resume_only_from_storage(self):
        from app.services.skill_result_view_service import result_reader_view
        from app.services.workspace_material_binding import KEY, LEGACY_KEY

        request = {KEY: 'injected', LEGACY_KEY: 'injected', 'options': [
            {KEY: 'injected', LEGACY_KEY: 'injected', 'public_value': 'retained'}]}
        public = {'options': [{'public_value': 'retained'}]}
        self.assertEqual(tasks.build_inputs_snapshot(options=request)['options'], public)
        self.assertEqual(result_reader_view({'trace': request}, role='admin', reader=False), {'trace': public})
        restored = tasks._load_saved_run_options(dict(options_json={KEY: {'saved': True}}),
            run_id='r', version_id='v', runtime_options=request)
        self.assertEqual(restored, {**public, KEY: {'saved': True}})
        self.assertEqual(request[KEY], 'injected')


class AsyncSavedOptionsPG(unittest.TestCase):
    setUpClass = classmethod(fixture.PacketV2PG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PacketV2PG.tearDownClass.__func__)
    connection = fixture.PacketV2PG.connection
    client = fixture.PacketV2PG.client
    upload = fixture.PacketV2PG.upload
    encounter = fixture.PacketV2PG.encounter
    readable = fixture.PacketV2PG.readable
    install_original = fixture.PacketV2PG.install_original
    preview = fixture.PacketV2PG.preview
    create_version = fixture.PacketV2PG.create_version
    seed = fixture.PacketV2PG.seed
    read = fixture.PacketV2PG.read
    freeze = fixture.PacketV2PG.freeze
    confirm = fixture.PacketV2PG.confirm
    set_rows = fixture.PacketV2PG.set_rows
    model = fixture.PacketV2PG.model
    setUp = fixture.PacketV2PG.setUp

    def test_normal_async_launch_reads_frozen_packet_for_three_domains(self):
        domains = [
            ('LONGTERM_ORDER', 'MEDICATION', 'drug_name'),
            ('FEE_DETAIL', 'CHARGE_ITEM', 'charge_name'),
            ('LABORATORY_REPORT', 'LAB_ITEM', 'item_name'),
        ]
        for source, data_type, name_field in domains:
            with self.subTest(data_type=data_type):
                self.requests = []
                self.set_rows(2, data_source=source, data_type=data_type,
                              fields={name_field: '甲'})
                self.content['output_schema']['result_contract']['source_rows']['selections'][0].update(
                    data_types=[data_type], name_field=name_field)
                self.content['skill_config']['material_plan']['fact_preparation']['source_sets'][0].update(
                    data_types=[data_type], name_field=name_field)
                self.create_version()
                with self.connection() as conn, \
                     patch.object(tasks, 'resolve_runtime_policy', return_value=dict(
                         can_run=True, skill=self.skill, version=self.version)), \
                     patch.object(tasks._EXECUTOR, 'submit') as submit:
                    launched = tasks._create_general_task_internal(conn, dict(
                        skill_id=self.sid, options=dict(_table_object_binding={'forged': True},
                            _workspace_material_binding={'forged': True},
                            options={'_workspace_material_binding': {'forged': True}}),
                        general_input=dict(encounter=dict(encounter_id=self.eid, version_id=self.vid),
                            _workspace_material_binding={'forged': True})),
                        user_id=self.owner, is_admin=True, skill_version_id=self.version_id)
                fn, run_id, payload, version = submit.call_args.args
                self.assertEqual(run_id, launched['run_id'])
                self.assertNotIn('_packet_execution', payload.get('options') or {})
                with patch.object(tasks, '_call_llm_with_tools', side_effect=self.model), \
                     patch('app.services.patient_record_models.resolve_skill_run_model',
                           return_value=SimpleNamespace(model_name='synthetic-unused')) as ordinary_route:
                    fn(run_id, payload, version)
                with self.connection() as conn:
                    row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                self.assertEqual(row['status'], 'success', row['error_text'])
                self.assertNotIn('_table_object_binding', json.loads(row['options_json']))
                self.assertNotIn('_workspace_material_binding', row['options_json'])
                self.assertNotIn('_workspace_material_binding', row['inputs_json'])
                self.assertGreater(len(self.requests), 0)
                ordinary_route.assert_not_called()
                report = json.loads(row['output_object_json'])
                self.assertEqual(report['completion']['expected_pairs'], 6)
                self.assertEqual(report['completion']['model_pairs'], 6)
                self.assertEqual(report['completion']['uncompleted_pairs'], 0)
                self.assertEqual(len(report['items']), 6)

    def test_client_packet_and_scope_still_rejected_before_launch(self):
        for key in ('_packet_execution', '_object_scope'):
            with self.subTest(key=key), self.connection() as conn, \
                 patch.object(tasks._EXECUTOR, 'submit') as submit:
                with self.assertRaisesRegex(ValueError, 'packet_options_host_owned'):
                    tasks._create_general_task_internal(conn,
                        dict(skill_id=self.sid, options={key: {'forged': True}}),
                        user_id=self.owner, is_admin=True, skill_version_id=self.version_id)
                submit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
