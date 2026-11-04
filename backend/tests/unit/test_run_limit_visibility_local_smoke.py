"""Live-smoke configuration/selection policy; no live config, DB or model calls."""
from tests.support import test_env  # noqa: F401
from contextlib import redirect_stdout
import importlib.util
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch


path = Path(__file__).resolve().parents[3] / 'scripts/run_limit_visibility_local_smoke.py'
spec = importlib.util.spec_from_file_location('limitvis_local_smoke', path)
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


class LocalSmokePolicyTests(unittest.TestCase):
    def test_document_service_case_constructs_the_real_registry_context_and_value_resolver(self):
        from app.services.runtime_limit_visibility import prefix_hit
        entry, = prefix_hit(key='document_extract.max_chars', original=16001, delivered=16000, maximum=16000)
        manager = MagicMock()
        with patch('app.core.database.get_conn', return_value=manager), \
                patch('app.core.database.fetch_one', side_effect=lambda conn, query, params: dict(file_id=params[0])), \
                patch('app.core.database.execute') as saved, patch('app.core.storage.get_storage'), \
                patch('app.services.upload_service.register_stored_file'), \
                patch('app.services.general_workflow_v2_executors._extract_one_document',
                    side_effect=lambda ctx, conn, file_id: ('x'*16000, dict(file_id=file_id, limit_hits=[entry]))) as extract:
            result = smoke.service_observation(SimpleNamespace(user_id='actor', is_admin=True),
                'document_extract', 'run', 'skill')
        context = extract.call_args.args[0]
        self.assertEqual(context.registry.request_id, 'limitvis-service:run')
        self.assertEqual(context.registry.run_id, 'run')
        self.assertEqual(result['observations']['delivered_chars'], 16000)
        self.assertIn('input_files_json', saved.call_args.args[1])

    def test_missing_sandbox_image_is_a_preflight_stop_without_a_pull_or_service_restart(self):
        with patch.object(smoke.subprocess, 'run', return_value=SimpleNamespace(returncode=1)) as run:
            self.assertFalse(smoke.sandbox_ready(SimpleNamespace(sandbox_backend='docker')))
        self.assertEqual(run.call_args.args[0], ['docker', 'image', 'inspect', 'skill-runtime:latest', '--format', '{{.Id}}'])
        self.assertTrue(run.call_args.kwargs['capture_output'])

    def test_material_form_declares_inline_delivery_and_does_not_gain_sandbox_from_step_wording(self):
        from app.services.authoring_form_assembler import assemble_form_candidate
        from app.services.deep_agent_tool_runtime_service import _uses_inline_result
        candidate = assemble_form_candidate(smoke.smoke_form('service'), checks=[],
            bundle_files=[dict(path='README.md', content='合成服务验收说明')], resources=[])
        spec = candidate['skill_spec']
        self.assertEqual(spec['output_schema']['result_contract']['kind'], 'text')
        self.assertTrue(_uses_inline_result(dict(output_schema=spec['output_schema'])))
        self.assertFalse(_uses_inline_result(dict(output_schema=dict(result_contract=dict(kind='file')))))
        self.assertFalse(_uses_inline_result({}))  # Undeclared legacy file bundles.

    def test_service_smoke_uses_real_dispatch_projection_and_verifies_full_offloads(self):
        from tests.unit.test_tool_runtime_dispatch_helper import FakeSandboxSession
        for count in (4001, 16001):
            with self.subTest(count=count):
                session = FakeSandboxSession()
                session.backend_name = 'synthetic-unit'
                session.execute_command = Mock(return_value=(0, 'o'*count, 'e'*2001))
                manager = MagicMock()
                manager.__enter__.return_value = session
                with patch('app.services.sandbox_backend_adapter.create_sandbox_session', return_value=manager):
                    result = smoke.service_observation(SimpleNamespace(), 'stdout_'+str(count), 'run', 'skill')
                self.assertTrue(result['observations']['stdout_offload_verified'])
                self.assertTrue(result['observations']['stderr_offload_verified'])
                self.assertFalse(result['observations']['model_called'])
                keys = {entry['limit_key'] for step in result['steps'] for entry in step.get('limit_hits') or []}
                self.assertIn('sandbox.stdout.max_chars', keys)
                self.assertIn('sandbox.stderr.max_chars', keys)

    def test_smoke_shape_survives_real_form_loading_and_prepare_gate(self):
        from app.schemas.authoring_form import AuthoringFormInput
        from app.services.authoring_form_compile_service import shape_gate_errors
        for stdout_chars in (4001, 16001):
            with self.subTest(stdout_chars=stdout_chars):
                form = smoke.smoke_form(stdout_chars)
                saved = AuthoringFormInput.model_validate_json(form.model_dump_json())
                self.assertEqual(saved.author_shape.show, 'all')
                self.assertEqual(shape_gate_errors(saved, revising=False), [])
                # Reproduce the old script: hash with the new default, then
                # parse a confirmed dict lacking show through the real loader.
                legacy = form.model_dump()
                del legacy['author_shape']['show']
                errors = shape_gate_errors(AuthoringFormInput.model_validate(legacy), revising=False)
                self.assertEqual([item['code'] for item in errors], ['form_shape_unconfirmed'])
                changed = form.model_dump()
                changed['output'] += '新增输出要求'
                self.assertTrue(shape_gate_errors(AuthoringFormInput.model_validate(changed), revising=False))

    def test_prepare_diagnostic_exports_only_known_codes_fields_and_static_messages(self):
        prepared = dict(issues=[dict(code='form_shape_unconfirmed', field_keys=['output', 'synthetic-private'],
                message_template='synthetic-private', asset_id='synthetic-private'),
            dict(code='form_contract_unavailable', field_keys=['processing'], message_template='synthetic-private'),
            dict(code='decision_confirmation_required', sections=['decision'], message_template='synthetic-private'),
            dict(code='synthetic-private', field_keys='synthetic-private')])
        diagnostic = smoke.prepare_diagnostic(dict(form_draft_id='synthetic-draft'), prepared)
        self.assertEqual(diagnostic['form_draft_id'], 'synthetic-draft')
        self.assertEqual(diagnostic['issues'][0]['field'], ['output'])
        self.assertEqual(diagnostic['issues'][2]['field'], ['decision'])
        self.assertEqual(diagnostic['issues'][3]['code'], 'unknown_prepare_issue')
        self.assertTrue(all(set(item) == {'code', 'field', 'message'} and len(item['message']) <= 80
            for item in diagnostic['issues']))
        self.assertNotIn('synthetic-private', json.dumps(diagnostic))

    def test_prepare_block_saves_and_prints_draft_diagnostic_without_generating_or_running(self):
        output = StringIO()
        with TemporaryDirectory() as directory, \
                patch.object(smoke, 'preflight', return_value={}), \
                patch('app.core.database.get_conn') as connection, \
                patch('app.services.authoring_form_service.create_form',
                    return_value=dict(form_draft_id='synthetic-draft', revision=0)), \
                patch('app.services.authoring_form_compile_service.prepare_form', return_value=dict(issues=[
                    dict(code='form_shape_unconfirmed', field_keys=['output'], message_template='synthetic-private')])), \
                patch('app.services.authoring_form_compile_service.generate_form') as generate, \
                patch('app.services.general_task_service.run_skill_sync') as run, redirect_stdout(output):
            args = SimpleNamespace(preflight=False, is_admin=True, user_id='synthetic-user',
                receipt=Path(directory) / 'receipt.json')
            with self.assertRaisesRegex(smoke.SmokeStop, '^current_form_prepare_blocked$'):
                smoke.execute(args)
            receipt = json.loads(args.receipt.read_text())
            self.assertEqual(receipt['active_form_draft_id'], 'synthetic-draft')
            self.assertEqual(receipt['prepare_blocked'], json.loads(output.getvalue()))
            self.assertEqual(receipt['runs'], [])
            self.assertNotIn('synthetic-private', args.receipt.read_text() + output.getvalue())
            connection.return_value.__enter__.return_value.commit.assert_called_once()
            generate.assert_not_called()
            run.assert_not_called()

    def test_real_smoke_rejects_inherited_test_mode_and_test_isolation(self):
        for env, isolated in (({'YXDP2_TEST_MODE':'1'},False), ({},True)):
            with self.subTest(env=env,isolated=isolated), self.assertRaises(smoke.SmokeStop):
                smoke.assert_live_mode(env,isolated=isolated)
        env={}
        smoke.assert_live_mode(env,isolated=False)
        self.assertEqual(env,{})  # Never forces/clears test mode to make a live run pass.

    def test_explicit_config_root_delegates_to_application_loader_without_opening_files(self):
        config=SimpleNamespace(_load_env_file=Mock())
        smoke.apply_config_root(config,None)
        config._load_env_file.assert_not_called()
        root=smoke.ROOT.parent / 'yxdp2'
        smoke.apply_config_root(config,root)
        self.assertEqual([call.args[0] for call in config._load_env_file.call_args_list],
            [root / '.env',root / 'backend' / '.env'])

    def test_local_configuration_still_rejects_test_db_and_remote_hostaddr(self):
        for dsn, expected in (
                ('postgresql://127.0.0.1/business',(True,True)),
                ('postgresql://127.0.0.1/business_test',(True,False)),
                ('host=localhost hostaddr=192.0.2.1 dbname=business',(False,True)),
                ('dbname=business',(True,True))):
            with self.subTest(dsn=dsn):
                self.assertEqual(smoke.local_business_postgres(dsn,{}),expected)
        self.assertEqual(smoke.local_business_postgres('dbname=business',{'PGHOST':'192.0.2.1'}),(False,True))

    def test_default_selection_excludes_whole_family_and_keeps_enabled_chat_order(self):
        rows=[dict(model_id='blocked',model_name='MiniMax-M2.5',capabilities=['chat']),
            dict(model_id='vision',model_name='synthetic-vision',capabilities=['vision']),
            dict(model_id='default',model_name='synthetic-chat',capabilities=['chat']),
            dict(model_id='other',model_name='synthetic-other',capabilities=['chat'])]
        self.assertEqual(smoke.choose_execution_model(rows)['model_id'],'default')
        self.assertEqual(smoke.choose_execution_model(rows,'other')['model_id'],'other')
        self.assertIsNone(smoke.choose_execution_model(rows,'missing'))
        with self.assertRaises(smoke.SmokeStop):
            smoke.choose_execution_model(rows,'blocked')
        self.assertFalse(smoke.smoke_model_allowed(dict(model_name='synthetic-chat',api_base='https://minimax.invalid/v1')))

    def test_preflight_exports_only_boolean_health_and_selected_ids(self):
        output=StringIO()
        with redirect_stdout(output):
            report=smoke.emit_preflight(dict(settings_loaded=True,ready=False,
                user_id='actor',execution_model_id='model',api_key='synthetic-private',
                pg_dsn='synthetic-private',catalog_revision='not-exported',asset_count=12))
        self.assertEqual(json.loads(output.getvalue()),{'preflight':report})
        self.assertEqual(set(report),set(smoke.PREFLIGHT_FLAGS)|{'user_id','execution_model_id'})
        self.assertTrue(all(type(report[key]) is bool for key in smoke.PREFLIGHT_FLAGS))
        self.assertNotIn('synthetic-private',output.getvalue())
        self.assertNotIn('not-exported',output.getvalue())

    def test_existing_local_docker_context_is_inspected_without_requiring_host_env(self):
        result=SimpleNamespace(returncode=0,stdout='unix:///synthetic/docker.sock\n')
        with patch.dict(os.environ,{},clear=True), patch.object(smoke.subprocess,'run',return_value=result) as run:
            self.assertTrue(smoke.local_sandbox(SimpleNamespace(sandbox_backend='docker')))
            self.assertEqual(run.call_args.args[0],
                ['docker','context','inspect','--format','{{.Endpoints.docker.Host}}'])
            self.assertTrue(run.call_args.kwargs['capture_output'])
        with patch.dict(os.environ,{'DOCKER_HOST':'tcp://192.0.2.1:2375'},clear=True):
            self.assertFalse(smoke.local_sandbox(SimpleNamespace(sandbox_backend='docker')))


if __name__ == '__main__':
    unittest.main()
