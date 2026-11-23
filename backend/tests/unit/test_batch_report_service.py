"""Isolated PostgreSQL arbitration + stubbed model/sandbox; no external calls."""
from tests.support import test_env  # noqa: F401
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import hashlib
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.database import execute, fetch_one, get_conn, utc_now_iso
from app.services import batch_report_service as reports
from app.services.run_artifact_service import resolve_accessible_artifact_path
from app.services.skill_result_view_service import ResultViewError
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema

SHAPE = dict(kind='row', conclusion=dict(label='结论', options=['通过', '退回']), fields=[], sections=[])


def docx_bytes():
    stream = BytesIO(); doc = Document(); doc.add_heading('汇总', 0); doc.add_paragraph('已自查'); doc.save(stream)
    return stream.getvalue()


class BatchReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='batch_report')

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def setUp(self):
        self.owner, self.other, self.admin = ['user-' + uuid4().hex for _ in range(3)]
        self.parent, self.skill, self.child_version, self.wrapper = [str(uuid4()) for _ in range(4)]
        now = utc_now_iso()
        with get_conn() as conn:
            for uid, role in [(self.owner, 'member'), (self.other, 'member'), (self.admin, 'admin')]:
                execute(conn, """INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at,is_active)
                    VALUES (%s,%s,'test',%s,%s,%s,TRUE)""", (uid, uid, role, now, now))
            execute(conn, """INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,status,created_at,updated_at)
                VALUES (%s,'测试',%s,'general','general','published',%s,%s)""", (self.skill, self.skill, now, now))
            execute(conn, """INSERT INTO skill_versions(skill_version_id,skill_id,version_label,output_schema_json,created_at)
                VALUES (%s,%s,'1',%s,%s)""", (self.child_version, self.skill, json.dumps(dict(author_shape=SHAPE, batch_report={'requirement': '按结论统计'})), now))
            execute(conn, """INSERT INTO skill_versions(skill_version_id,skill_id,version_label,compiled_dsl_json,created_at)
                VALUES (%s,%s,'batch',%s,%s)""", (self.wrapper, self.skill, json.dumps(dict(frozen_dependencies=dict(skills=dict(
                    judge=dict(skill_version_id=self.child_version), check_record=dict(skill_version_id=self.child_version))))), now))
            execute(conn, """INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at,ended_at,inputs_json,output_object_json)
                VALUES (%s,%s,%s,%s,'','success',%s,%s,%s,%s)""", (self.parent, self.skill, self.wrapper, self.owner,
                    now, now, json.dumps({'_table_review': {'kind': 'user_table_review/v1', 'inputs': {'file': 'fixture'}}}), json.dumps({'batch_status':'all_succeeded'})))
            conn.commit()
        from app.core.config import get_settings
        path = get_settings().storage_root / ('report-source-' + self.parent + '.xlsx')
        path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(b'synthetic source')
        self.enterContext(patch('app.services.table_review_entry_service.file_path', return_value=path))
        self.enterContext(patch('app.services.table_review_service.frozen_file_hashes', return_value=[{hashlib.sha256(path.read_bytes()).hexdigest()}]))
        self.original_enqueue = reports.enqueue_report
        self.enqueue = self.enterContext(patch.object(reports, 'enqueue_report', new_callable=AsyncMock))

    def request(self, role='member', user=None, trigger='manual'):
        with get_conn() as conn:
            return reports.request_report(conn, self.parent, user_id=user or self.owner, role=role, trigger=trigger)

    def get(self):
        with get_conn() as conn:
            return reports.get_report(conn, self.parent, user_id=self.owner, role='member')

    def update(self, sql, params=()):
        with get_conn() as conn:
            execute(conn, sql, params); conn.commit()

    def test_post_deduplicates_pending_and_running(self):
        self.assertEqual(self.request()['status'], 'pending')
        self.request(); self.assertEqual(self.enqueue.await_count, 1)
        self.update("UPDATE batch_reports SET status='running' WHERE parent_run_id=%s", (self.parent,))
        self.assertEqual(self.request()['status'], 'running'); self.assertEqual(self.enqueue.await_count, 1)

    def test_simultaneous_post_has_one_upsert_winner(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        barrier = Barrier(2)
        def request():
            barrier.wait()
            return self.request()
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: request(), range(2)))
        self.assertEqual([r['status'] for r in responses], ['pending', 'pending'])
        self.assertEqual(self.enqueue.await_count, 1)

    def test_arq_uses_fixed_id_and_worker_does_not_retain_results(self):
        import asyncio
        pool = AsyncMock()
        with patch('arq.create_pool', new_callable=AsyncMock, return_value=pool):
            asyncio.run(self.original_enqueue(self.parent))
        pool.enqueue_job.assert_awaited_once_with('run_batch_report_job', self.parent, _job_id='batch-report:' + self.parent)
        pool.aclose.assert_awaited_once()
        from app import worker
        function = next(f for f in worker.WorkerSettings.functions if getattr(f, 'name', None) == 'run_batch_report_job')
        self.assertEqual(function.keep_result_s, 0)
        self.assertEqual(function.timeout_s, 960)

    def test_terminal_once_and_continued_batch_enqueues_again(self):
        reports.ensure_batch_report(self.parent); reports.ensure_batch_report(self.parent)
        self.assertEqual(self.enqueue.await_count, 1)
        self.update("UPDATE batch_reports SET status='done' WHERE parent_run_id=%s", (self.parent,))
        reports.ensure_batch_report(self.parent)
        self.assertEqual(self.enqueue.await_count, 1)
        later = (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
        self.update("UPDATE general_runs SET ended_at=%s WHERE run_id=%s", (later, self.parent))
        reports.ensure_batch_report(self.parent)
        self.assertEqual(self.enqueue.await_count, 2)

    def test_get_turns_older_pending_or_running_into_interrupted_and_manual_can_retry(self):
        for state in ('pending', 'running'):
            self.request()
            self.update("UPDATE batch_reports SET status=%s,started_at=%s WHERE parent_run_id=%s",
                        (state, (datetime.now(timezone.utc)-timedelta(minutes=31)).isoformat(), self.parent))
            result = self.get()
            self.assertEqual((result['status'], result['reason']), ('failed', '生成中断'))
        self.assertEqual(self.request()['status'], 'pending')
        self.assertEqual(self.enqueue.await_count, 3)

    def test_non_batch_running_and_other_users_cannot_generate(self):
        with self.assertRaises(ResultViewError) as caught:
            self.request(user=self.other)
        self.assertEqual(caught.exception.status, 403)
        with self.assertRaises(ResultViewError):
            self.request(role='viewer')
        self.assertEqual(self.request(role='admin', user=self.admin)['status'], 'pending')
        self.update("UPDATE general_runs SET status='running' WHERE run_id=%s", (self.parent,))
        with self.assertRaisesRegex(ResultViewError, 'batch_report_batch_running'):
            self.request()
        self.update("UPDATE general_runs SET inputs_json='{}' WHERE run_id=%s", (self.parent,))
        with self.assertRaisesRegex(ResultViewError, 'batch_report_not_batch'):
            self.request()

    def test_failed_parent_with_partial_results_is_eligible(self):
        self.update("UPDATE general_runs SET status='failed',output_object_json=%s WHERE run_id=%s",
                    (json.dumps({'batch_status': 'completed_with_failures'}), self.parent))
        self.assertEqual(self.request()['status'], 'pending')

    def test_cancelled_parent_does_not_freeze_a_still_running_child(self):
        self.update("UPDATE general_runs SET status='cancelled' WHERE run_id=%s", (self.parent,))
        rows = [dict(label='001', display='运行中', state='running', execution_status='running')]
        with patch.object(reports, 'batch_rows', return_value=(rows, SHAPE)), \
                patch.object(reports, 'generate_document', return_value=(docx_bytes(), 'stub')) as generate:
            self.request(); reports.run_report(self.parent)
            result = self.get()
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['failure_code'], 'batch_report_children_running')
            self.assertIn('稍后重新生成', result['reason'])
            self.assertIsNone(result['docx_path'])
            generate.assert_not_called()
            # No paid automatic retry. A click after the child settles can produce its final state.
            rows[0].update(display='未完成', state='not_checked', execution_status='cancelled', reasons=['已停止'])
            self.request(); reports.run_report(self.parent)
            self.assertEqual(self.get()['status'], 'done')
            generate.assert_called_once()

    def test_report_receives_actual_generation_time_instead_of_guessing_a_date(self):
        sandbox = unittest.mock.MagicMock()
        sandbox.__enter__.return_value.execute_command.return_value = (0, '', '')
        stamp = '2026-11-05T20:14:00+00:00'
        with patch.object(reports, 'utc_now_iso', return_value=stamp), \
                patch('app.services.sandbox_backend_adapter.create_sandbox_session', return_value=sandbox), \
                patch('app.services.general_task_service._call_llm_with_tools', side_effect=RuntimeError('captured')) as model:
            with self.assertRaisesRegex(RuntimeError, 'captured'):
                reports.generate_document(self.parent, b'fake-xlsx', '按科室统计')
        prompt = model.call_args.args[0][1]['content']
        self.assertIn(stamp, prompt)
        self.assertIn('不得使用示例日期', prompt)
        self.assertIn('按科室统计', prompt)

    def test_unreadable_report_input_stops_before_model(self):
        for requirement in ('用药汇总', '医保收费汇总', '检查检验汇总'):
            with self.subTest(requirement=requirement):
                session = unittest.mock.MagicMock()
                session.write_text_file.return_value = (True, '')
                session.execute_command.return_value = (1, '', 'FileNotFoundError: /input/明细总表.xlsx')
                sandbox = unittest.mock.MagicMock(); sandbox.__enter__.return_value = session
                responses = [dict(tool_calls=[dict(id=f't{n}', function=dict(name='run_python',
                    arguments=json.dumps(dict(code=f'print({n})'))))]) for n in range(30)]
                limits = []
                with patch('app.services.sandbox_backend_adapter.create_sandbox_session', return_value=sandbox), \
                        patch('app.services.general_task_service._call_llm_with_tools', side_effect=responses) as model:
                    with self.assertRaisesRegex(Exception, '^report_input_unavailable$'):
                        reports.generate_document(self.parent, b'fake-xlsx', requirement, limit_hits=limits)
                model.assert_not_called()
                session.write_text_file.assert_not_called()
                self.assertEqual(session.execute_command.call_count, 1)
                self.assertEqual(limits, [])

    def test_report_input_failure_is_specific_and_preserves_parent_result(self):
        rows = [dict(label='合成对象', display='通过')]
        with patch.object(reports, 'batch_rows', return_value=(rows, SHAPE)), \
                patch.object(reports, 'generate_document', side_effect=ValueError('report_input_unavailable')):
            self.request(); reports.run_report(self.parent)
        result = self.get()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['failure_code'], 'report_input_unavailable')
        self.assertEqual(result['reason'], '报告生成环境无法读取明细总表，请联系管理员检查后重新生成。')
        self.assertIsNone(result['docx_path'])
        self.assertTrue(result['can_generate'])
        with get_conn() as conn:
            parent = fetch_one(conn, 'SELECT status,output_object_json FROM general_runs WHERE run_id=%s', (self.parent,))
        self.assertEqual(parent['status'], 'success')
        self.assertEqual(json.loads(parent['output_object_json']), {'batch_status': 'all_succeeded'})

    def test_version_without_author_shape_is_not_supported(self):
        self.update("UPDATE skill_versions SET output_schema_json='{}' WHERE skill_version_id=%s", (self.child_version,))
        self.assertEqual(self.get()['status'], 'not_supported')
        self.assertEqual(self.request()['status'], 'not_supported')
        self.enqueue.assert_not_awaited()

    def test_default_requirement_and_custom_requirement(self):
        default = reports.report_requirement({})
        self.assertEqual(default, reports.report_requirement({'batch_report': {'requirement': '   '}}))
        self.assertIn('分号', default); self.assertIn('不硬算', default)
        self.assertEqual(reports.report_requirement({'batch_report': {'requirement': '按科室统计'}}), '按科室统计')
        system = (reports.PROMPTS / 'batch_report_system.md').read_text()
        self.assertIn('/input/明细总表.xlsx', system); self.assertIn('dtype=str', system); self.assertIn('重新打开', system)

    def test_enqueue_failure_is_isolated_and_retryable(self):
        self.enqueue.side_effect = RuntimeError('offline queue')
        self.assertEqual(self.request()['failure_code'], 'enqueue_failed')
        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, 'SELECT status FROM general_runs WHERE run_id=%s', (self.parent,))['status'], 'success')

    def test_worker_saves_both_artifacts_owner_scope_and_logical_hash_changes(self):
        rows = [dict(label='001', display='通过', object_attributes={'原表·金额': '0'})]
        with patch.object(reports, 'batch_rows', return_value=(rows, SHAPE)) as projection, \
             patch.object(reports, 'generate_document', return_value=(docx_bytes(), 'test-model')) as generate:
            self.request(role='admin', user=self.admin); reports.run_report(self.parent)
            first = self.get()
            self.assertEqual(first['status'], 'done'); self.assertEqual(first['row_count'], 1)
            self.assertEqual(projection.call_args.kwargs, dict(user_id=self.owner, role='member', reader=False))
            self.assertEqual(generate.call_args.args[2], '按结论统计')
            self.assertTrue(first['docx_path'].startswith('exports/batch-')); self.assertTrue(first['xlsx_path'].endswith('.xlsx'))
            self.assertEqual(first['model_name'], 'test-model')
            self.request(); reports.run_report(self.parent)
            self.assertEqual(self.get()['snapshot_hash'], first['snapshot_hash'])
            rows[0]['display'] = '退回'
            self.request(); reports.run_report(self.parent)
            self.assertNotEqual(self.get()['snapshot_hash'], first['snapshot_hash'])
        # Every saved report snapshot goes through the source gate, even for its owner/admin.
        with patch('app.services.table_review_service.read_access', return_value=(True, 'revoked')) as access, get_conn() as conn:
            for path in (first['docx_path'], first['xlsx_path']):
                with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                    resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path=path, user_id=self.owner, role='member')
            self.assertEqual(access.call_count, 2)

    def test_report_projection_failure_still_commits_both_report_artifacts(self):
        from app.services import runtime_limit_visibility as limits
        def generate(*args, limit_hits):
            limit_hits.append(limits.hit('read_window_cap', phase='organize'))
            return docx_bytes(), 'test-model'
        with patch.object(reports, 'batch_rows', return_value=([dict(label='001', display='通过')], SHAPE)), \
                patch.object(reports, 'generate_document', side_effect=generate), \
                patch.object(limits, 'build_visibility', side_effect=RuntimeError('PRIVATE_MATERIAL')):
            self.request()
            reports.run_report(self.parent)
            result = self.get()
        self.assertEqual(result['status'], 'done')
        self.assertTrue(result['docx_path'].endswith('.docx'))
        self.assertTrue(result['xlsx_path'].endswith('.xlsx'))
        with get_conn() as conn:
            row = fetch_one(conn, "SELECT payload_json FROM general_run_events WHERE run_id=%s AND event_type='batch_report_limits' ORDER BY seq DESC LIMIT 1", (self.parent,))
        saved = json.loads(row['payload_json'])
        self.assertEqual(saved['runtime_limits']['runtime_limits_error']['exception_type'], 'RuntimeError')
        self.assertNotIn('PRIVATE_MATERIAL', row['payload_json'])

    def test_ex007_saved_limits_are_identical_in_word_excel_and_page(self):
        from app.services.runtime_limit_visibility import hit
        from openpyxl import load_workbook
        def generate(*args, limit_hits):
            limit_hits.append(hit('read_window_cap', phase='organize', unfinished=[dict(
                kind='unread', known=True, remaining=16335, scope_ref={'tool':'run_python'}, range={'start':10,'end':16345})]))
            return docx_bytes(), 'test-model'
        with patch.object(reports, 'batch_rows', return_value=([dict(label='001',display='通过')],SHAPE)), \
             patch.object(reports, 'generate_document', side_effect=generate):
            self.request(); reports.run_report(self.parent)
            saved = self.get()
        from app.core.config import get_settings
        root = get_settings().storage_root / 'artifacts' / self.parent
        doc = Document(root / saved['docx_path'])
        text = '\n'.join(p.text for p in doc.paragraphs)
        message = saved['runtime_limits']['message']
        self.assertIn('还有部分内容未处理完', message)
        self.assertEqual(saved['runtime_limits']['hits'][0]['unfinished'][0]['remaining'], 16335)
        self.assertIn(message, text)
        self.assertIn('检查完成情况', text)
        self.assertIn('引用核验', text)
        book = load_workbook(root / saved['xlsx_path'])
        self.assertIn(message, str(list(book['交付完整性'].values)))

    def test_record_report_download_rechecks_record_source_permissions(self):
        self.update('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',
                    (json.dumps({'_batch_check': {'kind': 'encounter_batch_v1'}}), self.parent))
        with patch('app.services.batch_check_service.batch_parent_access', return_value=(True, None)), \
             patch('app.services.batch_check_service.batch_read_access', return_value=(True, 'revoked')) as access, get_conn() as conn:
            with self.assertRaisesRegex(ValueError, 'ARTIFACT_ACCESS_DENIED'):
                resolve_accessible_artifact_path(conn, run_id=self.parent, artifact_path='exports/batch-snapshot.docx', user_id=self.owner, role='member')
            access.assert_called_once_with(conn, self.parent, self.owner)

    def test_one_dropped_connection_while_reading_is_retried(self):
        import psycopg
        rows = [dict(label='001', display='通过', object_attributes={})]
        dropped = [psycopg.OperationalError('server closed the connection unexpectedly')]
        def read(*args, **kwargs):
            if dropped:
                raise dropped.pop()
            return rows, SHAPE
        with patch.object(reports, 'batch_rows', side_effect=read), patch.object(reports.time, 'sleep') as pause, \
             patch.object(reports, 'generate_document', return_value=(docx_bytes(), 'test-model')):
            self.request(); reports.run_report(self.parent)
        self.assertEqual(self.get()['status'], 'done'); pause.assert_called_once_with(5)
        # A second failure in a row is not transient: the report fails as before.
        with patch.object(reports, 'batch_rows', side_effect=psycopg.OperationalError('down')), patch.object(reports.time, 'sleep'):
            self.request(); reports.run_report(self.parent)
        self.assertEqual(self.get()['status'], 'failed')

    def test_worker_failure_does_not_change_batch_status(self):
        self.request()
        with patch.object(reports, 'batch_rows', return_value=([], SHAPE)), patch.object(reports, 'generate_document', side_effect=TimeoutError()):
            reports.run_report(self.parent)
        self.assertEqual(self.get()['status'], 'failed')
        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, 'SELECT status FROM general_runs WHERE run_id=%s', (self.parent,))['status'], 'success')

    def test_report_limit_is_visible_only_for_the_same_snapshot_and_request(self):
        self.request()
        def stopped(*args,limit_hits):
            reports._report_hit(limit_hits,self.parent,'time_cap','seconds',900,'seconds')
            raise TimeoutError('report_deadline')
        with patch.object(reports,'batch_rows',return_value=([],SHAPE)),patch.object(reports,'generate_document',side_effect=stopped):
            reports.run_report(self.parent)
        view=self.get()
        self.assertEqual(view['status'],'failed')
        self.assertEqual(view['failure_code'],'report_deadline')
        self.assertEqual(view['runtime_limits']['organization_completion'],'incomplete')
        self.assertEqual(view['runtime_limits']['hits'][0]['effective_value'],900)
        from app.services.execution_budget_audit_service import additional_limit_rows,normalized_limit_statistics
        with get_conn() as conn:
            rows=additional_limit_rows(conn,since=datetime.now(timezone.utc)-timedelta(days=30))
        own=[r for r in rows if r.get('parent_run_id')==self.parent]
        self.assertEqual(len(own),1)
        self.assertTrue(own[0]['run_id'].startswith('report:'))
        stats=normalized_limit_statistics(own)
        self.assertEqual(stats['incomplete_run_count'],1)
        self.assertEqual(stats['groups'][0]['path'],'batch_report')
        with get_conn() as conn:
            self.assertEqual(fetch_one(conn,'SELECT status FROM general_runs WHERE run_id=%s',(self.parent,))['status'],'success')
        self.request()
        self.assertNotIn('runtime_limits',self.get())  # prior report's event is not this request

    def test_report_task_name_reaches_model_resolver_without_an_override(self):
        from tempfile import TemporaryDirectory
        from tests.unit.test_general_task_model_route import _settings
        from app.services.general_task_service import _call_llm_with_tools
        class Resolved(Exception):
            pass
        with TemporaryDirectory() as directory, \
             patch('app.services.general_task_service.get_settings', return_value=_settings(directory)), \
             patch('app.llm.registry_runtime.resolve_chat_completion_target', side_effect=Resolved) as resolver:
            with self.assertRaises(Resolved):
                _call_llm_with_tools([], reports.TOOLS, task_name='generate_report')
        self.assertEqual(resolver.call_args.kwargs['task_name'], 'generate_report')
        self.assertEqual(resolver.call_args.kwargs['model_override'], '')

    def test_model_tool_loop_uses_report_route_and_shared_networkless_sandbox(self):
        session = unittest.mock.MagicMock()
        session.execute_command.return_value = (0, '已自查', '')
        session.write_text_file.return_value = (True, '')
        def collect(directory):
            p = Path(directory); p.mkdir(); (p/'report.docx').write_bytes(docx_bytes())
            return [dict(path='report.docx')]
        session.collect_output_artifacts.side_effect = collect
        sandbox = unittest.mock.MagicMock(); sandbox.__enter__.return_value = session
        call = dict(id='t1', type='function', function=dict(name='run_python', arguments=json.dumps({'code': 'print("已自查")'})))
        with patch('app.services.sandbox_backend_adapter.create_sandbox_session', return_value=sandbox) as factory, \
             patch('app.services.general_task_service._call_llm_with_tools', side_effect=[
                 dict(content='', tool_calls=[call], model_name='stub'), dict(content='已完成', model_name='stub')]) as model:
            data, name = reports.generate_document(self.parent, b'fake-xlsx', '默认要求')
        self.assertEqual(name, 'stub'); self.assertTrue(data.startswith(b'PK'))
        self.assertTrue(factory.call_args.kwargs['network_disabled']); self.assertEqual(factory.call_args.kwargs['timeout'], 180)
        # A finished batch's run label would let the janitor remove the sandbox mid-report.
        self.assertNotIn('run_id', factory.call_args.kwargs)
        self.assertEqual(factory.call_args.kwargs['sandbox_session_id'], 'batch-report:' + self.parent)
        self.assertEqual([c.kwargs['task_name'] for c in model.call_args_list], ['generate_report', 'generate_report'])
        self.assertLessEqual(session.execute_command.call_args.kwargs['timeout'], 180)
        script, code = session.write_text_file.call_args.args
        self.assertEqual(code, 'print("已自查")')
        self.assertEqual(session.execute_command.call_args.args[0], 'python3 ' + script)
        self.assertEqual([t['function']['name'] for t in model.call_args.args[1]], ['run_python'])

    def test_ending_without_report_file_gets_one_reminder_then_fails(self):
        session = unittest.mock.MagicMock()
        session.execute_command.return_value = (0, '', '')
        saved = []
        def collect(directory):
            p = Path(directory); p.mkdir(exist_ok=True)
            if saved:
                (p/'report.docx').write_bytes(docx_bytes()); return [dict(path='report.docx')]
            return [dict(path='汇总报告.docx')]
        session.collect_output_artifacts.side_effect = collect
        sandbox = unittest.mock.MagicMock(); sandbox.__enter__.return_value = session
        def answer(messages, tools, **kwargs):
            if messages[-1]['role'] == 'user' and '没有找到 /output/report.docx' in messages[-1]['content']:
                self.assertIn('汇总报告.docx', messages[-1]['content'])
                saved.append(1)
            return dict(content='已完成', model_name='stub')
        with patch('app.services.sandbox_backend_adapter.create_sandbox_session', return_value=sandbox), \
             patch('app.services.general_task_service._call_llm_with_tools', side_effect=answer) as model:
            data, _ = reports.generate_document(self.parent, b'fake-xlsx', '默认要求')
        self.assertTrue(data.startswith(b'PK')); self.assertEqual(model.call_count, 2)
        saved.clear()
        with patch('app.services.sandbox_backend_adapter.create_sandbox_session', return_value=sandbox), \
             patch('app.services.general_task_service._call_llm_with_tools', return_value=dict(content='写好了', model_name='stub')), \
             self.assertRaisesRegex(ValueError, 'report_docx_missing: 写好了'):
            reports.generate_document(self.parent, b'fake-xlsx', '默认要求')

    def test_repeated_code_is_retracted_with_reminder_then_stops(self):
        session = unittest.mock.MagicMock()
        session.write_text_file.return_value = (True, None)
        session.execute_command.return_value = (0, '63', '')
        sandbox = unittest.mock.MagicMock(); sandbox.__enter__.return_value = session
        seen, temps = [], []
        def answer(messages, tools, **kwargs):
            seen.append([dict(m) for m in messages]); temps.append(kwargs.get('temperature'))
            return dict(content='', model_name='stub', tool_calls=[dict(id=f'c{len(seen)}', function=dict(
                name='run_python', arguments=json.dumps(dict(code='print(63)'))))])
        with patch('app.services.sandbox_backend_adapter.create_sandbox_session', return_value=sandbox), \
             patch('app.services.general_task_service._call_llm_with_tools', side_effect=answer), \
             self.assertRaisesRegex(TimeoutError, 'report_repeating'):
            reports.generate_document(self.parent, b'fake-xlsx', '默认要求')
        self.assertEqual(session.execute_command.call_count, 2)  # Input check, then one model script.
        self.assertEqual(len(seen), 4)
        # The repeated call is never answered as a tool result; the reminder comes from the user.
        self.assertEqual(seen[2][-1]['role'], 'user'); self.assertIn('完全相同', seen[2][-1]['content'])
        self.assertNotIn('tool_calls', seen[2][-2])
        self.assertEqual(temps, [None, None, 0.7, 0.7])

    def test_python_error_with_readable_input_can_still_be_corrected(self):
        session = unittest.mock.MagicMock()
        session.write_text_file.return_value = (True, '')
        session.execute_command.side_effect = [(0, '', ''), (1, '', 'ValueError: bad model code'), (0, '已自查', '')]
        def collect(directory):
            root = Path(directory); root.mkdir(); (root/'report.docx').write_bytes(docx_bytes())
            return [dict(path='report.docx')]
        session.collect_output_artifacts.side_effect = collect
        sandbox = unittest.mock.MagicMock(); sandbox.__enter__.return_value = session
        history = []
        def answer(messages, tools, **kwargs):
            history.append([dict(m) for m in messages])
            n = len(history)
            if n == 3:
                return dict(content='已完成', model_name='stub')
            return dict(tool_calls=[dict(id=f't{n}', function=dict(name='run_python',
                arguments=json.dumps(dict(code=f'print({n})'))))], model_name='stub')
        limits = []
        with patch('app.services.sandbox_backend_adapter.create_sandbox_session', return_value=sandbox), \
                patch('app.services.general_task_service._call_llm_with_tools', side_effect=answer):
            data, name = reports.generate_document(self.parent, b'fake-xlsx', '汇总', limit_hits=limits)
        self.assertTrue(data.startswith(b'PK')); self.assertEqual(name, 'stub')
        tool_error = json.loads(history[1][-1]['content'])
        self.assertEqual(tool_error['exit_code'], 1)
        self.assertIn('ValueError', tool_error['stderr'])
        self.assertEqual(session.execute_command.call_count, 3)
        self.assertEqual(limits, [])

    def test_get_and_post_routes(self):
        from app.api.v1.skill_runs import router
        from app.api.deps import get_current_user, get_db
        from app.schemas.auth import CurrentUser
        app = FastAPI(); app.include_router(router)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id=self.owner, role='member', display_name='owner', auth_method='test')
        def db():
            with get_conn() as conn:
                yield conn
        app.dependency_overrides[get_db] = db
        client = TestClient(app)
        self.assertEqual(client.get(f'/skill-runs/{self.parent}/batch-report').status_code, 200)
        response = client.post(f'/skill-runs/{self.parent}/batch-report')
        self.assertEqual(response.status_code, 200, response.text)
        client.post(f'/skill-runs/{self.parent}/batch-report'); self.assertEqual(self.enqueue.await_count, 1)
