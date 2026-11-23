"""S5 ACL/projection contracts in the guarded random *_test schema only."""
from tests.support import test_env  # noqa: F401
import json
import copy
import unittest
from io import BytesIO
from unittest.mock import patch
from fastapi import HTTPException
from openpyxl import load_workbook
from app.services import batch_check_service as batch, workflow_v2_iteration_store as store
from app.services.batch_check_export_service import export_batch
from app.services.object_access_policy import check_object_read_access
from app.services.skill_run_router_service import get_skill_run_detail
from tests.unit import test_batch_check_s3s4_pg as fixture
from tests.unit.test_batch_check_export import report


class BatchSummaryPG(unittest.TestCase):
    setUpClass = classmethod(fixture.BatchLedgerPG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.BatchLedgerPG.tearDownClass.__func__)
    connection = fixture.BatchLedgerPG.connection
    def client(self, *args, **kwargs):
        client = fixture.BatchLedgerPG.client(self, *args, **kwargs)
        from app.api.v1.skill_runs import router
        client.app.include_router(router, prefix='/api/v1')
        return client
    upload = fixture.BatchLedgerPG.upload
    encounter = fixture.BatchLedgerPG.encounter
    readable = fixture.BatchLedgerPG.readable
    raw = fixture.BatchLedgerPG.raw
    def setUp(self):
        fixture.BatchLedgerPG.setUp(self)
        # These reports exercise a medication ledger. Freeze that same plan in
        # this summary-only fixture; the shared original-page fixture has none.
        from tests.unit.test_patient_record_material_blocks import plan
        from app.services import general_workflow_v2_service as v2
        from app.services.encounter_batch_workflow import fixed_batch_definition
        self.version['skill_config_json'] = json.dumps({'material_plan': plan()})
        with self.connection() as conn, patch.object(v2, 'require_workflow_v2_enabled'):
            conn.execute('UPDATE skill_versions SET skill_config_json=%s WHERE skill_version_id=%s',
                (self.version['skill_config_json'], self.svid))
            _, _, self.definition = v2.compile_workflow_v2_for_version(conn, parent_skill=self.skill,
                workflow_definition=fixed_batch_definition(self.version), user_id=self.owner,
                is_admin=False, freeze_dependencies=True)
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s',
                (json.dumps(self.definition), self.wrapper_id))
            self.wrapper = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.wrapper_id,)).fetchone()
        # SQL fixtures stand for an already accepted published single. D1 now
        # rechecks this prerequisite; rejection itself is covered separately.
        self.enterContext(patch('app.services.patient_record_publish_service.assert_encounter_publish_ready'))
    freeze = fixture.BatchLedgerPG.freeze

    def test_saved_version_preview_freezes_record_batch_before_stream_execution(self):
        import asyncio
        from app.services import skill_run_service as streams
        from app.services import general_task_service as tasks
        resources = [self.raw()['record'], dict(zip(('encounter_id','version_id'), self.readable()))]
        with self.connection() as conn:
            conn.execute("UPDATE skills SET visibility_scope='user' WHERE skill_id=%s", (self.sid,))
            conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s', (self.wrapper_id,))
            skill = conn.execute('SELECT * FROM skills WHERE skill_id=%s', (self.sid,)).fetchone()
            wrapper = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.wrapper_id,)).fetchone()
            with patch.object(tasks, '_execute_deep_agent') as model:
                rid, stream = asyncio.run(streams.stream_skill_run(conn, skill, wrapper, user_id=self.owner,
                    is_admin=False, inputs={'encounters':resources,'focus':''}, run_purpose='studio_eval',
                    lifecycle_enforcement='allow_non_active'))
                parent = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (rid,)).fetchone()
                self.assertIn('_batch_check', json.loads(parent['inputs_json']))
                ledger = store.items(conn, rid)
                self.assertEqual(len(ledger), len(resources))
                self.assertEqual([{k:r[k] for k in ('encounter_id','version_id')} for r in ledger], resources)
                for row in ledger:
                    child = conn.execute('SELECT skill_version_id,status FROM general_runs WHERE run_id=%s', (row['child_run_id'],)).fetchone()
                    self.assertEqual(child['skill_version_id'], self.svid)
                    self.assertEqual(child['status'], 'queued')
                model.assert_not_called()
            child_ids = [r['child_run_id'] for r in ledger]
        async def consume():
            return [chunk async for chunk in stream]
        with patch.object(streams, 'get_conn', self.connection), patch.object(tasks, 'get_conn', self.connection), \
             patch('app.services.general_workflow_v2_runtime.get_conn', self.connection), \
             patch.object(tasks, '_execute_deep_agent', return_value={'status':'success','output':'fixture',
                 'output_object':{'analysis_completion':'partial','issues':[]},'patient_record_report_active':True,'artifacts':[]}), \
             patch('app.services.batch_report_service.ensure_batch_report'):
            asyncio.run(consume())
        with self.connection() as conn:
            parent = conn.execute('SELECT inputs_json,status FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            self.assertIn('_batch_check',json.loads(parent['inputs_json']),'sync stream handoff must retain the host-frozen batch')
            self.assertEqual([r['child_run_id'] for r in store.items(conn,rid)],child_ids)
            children = conn.execute('SELECT status,error_text,error_stage FROM general_runs WHERE parent_run_id=%s',(rid,)).fetchall()
            self.assertEqual([r['status'] for r in store.items(conn,rid)],['success','success'],children)

    def save_reports(self):
        self.freeze()
        with self.connection() as conn:
            rows = store.items(conn, self.parent)
            for index, row in enumerate(rows):
                saved = report(['completed', 'partial', 'not_completed'][index], 'not_applicable' if index == 0 else 'complete')
                saved['encounter_ref'] = {k: row[k] for k in ('encounter_id', 'version_id')}
                conn.execute("UPDATE general_runs SET status='success',output_object_json=%s WHERE run_id=%s", (json.dumps(saved), row['child_run_id']))
                store.update(conn, row, status='success')
        return rows

    def test_export_uses_registered_validated_file_and_existing_download_gate(self):
        from app.services.batch_export_presentation import register_export
        from app.services.run_artifact_service import resolve_accessible_artifact_path
        self.save_reports()
        with self.connection() as conn:
            before = conn.execute('SELECT output_object_json,status FROM general_runs WHERE run_id=%s', (self.parent,)).fetchone()
            data = export_batch(conn, self.parent, user_id=self.owner)
            path = register_export(conn, self.parent, data, user_id=self.owner, role='member')
            self.assertEqual(path.read_bytes(), data)
            indexed = conn.execute('SELECT output_artifacts_json,output_object_json,status FROM general_runs WHERE run_id=%s', (self.parent,)).fetchone()
            artifacts = json.loads(indexed['output_artifacts_json'])
            self.assertEqual(len(artifacts), 1)
            self.assertEqual(resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path=artifacts[0]['path'],
                user_id=self.owner, role='member'), path)
            self.assertEqual(indexed['output_object_json'], before['output_object_json'])
            self.assertEqual(indexed['status'], before['status'])
            with patch('app.services.batch_check_service.batch_read_access', return_value=(True, 'BATCH_RECORD_ACCESS_DENIED')):
                with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                    resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path=artifacts[0]['path'], user_id=self.owner, role='member')
            register_export(conn, self.parent, data, user_id=self.owner, role='member')
            self.assertEqual(len(json.loads(conn.execute('SELECT output_artifacts_json FROM general_runs WHERE run_id=%s',
                (self.parent,)).fetchone()['output_artifacts_json'])), 1)
            with self.assertRaisesRegex(ValueError, 'INVALID_ARTIFACT_PATH'):
                resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path='../private', user_id=self.owner, role='member')

    def test_fresh_connection_reconstructs_and_xlsx_matches_canonical(self):
        self.save_reports()
        with self.connection() as conn:
            # Even with a stale parent snapshot, only the ledger/reports are used.
            conn.execute("UPDATE general_runs SET output_object_json='{}' WHERE run_id=%s", (self.parent,))
            projection = batch.summary(conn, self.parent, user_id=self.owner)
            self.assertEqual([i['status'] for i in projection['items']], ['success', 'partial', 'not_completed'])
            self.assertEqual(projection['counts']['total'], 3)
            self.assertEqual(projection['counts']['issue_count'], 3)
            self.assertEqual(projection['counts']['blocked_issue_count'], 3)
            self.assertEqual(projection['counts']['not_checked_count'], 4)
            self.assertEqual(projection['counts']['ledger_not_applicable'], 1)
            excel = load_workbook(BytesIO(export_batch(conn, self.parent, user_id=self.owner)))
            self.assertEqual(excel['逐份汇总'].max_row, 4)
            self.assertEqual(excel['逐份汇总']['G2'].value, projection['items'][0]['report_url'])
            self.assertEqual(excel['逐份汇总']['Q2'].value.count('blocked detail'), 1)
            with patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
                detail = get_skill_run_detail(conn, self.parent, user_id=self.owner, role='member', department=None, is_department_head=False)
            from app.services.skill_result_view_service import result_reader_view
            self.assertEqual(detail['analysis_result']['batch_check_summary'], result_reader_view(projection, role='member'))

    def test_historical_na_report_counts_separately_from_real_unchecked_report(self):
        rows = self.save_reports()
        with self.connection() as conn:
            for row, verdict, count in [(rows[0], 'not_applicable', 21), (rows[2], 'not_checked', 16)]:
                saved = report('not_completed')
                saved.update(encounter_ref={k: row[k] for k in ('encounter_id', 'version_id')}, issues=[],
                    ledger=[dict(entry_id=str(i), verdict=verdict) for i in range(count)], ledger_missing_entries=[],
                    material_coverage=dict(expected_count=count, delivered_count=count if verdict == 'not_applicable' else 0,
                        pending_count=0 if verdict == 'not_applicable' else count, expected_complete=verdict == 'not_applicable'))
                conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s', (json.dumps(saved), row['child_run_id']))
            result = batch.summary(conn, self.parent, user_id=self.owner)
            self.assertEqual([r['status'] for r in result['items']], ['not_applicable', 'partial', 'not_completed'])
            self.assertEqual((result['counts']['not_applicable'], result['counts']['not_completed'], result['counts']['success']), (1, 1, 0))
            self.assertEqual(sum(result['counts'][key] for key in ('success', 'not_applicable', 'partial', 'not_completed', 'failed', 'not_run')), 3)
            excel = load_workbook(BytesIO(export_batch(conn, self.parent, user_id=self.owner)))
            self.assertEqual(excel['逐份汇总']['E2'].value, '无相关用药/不适用（检查已完成）')
            self.assertEqual(excel['逐份汇总']['E4'].value, '未完成')
            self.assertEqual(excel['逐份汇总']['J4'].value, 16)

    def test_missing_kb_warning_checks_reviewers_and_publish_requires_admin(self):
        from app.services import skill_service as skills
        from app.services.general_workflow_v2_studio_projection import build_workflow_v2_publish_readiness
        with self.connection() as conn:
            self.assertTrue(skills._should_warn_missing_kb_bindings(self.skill, self.wrapper, conn=conn))
            changed = copy.deepcopy(self.definition)
            changed['nodes'][1]['config']['max_concurrency'] = 2
            self.assertTrue(skills._should_warn_missing_kb_bindings(self.skill,
                {**self.wrapper, 'compiled_dsl_json': json.dumps(changed)}, conn=conn))
            self.assertTrue(skills._should_warn_missing_kb_bindings(self.skill,
                {**self.wrapper, 'compiled_dsl_json': '{}'}, conn=conn))
            self.assertTrue(skills._should_warn_missing_kb_bindings(self.skill,
                {**self.version, 'runtime_mode': 'deep_agent', 'tool_runtime_tools_json': json.dumps({'enabled_tools': ['search_skill_kb']})}, conn=conn))
            with self.assertRaisesRegex(ValueError, 'batch_flow_owner_required'):
                skills.publish_version(conn, self.sid, self.wrapper_id, None, user_id=self.owner, is_admin=False)
            from app.services import general_workflow_v2_service as v2
            with patch.object(v2, 'require_workflow_v2_enabled'), patch.object(v2, 'assert_workflow_v2_publish_proof'):
                conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s', (self.wrapper_id,))
                member = build_workflow_v2_publish_readiness(conn, skill_id=self.sid, version_id=self.wrapper_id, user_id=self.owner, is_admin=False)
                admin = build_workflow_v2_publish_readiness(conn, skill_id=self.sid, version_id=self.wrapper_id, user_id=self.owner, is_admin=True)
            self.assertFalse(member['publishable'])
            self.assertIn({'code': 'batch_flow_owner_required'}, member['blocking'])
            self.assertTrue(admin['publishable'], admin)


    def test_revoked_one_record_is_shown_unavailable_without_its_content(self):
        rows = self.save_reports()
        with self.connection() as conn:
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, rows[1]['encounter_id']))
            conn.commit()
        with self.connection() as conn:
            result = batch.summary(conn, self.parent, user_id=self.owner)
            self.assertEqual([i['status'] for i in result['items']], ['success', 'failed', 'not_completed'])
            hidden = result['items'][1]
            self.assertEqual(hidden['error_code'], 'workflow_batch_record_unavailable')
            self.assertTrue(hidden['safe_reason'])
            self.assertIsNone(hidden['report_url'])
            self.assertIsNone(hidden['issue_count'])
            self.assertEqual(hidden['issues'], [])
            self.assertEqual(hidden['record_identity'], {})
            self.assertNotIn('blocked detail', json.dumps(hidden, ensure_ascii=False))
            self.assertEqual(result['counts']['failed'], 1)
            self.assertEqual(result['counts']['issue_count'], 2)
            excel = load_workbook(BytesIO(export_batch(conn, self.parent, user_id=self.owner)))
            self.assertEqual(excel['逐份汇总'].max_row, 4)
            # The revoked record's own child report stays closed.
            self.assertIsNotNone(check_object_read_access(conn, table_name='general_runs', id_column='run_id',
                id_value=rows[1]['child_run_id'], user_id=self.owner, role='member', owner_column='user_id'))
            self.assertIsNone(check_object_read_access(conn, table_name='general_runs', id_column='run_id',
                id_value=self.parent, user_id=self.owner, role='member', owner_column='user_id'))
        with self.client() as client, patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
            for path in [f'/skill-runs/{self.parent}', f'/skill-runs/{self.parent}/batch-check',
                         f'/skill-runs/{self.parent}/batch-check/export']:
                response = client.get('/api/v1' + path)
                self.assertEqual(response.status_code, 200, path)
            body = client.get(f'/api/v1/skill-runs/{self.parent}/batch-check').json()['data']
            self.assertEqual(body['items'][1]['error_code'], 'workflow_batch_record_unavailable')
            self.assertEqual(sum('blocked detail' in json.dumps(i) for i in body['items']), 2)
            response = client.get(f"/api/v1/skill-runs/{rows[1]['child_run_id']}")
            self.assertEqual(response.status_code, 403, response.text)
            self.assertNotIn('blocked detail', response.text)

    def test_parent_detail_events_progress_carry_nothing_of_a_revoked_record(self):
        """The real batch coordinator writes the parent while every record is readable; revoke afterwards."""
        from app.schemas.skill_runs import BatchCheckCreateRequest
        from app.services.general_workflow_v2_runtime import execute_general_workflow_v2
        from app.services import general_task_service as tasks, general_workflow_v2_service as v2
        from app.core.database import dumps_json
        import uuid
        resources = [self.raw()['record']] + [dict(zip(('encounter_id', 'version_id'), self.readable())) for _ in range(2)]
        def child(child_id, *args, **kwargs):
            with self.connection() as conn:
                ref = conn.execute('SELECT encounter_id,version_id FROM encounter_run_bindings WHERE run_id=%s', (child_id,)).fetchone()
            value = report('completed')
            value['encounter_ref'] = dict(ref)
            value['issues'][0]['problem'] = 'LEAKMARK-issue-' + ref['version_id']
            return {'status': 'success', 'output': 'LEAKMARK-output-' + ref['version_id'], 'output_object': value,
                    'patient_record_report_active': True, 'artifacts': []}
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s', (self.wrapper_id,))
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))
            conn.commit()
            payload = BatchCheckCreateRequest(skill_id=self.sid, skill_version_id=self.svid, encounters=resources, trial=True)
            parent = batch.create_batch(conn, payload, user_id=self.owner)['run_id']
            conn.commit()
            with patch.object(v2, 'require_workflow_v2_enabled'), patch.object(tasks, '_execute_deep_agent', side_effect=child):
                result = execute_general_workflow_v2(conn, parent_skill_id=self.sid, workflow_definition=self.definition,
                    input_text='', user_id=self.owner, is_admin=True, parent_run_id=parent, safe_mode=False,
                    runtime_file_ids=[], skill_version_id=self.wrapper_id, version_is_published=False,
                    run_purpose='studio_eval', workflow_inputs={'encounters': resources, 'focus': ''},
                    conn_factory=self.connection)
            self.assertTrue(result['batch_check_active'])
            rows = store.items(conn, parent)
            self.assertEqual([r['status'] for r in rows], ['success'] * 3)
            hidden, shown = rows[1]['version_id'], rows[0]['version_id']
            # Everything the completion step can persist on the parent row comes from this result.
            self.assertNotIn('LEAKMARK', json.dumps(result, default=str, ensure_ascii=False))
            conn.execute("""UPDATE general_runs SET status='success',output=%s,output_object_json=%s,
                workflow_trace_json=%s,trace_json=%s WHERE run_id=%s""",
                (result['output'] if isinstance(result['output'], str) else dumps_json(result['output']),
                 dumps_json(result['output_object']), dumps_json(result['workflow_trace']),
                 dumps_json({'agent_trace': result.get('trace') or {}, 'workflow_trace': result['workflow_trace']}), parent))
            conn.execute("""INSERT INTO encounter_identity_confirmations(confirmation_id,version_id,candidates_json,
                confirmed_values_json,config_version,match_result_json,confirmed_by,confirmed_at)
                VALUES(%s,%s,'[]',%s,'t','{}',%s,'2026-10-21')""", (str(uuid.uuid4()), hidden,
                json.dumps([{'field': 'medical_record_no', 'value': 'LEAKMARK-label'}]), self.owner))
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.owner,))
            # Read it back as a formal batch so /events (production runs only) is reachable too.
            conn.execute("UPDATE general_runs SET run_purpose='production_review' WHERE run_id=%s", (parent,))
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, rows[1]['encounter_id']))
            conn.commit()
            stored = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (parent,)).fetchone()
            events = conn.execute('SELECT * FROM general_run_events WHERE run_id=%s', (parent,)).fetchall()
            self.assertTrue(events)
            self.assertNotIn('LEAKMARK', json.dumps([dict(stored), *map(dict, events)], default=str, ensure_ascii=False))
        with self.client() as client, patch('app.services.skill_run_router_service._ensure_general_engine_enabled'), \
                patch('app.services.skill_run_router_service.check_run_technical_access', return_value=True):
            bodies = {}
            for name in ['', '/progress', '/events', '/batch-check']:
                response = client.get(f'/api/v1/skill-runs/{parent}{name}')
                self.assertEqual(response.status_code, 200, name)
                bodies[name] = response.text
        for name, text in bodies.items():
            self.assertNotIn('LEAKMARK-label', text, name)
            self.assertNotIn('LEAKMARK-issue-' + hidden, text, name)
            self.assertNotIn('LEAKMARK-output-' + hidden, text, name)
        # Readable siblings are still projected with their own issue text.
        self.assertIn('LEAKMARK-issue-' + shown, bodies['/batch-check'])
        self.assertIn('LEAKMARK-issue-' + shown, bodies[''])
        self.assertIn('workflow_batch_record_unavailable', bodies['/batch-check'])

    def test_record_unavailable_at_launch_is_listed_not_denying_the_batch(self):
        resources = [self.raw()['record'], dict(zip(('encounter_id', 'version_id'), self.readable()))]
        with self.connection() as conn:
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, resources[1]['encounter_id']))
            conn.commit()
        self.freeze(resources=resources)
        with self.connection() as conn:
            result = batch.summary(conn, self.parent, user_id=self.owner)
        self.assertEqual([i['status'] for i in result['items']], ['not_run', 'failed'])
        self.assertEqual(result['items'][1]['error_code'], 'workflow_batch_record_unavailable')
        self.assertEqual(result['counts']['total'], 2)

    def test_snapshot_artifact_still_requires_every_record_readable(self):
        from app.services.batch_export_presentation import register_export
        from app.services.run_artifact_service import resolve_accessible_artifact_path
        rows = self.save_reports()
        with self.connection() as conn:
            data = export_batch(conn, self.parent, user_id=self.owner)
            register_export(conn, self.parent, data, user_id=self.owner, role='member')
            path = json.loads(conn.execute('SELECT output_artifacts_json FROM general_runs WHERE run_id=%s',
                (self.parent,)).fetchone()['output_artifacts_json'])[0]['path']
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, rows[1]['encounter_id']))
            # A snapshot taken while the record was readable may hold its content.
            with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path=path, user_id=self.owner, role='member')

    def test_parent_never_uses_shared_general_acl(self):
        self.save_reports()
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET visibility_scope='shared',department_id=NULL WHERE run_id=%s", (self.parent,))
            with self.assertRaises(HTTPException): batch.summary(conn, self.parent, user_id=self.other)
            self.assertEqual(check_object_read_access(conn, table_name='general_runs', id_column='run_id', id_value=self.parent,
                user_id=self.other, role='member', owner_column='user_id'), 'BATCH_RECORD_ACCESS_DENIED')

    def test_live_disabled_actor_denied(self):
        self.save_reports()
        with self.connection() as conn:
            conn.execute('UPDATE users SET is_active=FALSE WHERE user_id=%s', (self.owner,))
            with self.assertRaises(HTTPException): batch.summary(conn, self.parent, user_id=self.owner)

    def test_pending_and_failure_do_not_disappear_or_claim_zero(self):
        self.freeze()
        with self.connection() as conn:
            rows = store.items(conn, self.parent)
            store.update(conn, rows[1], status='failed', error_code='workflow_batch_child_failed')
            result = batch.summary(conn, self.parent, user_id=self.owner)
            self.assertEqual([i['status'] for i in result['items']], ['not_run', 'failed', 'not_run'])
            self.assertEqual(result['counts']['counts_unknown'], 3)
            self.assertTrue(result['unfinished'])

    def test_export_private_no_store_and_live_search(self):
        self.save_reports()
        with self.client() as client:
            response = client.get(f'/api/v1/skill-runs/{self.parent}/batch-check/export')
            self.assertEqual(response.status_code, 200, response.text[:100] if response.status_code != 200 else '')
            self.assertEqual(response.headers['cache-control'], 'private, no-store')
            self.assertEqual(load_workbook(BytesIO(response.content))['逐份汇总'].max_row, 4)
            self.assertEqual(client.get('/api/v1/patient-records/encounters?q=nonexistent').json()['data']['total'], 0)

    def test_admin_trial_allows_unpublished_wrapper_but_formal_and_draft_child_are_denied(self):
        from app.schemas.skill_runs import BatchCheckCreateRequest
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s', (self.wrapper_id,))
            with self.assertRaises(HTTPException): batch.available_wrapper(conn, skill_id=self.sid, version_id=self.svid, user_id=self.owner)
            with self.assertRaises(HTTPException): batch.available_wrapper(conn, skill_id=self.sid, version_id=self.svid, user_id=self.owner, trial=True)
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))
            conn.commit()
        with self.connection() as conn:
            selected = batch.available_wrapper(conn, skill_id=self.sid, version_id=self.svid, user_id=self.owner, trial=True)
            self.assertEqual(selected['skill_version_id'], self.wrapper_id)
            payload = BatchCheckCreateRequest(skill_id=self.sid, skill_version_id=self.svid, encounters=[self.raw()['record']], trial=True)
            created = batch.create_batch(conn, payload, user_id=self.owner)
            parent = conn.execute('SELECT run_purpose,inputs_json FROM general_runs WHERE run_id=%s', (created['run_id'],)).fetchone()
            self.assertEqual(parent['run_purpose'], 'studio_eval')
            self.assertFalse(json.loads(parent['inputs_json'])['_batch_check']['wrapper_published_at_launch'])
            self.assertEqual(len(store.items(conn, created['run_id'])), 1)
            with patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
                detail = get_skill_run_detail(conn, created['run_id'], user_id=self.owner, role='admin', department=None, is_department_head=False)
            self.assertEqual(detail['analysis_result']['batch_check_summary']['counts']['not_run'], 1)
            # The trial follows the same V2 ledger coordinator (fake child only).
            from app.services.general_workflow_v2_runtime import execute_general_workflow_v2
            from app.services import general_task_service as tasks, general_workflow_v2_service as v2
            def saved(child_id, *args, **kwargs):
                value = report('partial')
                value['encounter_ref'] = self.raw()['record']
                return {'status': 'success', 'output': 'synthetic', 'output_object': value,
                        'patient_record_report_active': True, 'artifacts': []}
            conn.commit()
            with patch.object(v2, 'require_workflow_v2_enabled'), patch.object(tasks, '_execute_deep_agent', side_effect=saved):
                result = execute_general_workflow_v2(conn, parent_skill_id=self.sid, workflow_definition=self.definition,
                    input_text='', user_id=self.owner, is_admin=True, parent_run_id=created['run_id'], safe_mode=False,
                    runtime_file_ids=[], skill_version_id=self.wrapper_id, version_is_published=False,
                    run_purpose='studio_eval', workflow_inputs={'encounters': [self.raw()['record']], 'focus': ''},
                    conn_factory=self.connection)
            self.assertTrue(result['batch_check_active'])
            self.assertEqual(store.items(conn, created['run_id'])[0]['status'], 'success')
            self.assertEqual(batch.summary(conn, created['run_id'], user_id=self.owner)['counts']['partial'], 1)
            from app.services.skill_run_router_service import get_skill_run_progress, cancel_skill_run
            import asyncio
            with patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
                progress = get_skill_run_progress(conn, created['run_id'], user_id=self.owner, role='admin', department=None, is_department_head=False, after_seq=0)
                self.assertEqual(progress['run_id'], created['run_id'])
                cancelled = asyncio.run(cancel_skill_run(conn, created['run_id'], user_id=self.owner, role='admin', department=None, is_department_head=False))
                self.assertEqual(cancelled['status'], 'cancelled')
            # An unpublished child still cannot enter either formal or trial composition.
            conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s', (self.svid,))
            with self.assertRaises((HTTPException, ValueError)):
                batch.available_wrapper(conn, skill_id=self.sid, version_id=self.svid, user_id=self.owner, trial=True)
