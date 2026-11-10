"""Business evidence safety boundaries; synthetic fixtures, no live traffic."""
from tests.support import test_env  # noqa: F401
from contextlib import contextmanager
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('business_evidence', ROOT/'tasks/b2-bizacc/collect_admin_evidence.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class BusinessEvidenceTests(unittest.TestCase):
    def test_only_original_admin_real_preview_can_be_collected(self):
        actor=dict(role='admin',user_id='admin-1')
        run=dict(user_id='admin-1',caller_is_admin=1,run_purpose='studio_eval',runtime_mode='deep_agent',
            execution_protocol='tool_runtime_v1',options_json=dict(_source='skill_studio_preview',
                _packet_execution=dict(mode='per_check_packet/v2')))
        self.assertEqual(tool.run_identity(run,actor),run['options_json'])
        for field,value in [('user_id','other'),('caller_is_admin',0),('run_purpose','production_review'),
                            ('runtime_mode','mock'),('execution_protocol','other'),
                            ('options_json',dict(_source='manual'))]:
            with self.subTest(field=field),self.assertRaises(tool.legacy.Stop):
                tool.run_identity(dict(run,**{field:value}),actor)
        with self.assertRaises(tool.legacy.Stop):
            tool.run_identity(run,dict(actor,role='member'))
        scoped=deepcopy(run)
        scoped['options_json']['_packet_execution']['source_rows']=dict(selections=[dict(data_types=['MEDICATION','V_MEDICATION'])])
        tool.run_identity(scoped,actor,'medication')
        with self.assertRaisesRegex(tool.legacy.Stop,'run_author_domain_mismatch'):
            tool.run_identity(scoped,actor,'laboratory')

    def test_api_get_only_no_redirect_remote_proxy_or_write_path(self):
        for base in ['https://example.test/api/v1','http://192.0.2.1/api/v1',
                     'http://127.0.0.1:8000/api/v1?x=1','http://secret@127.0.0.1:8000/api/v1']:
            with self.subTest(base=base),self.assertRaises(tool.legacy.Stop): tool.ReadAPI(base,'synthetic')
        api=tool.ReadAPI('http://127.0.0.1:8000/api/v1','synthetic-secret')
        with patch.object(api.opener,'open') as opened:
            for path in ['/skill-editor/s/versions/v/preview-stream','/auth/login','/kb/repair',
                         '/skill-editor/previews/id/cancel','//example.test','/auth/me?write=1']:
                with self.subTest(path=path),self.assertRaises(tool.legacy.Stop): api.get(path)
            opened.assert_not_called()
            response=MagicMock()
            response.__enter__.return_value.read.return_value=b'{"success":true,"data":{"role":"admin"}}'
            opened.return_value=response
            self.assertEqual(api.get('/auth/me'),dict(role='admin'))
            request=opened.call_args.args[0]
            self.assertEqual(request.get_method(),'GET')
            self.assertIsNone(request.data)
            self.assertNotIn('synthetic-secret',json.dumps(api.transcript))
        with self.assertRaisesRegex(tool.legacy.Stop,'api_redirect_forbidden'):
            tool.NoRedirect().redirect_request(None,None,302,'',None,'http://example.test')

    def test_readonly_connection_matches_actual_scope_and_rolls_back_on_failure(self):
        settings=SimpleNamespace(pg_dsn='postgresql://offline@127.0.0.1:5432/pharmacy_review',
                                 storage_root=Path('/tmp/business').resolve())
        scope=dict(pg_host='127.0.0.1',pg_port=5432,pg_database='pharmacy_review',storage_root=str(settings.storage_root))
        for field,value in [('pg_host','127.0.0.2'),('pg_port',5433),('pg_database','other'),('storage_root','/other')]:
            with self.subTest(field=field),self.assertRaises(tool.legacy.Stop):
                tool.connection_factory(settings,dict(scope,**{field:value}))
        with self.assertRaises(tool.legacy.Stop):
            tool.connection_factory(SimpleNamespace(pg_dsn=settings.pg_dsn+'?hostaddr=192.0.2.1',
                                                   storage_root=settings.storage_root),scope)
        conn=MagicMock()
        conn.execute.return_value.fetchone.return_value=dict(db='pharmacy_review',ro='on')
        with patch('psycopg.connect') as connect:
            connect.return_value.__enter__.return_value=conn
            with self.assertRaisesRegex(RuntimeError,'synthetic'):
                with tool.connection_factory(settings,scope)(): raise RuntimeError('synthetic')
            self.assertIn('default_transaction_read_only=on',connect.call_args.kwargs['options'])
            from psycopg.conninfo import conninfo_to_dict
            self.assertEqual(conninfo_to_dict(connect.call_args.args[0])['hostaddr'],'127.0.0.1')
            conn.rollback.assert_called_once()
            self.assertTrue(all(c.args[0].startswith('SELECT ') for c in conn.execute.call_args_list))

    def test_usage_query_is_bounded_to_existing_run_ids(self):
        conn=MagicMock();conn.execute.return_value.fetchall.return_value=[]
        usage=tool.legacy.usage_snapshot(conn,run_ids=['parent','child'])
        self.assertEqual(usage['run_count'],0)
        for call in conn.execute.call_args_list:
            self.assertIn('WHERE run_id=ANY(%s)',call.args[0])
            self.assertEqual(call.args[1],(['parent','child'],))
        with self.assertRaisesRegex(tool.legacy.Stop,'explicit_run_ids_required'):
            tool.legacy.usage_snapshot(conn,run_ids=[])

    def test_token_is_read_from_owner_only_file_or_hidden_prompt(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'token'
            path.write_text('synthetic-token');path.chmod(0o600)
            self.assertEqual(tool.read_token(str(path)),'synthetic-token')
            path.chmod(0o644)
            with self.assertRaisesRegex(tool.legacy.Stop,'token_file_must_be_owner_only'):
                tool.read_token(str(path))
        with patch.object(tool.getpass,'getpass',return_value='synthetic-token'), \
             patch.object(tool.sys.stdin,'isatty',return_value=True):
            self.assertEqual(tool.read_token(None),'synthetic-token')

    def test_collector_cannot_send_even_through_inherited_call_interface(self):
        collector=tool.BusinessCollector.__new__(tool.BusinessCollector)
        collector.reader=MagicMock()
        for method,path in [('POST','/skill-editor/s/versions/v/preview-stream'),
                            ('PUT','/general-authoring/forms/form'),('POST','/skill-editor/previews/run/cancel')]:
            with self.subTest(method=method,path=path),self.assertRaises(tool.legacy.Stop):
                collector.call(method,path)
        collector.reader.get.assert_not_called()

    def test_successful_run_with_failed_evidence_checks_cannot_publish_success(self):
        with TemporaryDirectory() as directory:
            collector=tool.BusinessCollector.__new__(tool.BusinessCollector)
            collector.domain='medication'
            collector.actor=dict(role='admin',user_id='admin')
            collector.reader=SimpleNamespace(transcript=[])
            collector.repository_root=Path(directory)
            collector.output_root=Path(directory)/'evidence'
            collector.state=dict(sample='synthetic',run_id='run',run_status='success',full_success=False)
            record=collector.publish()
            self.assertEqual(record['status'],'evidence_incomplete')
            collector.state['full_success']=True
            self.assertEqual(collector.publish()['status'],'success')

    def test_existing_run_adapter_collects_manifests_seals_and_report_without_starting(self):
        """Synthetic DB/API fixture; exercises the shared collector, no sockets."""
        actor=dict(role='admin',user_id='admin')
        encounter=dict(encounter_id='encounter',version_id='record-version')
        route=dict(model_name='qwen3.6-35b-a3b')
        frozen=dict(mode='per_check_packet/v2',content_hash='saved-hash',checks=[{'id':'check'}],
            source_rows=dict(selections=[dict(data_types=['MEDICATION'])]),
            route_identity=route,runtime_config={},capacity_contract={},extract_profile={},references=[])
        report=dict(encounter_ref=encounter,completion=dict(expected_pairs=2,resolved_pairs=2))
        audit=dict(run_id='run',prompt_tokens=20,completion_tokens=30,generation_params_json={},
                   model_name='qwen3.6-35b-a3b')
        run=dict(run_id='run',skill_id='skill',skill_version_id='version',user_id='admin',
            caller_is_admin=1,run_purpose='studio_eval',runtime_mode='deep_agent',execution_protocol='tool_runtime_v1',
            status='success',parent_run_id=None,inputs_json=dict(general_input=dict(encounter=encounter)),
            options_json=dict(_source='skill_studio_preview',_packet_execution=frozen,
                _packet_v2_preparation=dict(preparation=dict(preparation_ref=dict(preparation_key='prep')))),
            output_object_json=report)
        version=dict(authoring_meta_json=dict(form_source=dict(form_draft_id='form',candidate_hash='compiled')))
        form=dict(revision=3,generation_json=dict(generations=[dict(apply_result=dict(version_id='version'),candidate={})]))
        manifest=dict(manifest_hash='manifest')
        stage=dict(item_key='packet',profile='per_check_packet/v2',parent_run_id='run',status='success',attempt=1,
            frozen_input_json=dict(request={}),attempts_json=[],
            result_json=dict(submission=dict(output_object=dict(requests=dict(request=dict(request_id='request',manifest=manifest))))))
        sql_calls=[]
        def execute(sql,params=()):
            sql_calls.append((sql,params))
            self.assertTrue(sql.startswith(('SELECT ','WITH RECURSIVE ')))
            if 'FROM skill_versions' in sql: rows=[version]
            elif 'FROM encounter_versions' in sql: rows=[dict(encounter_id='encounter',file_sha256='file')]
            elif 'FROM authoring_form_drafts' in sql: rows=[form]
            elif 'WITH RECURSIVE' in sql: rows=[dict(run_id='run')]
            elif 'SELECT DISTINCT' in sql: rows=[dict(model_name=route['model_name'],api_base='https://approved.test/v1')]
            elif 'FROM llm_call_audit' in sql: rows=[audit]
            elif 'FROM workflow_v2_iteration_items' in sql: rows=[stage]
            elif 'FROM record_narrative_preparations' in sql:
                rows=[dict(result_json=dict(run_id='run',submission={}),plan_json=dict(plan_hash='plan'))]
            elif 'FROM general_runs' in sql: rows=[run]
            else: self.fail('unexpected query')
            return SimpleNamespace(fetchone=lambda:deepcopy(rows[0]),fetchall=lambda:deepcopy(rows))
        @contextmanager
        def connection(): yield SimpleNamespace(execute=execute)
        reader=MagicMock();reader.transcript=[]
        reader.get.side_effect=lambda path: [dict(skill_version_id='version')] if path.endswith('/versions') else (
            dict(status='success',output_object=deepcopy(report)) if '/previews/' in path else {})
        with TemporaryDirectory() as directory, \
             patch('app.services.patient_record_publish_service.version_fingerprint',return_value='saved-hash'), \
             patch('app.services.patient_record_runtime_source.snapshot_material',return_value=(dict(manifest={},parse_run_id='parse'),{})), \
             patch('app.services.patient_record_snapshots.enumerate_source_rows',return_value=dict(objects={'a':{},'b':{}},identity={})), \
             patch('app.services.authoring_form_assembler.form_candidate_hash',return_value='compiled'), \
             patch('app.services.common_result_exit_service.verify_submission',return_value=True), \
             patch('app.services.per_check_packet_service.packet_seal_input',return_value={}), \
             patch('app.services.packet_v2_input.validate_manifest'), \
             patch('app.services.packet_layered_evidence.validate_saved'):
            collector=tool.BusinessCollector('medication','run',actor,reader,connection,Path(directory)/'evidence')
            collector.repository_root=Path(directory)
            collector.collect(connection=connection,run_ids=collector.run_ids)
            result=collector.publish()
            self.assertEqual(result['status'],'success')
            self.assertTrue(all(result[k] for k in tool.prepare.RUN_FIELDS))
            self.assertEqual(set(result['evidence_refs']),set(tool.prepare.CATEGORIES))
            self.assertTrue(collector.state['report_readback_verified'])
            self.assertTrue(collector.state['preparation_aggregate_seal_verified'])
            # A successful execution with a different source denominator must
            # remain incomplete even though its API status is still success.
            collector.state['source_preview']['item_count']=3
            collector.collect(connection=connection,run_ids=collector.run_ids)
            self.assertEqual(collector.publish()['status'],'evidence_incomplete')
            self.assertTrue(all(c.args[0].startswith(('/patient-records/','/skills/','/skill-editor/previews/'))
                                for c in reader.get.call_args_list))


if __name__ == '__main__':
    unittest.main()
