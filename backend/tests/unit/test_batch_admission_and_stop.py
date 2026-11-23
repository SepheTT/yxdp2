"""Admission and stop provenance: guarded private PG, synthetic records, no models."""
from tests.support import test_env  # noqa: F401
import json
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from app.services import batch_check_service as batch, general_task_service as tasks
from app.services import check_result_completion as completion
from app.services import workflow_v2_iteration_store as store
from app.services.general_workflow_v2_executors import NodeFailure
from tests.unit import test_batch_check_submit_timeout as fixture


class BatchAdmissionAndStopPG(unittest.TestCase):
    setUpClass = classmethod(fixture.BatchSubmitAdmissionPG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.BatchSubmitAdmissionPG.tearDownClass.__func__)
    connection = fixture.BatchSubmitAdmissionPG.connection
    client = fixture.BatchSubmitAdmissionPG.client
    upload = fixture.BatchSubmitAdmissionPG.upload
    encounter = fixture.BatchSubmitAdmissionPG.encounter
    readable = fixture.BatchSubmitAdmissionPG.readable
    raw = fixture.BatchSubmitAdmissionPG.raw
    new_batch = fixture.BatchSubmitAdmissionPG.new_batch
    prepare_parent = fixture.BatchSubmitAdmissionPG.prepare_parent
    original_only_child = fixture.BatchSubmitAdmissionPG.original_only_child
    his_resources = fixture.BatchSubmitAdmissionPG.his_resources
    seed = fixture.BatchSubmitAdmissionPG.seed
    read_his = fixture.BatchSubmitAdmissionPG.read_his
    freeze_his = fixture.BatchSubmitAdmissionPG.freeze_his
    confirm_his = fixture.BatchSubmitAdmissionPG.confirm_his

    def setUp(self):
        fixture.BatchSubmitAdmissionPG.setUp(self)

    def test_admission_rejects_all_unreadable_positions_without_creating_parent(self):
        valid = self.resources[0]
        wrong_binding = dict(valid, encounter_id=self.resources[1]['encounter_id'])
        absent = dict(encounter_id='caller-supplied-missing', version_id='caller-supplied-version')
        with self.connection() as conn:
            before = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
        with self.assertRaises(HTTPException) as raised:
            self.new_batch(resources=[wrong_binding, absent])
        self.assertEqual(raised.exception.status_code, 404)
        detail = raised.exception.detail
        self.assertEqual(detail['code'], 'BATCH_RECORD_ACCESS_DENIED')
        self.assertEqual(detail['records'], [dict(position=1, **wrong_binding), dict(position=2, **absent)])
        self.assertIn('均无法读取', detail['message'])
        self.assertIn('第 1、2 份', detail['message'])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], before)
        self.submit.submit.assert_not_called()

    def test_mixed_admission_keeps_denied_positions_failed_without_preparing_or_binding_them(self):
        from app.services import encounter_skill_run_launch as launch
        from app.services import patient_record_prerun_refresh as refresh
        from app.services import patient_record_report_presentation as presentation
        valid, denied = self.resources[:2]
        absent = dict(encounter_id='caller-supplied-missing', version_id='caller-supplied-version')
        resources = [denied, valid, absent]
        with self.connection() as conn:
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, denied['encounter_id']))
            before_bindings = conn.execute('SELECT count(*) AS n FROM encounter_run_bindings').fetchone()['n']
        with patch.object(launch, 'create_child', wraps=launch.create_child) as create, \
                patch.object(refresh, 'before_launch', side_effect=AssertionError('unreadable record must not refresh')):
            run_id = self.new_batch(resources=resources)['run_id']
            create.assert_not_called()
            with self.connection() as conn:
                rows = store.items(conn, run_id)
                self.assertEqual([{k: row[k] for k in ('encounter_id','version_id')} for row in rows], resources)
                self.assertEqual([row['status'] for row in rows], ['failed','pending','failed'])
                self.assertEqual([row['error_code'] for row in rows], [batch.RECORD_UNAVAILABLE_CODE,None,batch.RECORD_UNAVAILABLE_CODE])
                self.assertTrue(all(row['child_run_id'] is None for row in rows))
            self.prepare_parent(run_id)
            create.assert_called_once()
            self.assertEqual(create.call_args.kwargs['inputs']['record'], valid)
        with self.connection() as conn:
            rows = store.items(conn, run_id)
            self.assertEqual([row['status'] for row in rows], ['failed','pending','failed'])
            self.assertIsNone(rows[0]['child_run_id'])
            self.assertIsNotNone(rows[1]['child_run_id'])
            self.assertIsNone(rows[2]['child_run_id'])
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_run_bindings').fetchone()['n'], before_bindings + 1)
            real_identity = presentation.record_identity
            def identity(conn, version_id):
                self.assertEqual(version_id, valid['version_id'], 'unreadable record title/content must not be read')
                return real_identity(conn, version_id)
            with patch.object(presentation, 'record_identity', side_effect=identity):
                result = batch.summary(conn, run_id, user_id=self.owner)
            for position in (0, 2):
                item = result['items'][position]
                self.assertEqual(item['status'], 'failed')
                self.assertEqual(item['record_identity'], {})
                self.assertEqual(item['issues'], [])
                self.assertIsNone(item['report_url'])
        self.submit.submit.assert_called_once()

    def source_selection(self):
        valid = self.his_resources()[0]
        wrong_binding = dict(encounter_id=self.resources[1]['encounter_id'], version_id=self.resources[0]['version_id'])
        return [valid, wrong_binding]

    def test_source_requirement_ignores_binding_denied_pdf_during_immediate_freeze(self):
        from app.services import patient_record_run_context as contexts
        from app.services import patient_record_report_presentation as presentation
        resources = self.source_selection()
        with patch.object(contexts, 'source_rows_scope', return_value=dict(inspected=False)), \
                patch.object(contexts, 'source_requirement', wraps=contexts.source_requirement) as requirement, \
                patch.object(presentation, 'record_identity', side_effect=AssertionError('denied title read')):
            with self.connection() as conn:
                batch.freeze_batch_if_eligible(conn, self.parent, self.definition,
                    dict(encounters=resources, focus=''), user_id=self.owner)
                rows = store.items(conn, self.parent)
            self.assertEqual(requirement.call_args_list[0].args[2], [resources[0]['version_id']])
        self.assertEqual([row['status'] for row in rows], ['pending','failed'])
        self.assertIsNotNone(rows[0]['child_run_id'])
        self.assertIsNone(rows[1]['child_run_id'])
        self.assertEqual(rows[1]['error_code'], batch.RECORD_UNAVAILABLE_CODE)

    def test_source_requirement_ignores_binding_denied_pdf_during_deferred_preparation(self):
        from app.services import patient_record_run_context as contexts
        from app.services import patient_record_report_presentation as presentation
        from app.services import patient_record_prerun_refresh as refresh
        resources = self.source_selection()
        with patch.object(contexts, 'source_rows_scope', return_value=dict(inspected=False)), \
                patch.object(contexts, 'source_requirement', wraps=contexts.source_requirement) as requirement, \
                patch.object(presentation, 'record_identity', side_effect=AssertionError('denied title read')), \
                patch.object(refresh, 'before_launch', return_value=dict(status='fresh')):
            run_id = self.new_batch(resources=resources)['run_id']
            self.prepare_parent(run_id)
            self.assertGreaterEqual(requirement.call_count, 2)
            self.assertTrue(all(call.args[2] == [resources[0]['version_id']] for call in requirement.call_args_list))
        with self.connection() as conn:
            rows = store.items(conn, run_id)
        self.assertEqual([row['status'] for row in rows], ['pending','failed'])
        self.assertIsNotNone(rows[0]['child_run_id'])
        self.assertIsNone(rows[1]['child_run_id'])

    def test_source_requirement_still_rejects_readable_unsupported_pdf_before_parent_creation(self):
        from app.services import patient_record_run_context as contexts
        resources = self.source_selection()
        resources[1] = self.resources[0]
        with self.connection() as conn:
            before = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
        with patch.object(contexts, 'source_rows_scope', return_value=dict(inspected=False)), \
                self.assertRaises(HTTPException) as raised:
            self.new_batch(resources=resources)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail['code'], contexts.SOURCE_UNSUPPORTED)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], before)
        self.submit.submit.assert_not_called()

    def test_legacy_all_rejected_batch_cannot_return_success(self):
        run_id = self.new_batch(resources=self.resources[:2])['run_id']
        with self.connection() as conn:
            for r in self.resources[:2]:
                conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, r['encounter_id']))
        self.prepare_parent(run_id)
        self.ctx.parent_run_id = run_id
        with patch.object(tasks, '_execute_deep_agent') as model, self.assertRaises(NodeFailure) as raised:
            batch.execute_iteration(self.ctx)
        self.assertEqual(raised.exception.code, 'workflow_batch_no_runnable_items')
        model.assert_not_called()
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='success' WHERE run_id=%s", (run_id,))
            value = batch.summary(conn, run_id, user_id=self.owner)
            self.assertEqual(value['status'], 'success', 'historical lifecycle stays unchanged')
            self.assertEqual(value['execution_status'], 'not_run')
            self.assertIn('均未开始检查', value['safe_reason'])

    def test_real_child_partial_failure_does_not_project_as_never_started(self):
        run_id = self.new_batch(resources=self.resources[:1])['run_id']
        self.prepare_parent(run_id)
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (run_id,))
            value = batch.summary(conn, run_id, user_id=self.owner)
            self.assertEqual(value['status'], 'failed')
            self.assertNotEqual(value.get('execution_status'), 'not_run')

    def test_cancel_provenance_is_atomic_and_first_stop_wins(self):
        run_id = self.new_batch(resources=self.resources[:1])['run_id']
        self.prepare_parent(run_id)
        with self.connection() as conn:
            child_id = store.items(conn, run_id)[0]['child_run_id']
            batch.request_child_cancel(conn, child_id, source='time_budget')
            batch.request_child_cancel(conn, child_id, source='user')
            row = conn.execute('SELECT cancel_requested_at,options_json FROM general_runs WHERE run_id=%s', (child_id,)).fetchone()
            self.assertIsNotNone(row['cancel_requested_at'])
            self.assertEqual(json.loads(row['options_json'])['_cancel_source'], 'time_budget')
        with patch('app.services.batch_report_service.ensure_batch_report'), self.connection() as conn:
            batch.cancel_batch(conn, run_id, user_id=self.owner)
            parent = conn.execute('SELECT status,completion_state FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertEqual(parent['status'], 'cancelled')
            self.assertEqual(parent['completion_state'], 'incomplete')

    def test_failed_stop_persisted_completion_matches_detail_without_runtime_trace(self):
        from app.services.general_run_persistence import execute_run_write
        run_id = self.new_batch(resources=self.resources[:1])['run_id']
        self.prepare_parent(run_id)
        with self.connection() as conn:
            child_id = store.items(conn, run_id)[0]['child_run_id']
            batch.request_child_cancel(conn, child_id, source='time_budget')
            snapshot = json.loads(batch.child_row(conn, child_id)['skill_version_snapshot_json'])
            snapshot['output_schema_json'] = json.dumps(dict(result_contract=dict(kind='check_items_report')))
            conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s', (json.dumps(snapshot), child_id))
            execute_run_write(conn, "UPDATE general_runs SET status='failed',trace_json='{}' WHERE run_id=%s", (child_id,))
            row = conn.execute('''SELECT run_id,status,options_json,cancel_requested_at,trace_json,
                skill_version_snapshot_json,completion_summary_json FROM general_runs WHERE run_id=%s''', (child_id,)).fetchone()
            saved = json.loads(row['completion_summary_json'])
            detail = completion.for_saved_run(row)
            self.assertIn('系统因检查时间已用完而停止', saved['stop_reasons'])
            self.assertEqual(saved['stop_reasons'], detail['stop_reasons'])

    def test_actual_result_view_query_retains_budget_source_for_failed_and_queued_children(self):
        from app.services import skill_result_view_service as views
        run_id = self.new_batch(resources=self.resources[:1])['run_id']
        self.prepare_parent(run_id)
        with self.connection() as conn:
            child_id = store.items(conn, run_id)[0]['child_run_id']
            batch.request_child_cancel(conn, child_id, source='time_budget')
            conn.execute("UPDATE general_runs SET status='success' WHERE run_id=%s", (run_id,))
            for status in ('failed', 'queued'):
                with self.subTest(status=status):
                    conn.execute('UPDATE general_runs SET status=%s WHERE run_id=%s', (status, child_id))
                    value = views.batch_view(conn, run_id, user_id=self.owner, role='member')['rows'][0]
                    self.assertEqual(value['execution_status'], status)
                    shown = json.dumps(value, ensure_ascii=False)
                    self.assertIn('系统因检查时间已用完', shown)
                    if status == 'queued':
                        self.assertIn('还未轮到', shown)

    def test_stop_source_query_matrix_uses_actual_database_rows(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from app.api.v1 import patient_records as records_api
        from app.services import skill_result_view_service as views, skill_run_router_service as router
        from app.services import patient_record_run_access as record_runs, patient_record_run_context as contexts
        from app.services import workflow_result_completion as workflows, execution_budget_audit_service as audits
        run_id = self.new_batch(resources=self.resources[:1])['run_id']
        self.prepare_parent(run_id)
        expected = '系统因检查时间已用完而停止'
        shape = dict(version=1, kind='row', conclusion=dict(label='结论', options=['通过']), fields=[], sections=[])
        author = dict(shape=shape, state='not_checked', values={}, sections={})
        observed = {}
        with self.connection() as conn:
            item = store.items(conn, run_id)[0]
            child_id = item['child_run_id']
            batch.request_child_cancel(conn, child_id, source='time_budget')
            snapshot = json.loads(batch.child_row(conn, child_id)['skill_version_snapshot_json'])
            snapshot['output_schema_json'] = json.dumps(dict(result_contract=dict(kind='check_items_report')))
            conn.execute('''UPDATE general_runs SET status='failed',trace_json='{}',output_object_json='{}',
                skill_version_snapshot_json=%s,author_result_json=%s,parent_run_id=NULL WHERE run_id=%s''',
                (json.dumps(snapshot), json.dumps(author), child_id))
            actor = contexts.load_user(conn, self.owner)
            observed['run_view'] = views.run_view(conn, child_id, user_id=self.owner, role='member')['result_completion']['stop_reasons']
            with patch.object(router, '_ensure_general_engine_enabled'):
                detail = router.get_skill_run_detail(conn, child_id, user_id=self.owner, role='member',
                    department=None, is_department_head=False)
            observed['detail'] = detail['result_completion']['stop_reasons']
            for latest in (False, True):
                value = records_api.encounter_runs(item['encounter_id'], latest=latest, limit=20, offset=0, user=actor, conn=conn)
                match = next(row for row in value['data']['items'] if row['run_id'] == child_id)
                observed[f'patient_records_latest_{latest}'] = match['result_completion']['stop_reasons']
            latest = record_runs.latest_encounter_runs(conn, [item['encounter_id']], skill_id=self.sid, user_id=self.owner)
            observed['latest_encounter_runs'] = completion.for_saved_run(latest[item['encounter_id']])['stop_reasons']
            book = load_workbook(BytesIO(router.export_skill_runs(conn, skill_id=self.sid, user_id=self.owner, role='member', department=None)))
            observed['export'] = [str(cell) for sheet in book for row in sheet.values for cell in row if cell is not None]
            conn.execute('UPDATE general_runs SET parent_run_id=%s WHERE run_id=%s', (run_id, child_id))
            workflow = dict(run_id=run_id, status='failed', workflow_trace=dict(format='general_workflow_v2',
                nodes=[dict(node_id='child', type='skill', status='failed', child_run_id=child_id)]))
            observed['workflow'] = workflows.project_saved(conn, workflow, user_id=self.owner, role='member')['stop_reasons']
            original = audits.normalized_limit_statistics
            def statistics(rows):
                selected = next(row for row in rows if row.get('run_id') == child_id)
                observed['audit'] = completion.for_saved_run(selected)['stop_reasons']
                return original(rows)
            with patch.object(audits, 'normalized_limit_statistics', side_effect=statistics):
                audits.build_runtime_execution_budget_baseline(conn)
        for entry in ('run_view', 'detail', 'patient_records_latest_False', 'patient_records_latest_True',
                'latest_encounter_runs', 'workflow', 'audit'):
            with self.subTest(entry=entry):
                self.assertIn(expected, ' '.join(observed.get(entry) or []))
        export = ' '.join(observed['export'])
        self.assertEqual(export.count('检查时间已用完，部分内容没查完，请人工核对。'), 1)
        self.assertNotIn(expected, export)

    def test_packet_frozen_time_updates_child_parent_and_resumption_without_new_clock(self):
        with patch.object(batch, 'child_wait_budget', return_value=.08):
            run_id = self.new_batch(resources=self.resources[:1])['run_id']
        self.prepare_parent(run_id)
        self.ctx.parent_run_id = run_id
        self.ctx.deadline = time.monotonic() + .07
        with self.connection() as conn:
            item = store.items(conn, run_id)[0]
            row = batch.child_row(conn, item['child_run_id'])
            snapshot = json.loads(row['skill_version_snapshot_json'])
            snapshot['_runtime_limits'] = dict(schema_version='runtime-limits/v1', packet_v2=True,
                item_seconds=.05, T=600.4, T_source='record_object_formula', object_count=8)
            conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
                (json.dumps(snapshot), item['child_run_id']))
            conn.execute('UPDATE general_runs SET started_at=now() WHERE run_id=%s', (run_id,))
        def model(identity, *args, **kwargs):
            time.sleep(.12)
            with self.connection() as conn:
                child = batch.child_row(conn, identity)
                if child['cancel_requested_at']:
                    return dict(status='cancelled', output='', artifacts=[])
            return dict(status='success', output='synthetic', output_object={'issues':[]}, artifacts=[], patient_record_report_active=True)
        with patch.object(batch, 'CANCEL_GRACE_SECONDS', .02), patch.object(tasks, '_execute_deep_agent', side_effect=model):
            result = batch.execute_iteration(self.ctx)
        self.assertEqual(result[0]['status'], 'success')
        with self.connection() as conn:
            parent = batch.child_row(conn, run_id)
            marker = json.loads(parent['inputs_json'])['_batch_check']
            self.assertAlmostEqual(marker['child_wait_seconds'], .42)
            self.assertEqual(marker['child_wait_source'], 'frozen_child_runtime_limits')
            self.assertAlmostEqual(marker['budget_seconds'], 600.42)
            self.assertIsNone(batch.child_row(conn, item['child_run_id'])['cancel_requested_at'])


class StopCopy(unittest.TestCase):
    def test_queued_stop_intent_and_failed_timeout_use_the_saved_stop_source(self):
        for error in (None, batch.CHILD_TIMEOUT_CODE):
            for status in ('queued', 'failed'):
                with self.subTest(error=error, status=status):
                    item = dict(item_index=0, encounter_id='e', version_id='v', child_run_id='c',
                        status='pending', error_code=error)
                    child = dict(run_id='c', status=status, started_at=None, cancel_requested_at='saved-intent',
                        options_json=json.dumps(dict(_cancel_source='time_budget')))
                    result = batch.project_item(item, child, None)
                    self.assertEqual(result['execution_status'], status)
                    self.assertTrue(result['stop_requested'])
                    self.assertIn('系统因检查时间已用完', result['safe_reason'] or '')
                    if status == 'queued':
                        self.assertIn('还未轮到', result['safe_reason'])
                        self.assertNotIn('仍在排队', result['safe_reason'])

    def test_only_encounter_iteration_follows_a_refrozen_parent_deadline(self):
        from app.services import general_workflow_v2_runtime as runtime
        from app.services.general_workflow_v2_executors import NodeFailure
        for encounter in (True, False):
            with self.subTest(encounter=encounter):
                now, polls = [0], [0]
                ctx = SimpleNamespace(deadline=900, encounter_batch_active=encounter)
                ctx.check_budget = lambda: None
                state = SimpleNamespace(ctx=ctx, batch_check_active=True, abandoned=set(), run_id='synthetic')
                future = MagicMock()
                future.result.return_value = dict(receipt='saved')
                executor = MagicMock()
                executor.submit.return_value = future
                graph = SimpleNamespace(node_map={'check_records':dict(id='check_records', type='iteration')})
                def wait(*args, **kwargs):
                    polls[0] += 1
                    now[0] = 1000 + polls[0]
                    ctx.deadline = 1800
                    return ({future} if polls[0] > 1 else set()), set()
                with patch.object(runtime.concurrent.futures, 'ThreadPoolExecutor', return_value=executor), \
                     patch.object(runtime.concurrent.futures, 'wait', side_effect=wait), \
                     patch.object(runtime.time, 'monotonic', side_effect=lambda:now[0]), \
                     patch.object(runtime, '_drain_journal'), \
                     patch.object(runtime, '_failure_entry', return_value=dict(error='node_timeout')):
                    entries, cancelled = runtime._run_batch(state, graph, ['check_records'], MagicMock(),
                        owner=None, iteration_index=None, allow_parallel=True)
                self.assertIsNone(cancelled)
                self.assertEqual(entries, [dict(receipt='saved')] if encounter else [dict(error='node_timeout')])
                self.assertEqual(state.abandoned, set() if encounter else {'check_records'})

    def test_create_batch_refuses_unreadable_input_before_parent_insertion(self):
        from app.schemas.skill_runs import BatchCheckCreateRequest
        from app.services import patient_record_access as access, patient_record_run_context as contexts
        payload = BatchCheckCreateRequest(skill_id='synthetic-skill', skill_version_id='synthetic-version',
            encounters=[dict(encounter_id='caller-encounter', version_id='caller-version')])
        with patch.object(contexts, 'load_user', return_value=SimpleNamespace(user_id='u', role='member')), \
             patch.object(batch, 'available_wrapper', return_value=dict(skill_id='s', skill_version_id='v')), \
             patch.object(batch, 'fetch_one', return_value=dict(input_text='', input_files_json='[]', options_json='{}')), \
             patch.object(access, 'encounter', side_effect=HTTPException(404, 'not found')), \
             patch.object(tasks, '_EXECUTOR'), \
             patch.object(tasks, '_create_general_task_internal', return_value=dict(run_id='r', status='queued')) as create:
            with self.assertRaises(HTTPException) as raised:
                batch.create_batch(MagicMock(), payload, user_id='u')
            self.assertEqual(raised.exception.status_code, 404)
            create.assert_not_called()

    def test_packet_wait_uses_the_same_frozen_whole_record_time_as_runtime(self):
        self.assertEqual(batch.child_wait_budget(dict(_runtime_limits=dict(packet_v2=True,
            T=2400, item_seconds=900))), 1805)

    def test_janitor_accepts_only_host_sourced_upgraded_budget_without_restarting_clock(self):
        now = datetime.now(timezone.utc)
        marker = dict(kind='encounter_batch_v1', inputs=dict(encounters=[{}]*10), concurrency=5,
            child_wait_seconds=1805, budget_seconds=4210)
        row = dict(status='running', started_at=(now-timedelta(seconds=2500)).isoformat(),
            last_heartbeat_at=now, inputs_json=json.dumps(dict(_batch_check=marker)))
        self.assertFalse(batch.active_long_batch(row, now))
        marker['child_wait_source'] = 'frozen_child_runtime_limits'
        row['inputs_json'] = json.dumps(dict(_batch_check=marker))
        self.assertTrue(batch.active_long_batch(row, now))
        self.assertFalse(batch.active_long_batch(dict(row,
            started_at=(now-timedelta(seconds=4211)).isoformat()), now))

    def test_per_task_budget_does_not_reset_the_admission_clock(self):
        from app.services import workflow_item_dispatch as dispatch
        for end, expected, label in [(1000, [], '合成用药'), (1900, [1800], '合成收费'), (1000, [], '合成检验')]:
            with self.subTest(end=end, label=label):
                now, cancelled = [0], []
                def start(item, pool):
                    return dispatch.ItemTask('record', item, started_at=0, timeout_seconds=1800)
                with patch.object(dispatch.time, 'monotonic', side_effect=lambda:now[0]), \
                     patch.object(dispatch.time, 'sleep', side_effect=lambda _:now.__setitem__(0, now[0]+100)):
                    dispatch.dispatch_items([label], concurrency=1, start=start,
                        observe=lambda task, stopping=False:now[0]>=end,
                        cancel=lambda task, expired:cancelled.append(now[0]), check=lambda:None,
                        timeout_seconds=900, grace_seconds=0)
                self.assertEqual(cancelled, expected)

    def test_saved_completion_distinguishes_user_budget_unknown(self):
        for source, expected in [('user', '用户已停止本次检查'), ('time_budget', '系统因检查时间已用完而停止'), (None, '本次检查已停止')]:
            with self.subTest(source=source):
                row = dict(status='cancelled', options_json=json.dumps({'_cancel_source':source} if source else {}),
                    cancel_requested_at='2026-11-17T00:00:00+00:00',
                    skill_version_snapshot_json=json.dumps(dict(output_schema=dict(result_contract=dict(kind='check_items_report')))),
                    trace_json=json.dumps(dict(stop_reason='cancelled')))
                value = completion.for_saved_run(row)
                self.assertIn(expected, value['stop_reasons'])
                if source != 'user':
                    self.assertNotIn('用户已停止本次检查', value['stop_reasons'])


if __name__ == '__main__':
    unittest.main()
