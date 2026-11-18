"""Offline regressions for the five generic defects; no production mutations."""
from tests.support import test_env  # noqa: F401
import copy
import os
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import psycopg
from psycopg.rows import dict_row
from app.services import general_task_service as general
from app.services import general_run_lifecycle_service as lifecycle
from app.services import skill_run_router_service as router
from app.services import ingest_service, kb_service
from app.services.document_identity_extractor import extract
from tests.unit.test_document_identity_extractor import row, chunk
from tests.unit import test_mineru_content_admission as admission_tests
from app.services import document_mineru_ir_service as mineru


class EnglishIdentityTests(unittest.TestCase):
    def card(self, text, **changes):
        r = row(); r.update(doc_type='drug_label', doc_title='Synthetic FDA label', **changes)
        return extract(r, [chunk(text)])

    def test_title_strengths_and_holder_have_exact_anchors(self):
        text = ('HIGHLIGHTS OF PRESCRIBING INFORMATION\n'
                'EXAMPLE®\n(atorvastatin calcium) tablets, for oral use\n'
                'DOSAGE FORMS AND STRENGTHS\nTablets: 10 mg, 20 mg, 40 mg and 80 mg\n'
                'Distributed by:\nExample Pharma LLC\n')
        card = self.card(text)
        self.assertEqual(card['product']['brand_name'], 'EXAMPLE')
        self.assertEqual(card['product']['generic_name'], 'atorvastatin calcium')
        self.assertEqual(card['product']['dosage_form'], 'tablets')
        self.assertEqual(card['product']['specifications'], ['10 mg', '20 mg', '40 mg', '80 mg'])
        self.assertEqual(card['product']['marketing_authorization_holder'], 'Example Pharma LLC')
        self.assertIsNone(card['product']['manufacturer'])
        for field in ('brand_name', 'generic_name', 'dosage_form', 'marketing_authorization_holder'):
            f = card['provenance']['product.'+field][0]
            self.assertEqual(text[f['char_start']:f['char_end']].strip(), card['product'][field])

    def test_shared_strength_units_and_manufactured_for(self):
        card = self.card('DEMO (rosuvastatin) tablets, for oral use\nTablets: 5, 10, 20, 40 mg\n'
                         'Manufactured for: Example Holder\nManufactured by: Example Factory')
        self.assertEqual(card['product']['specifications'], ['5 mg', '10 mg', '20 mg', '40 mg'])
        self.assertEqual(card['product']['marketing_authorization_holder'], 'Example Holder')
        self.assertEqual(card['product']['manufacturer'], 'Example Factory')

    def test_body_doses_and_ambiguous_names_are_not_identity(self):
        card = self.card('DEMO (drug one) tablets\nOTHER (drug two) tablets\nTake 10 mg daily.')
        self.assertIsNone(card['product']['generic_name'])
        self.assertIn('ambiguous_generic_name', card['issues'])
        self.assertEqual(card['product']['specifications'], [])

    def test_chinese_values_are_preserved(self):
        card = self.card('【药品名称】通用名称：示例片\n商品名：中文商品\n【规格】5mg\n'
                         '【生产企业】企业名称：中文厂\nDEMO (english salt) tablets\nTablets: 10 mg')
        self.assertEqual(card['product']['generic_name'], '示例片')
        self.assertEqual(card['product']['brand_name'], '中文商品')
        self.assertEqual(card['product']['specifications'], ['5mg'])

    def test_only_front_pages_can_establish_identity(self):
        r = row(); r.update(doc_type='drug_label', doc_title='Synthetic FDA label')
        card = extract(r, [chunk('Title', page=1), chunk('Body', page=2, unit='b', cid='b'),
                           chunk('DEMO (drug salt) tablets', page=3, unit='c', cid='c')])
        self.assertIsNone(card['product']['generic_name'])


class WorkerHealthTests(unittest.TestCase):
    def test_dedicated_and_legacy_health_match_enqueue(self):
        for live in (kb_service.KB_INGEST_QUEUE_NAME, kb_service.default_queue_name, None):
            with self.subTest(live=live), patch.object(kb_service, '_has_live_arq_worker', side_effect=lambda q: q == live):
                self.assertEqual(ingest_service._is_worker_alive(), live is not None)
                self.assertEqual(kb_service._resolve_enqueue_queue_name(kb_service.KB_INGEST_QUEUE_NAME),
                                 live or kb_service.default_queue_name)

    def test_health_uses_complete_redis_url_and_closes_connection(self):
        client = MagicMock(); client.exists.return_value = 1
        with patch('redis.Redis.from_url', return_value=client) as connect, \
             patch('app.core.config.get_settings', return_value=SimpleNamespace(redis_url='redis://:test@127.0.0.1:12345/15')):
            self.assertTrue(kb_service._has_live_arq_worker('arq:kb_ingest'))
        self.assertEqual(connect.call_args.args[0], 'redis://:test@127.0.0.1:12345/15')
        client.exists.assert_called_once_with('arq:kb_ingest:health-check')
        client.close.assert_called_once()


class GeneralCancelTests(unittest.IsolatedAsyncioTestCase):
    async def test_general_cancel_accepts_running_and_terminal_is_idempotent(self):
        for status in ('running', 'queued', 'success', 'failed', 'cancelled'):
            conn = MagicMock()
            with self.subTest(status=status), \
                 patch.object(router, '_load_skill_run_base_row', return_value={'runner_scope': 'general', 'user_id': 'u'}), \
                 patch.object(router, 'check_object_read_access', return_value=None), \
                 patch.object(router, 'fetch_one', side_effect=[{'inputs_json': '{}'},
                     {'status': status}, *([{'run_id': 'r'} if status == 'queued' else None] if status in ('queued', 'running') else []),
                     {'status': 'cancelled' if status == 'queued' else status, 'cancel_requested_at': 'now' if status in ('running', 'queued', 'cancelled') else None}]), \
                 patch.object(lifecycle, 'request_cancel_cascade') as cascade, \
                 patch('app.services.general_run_event_service.append_general_run_event') as event:
                result = await router.cancel_skill_run(conn, 'r', user_id='u', role='user', department=None, is_department_head=False)
            self.assertEqual(result['status'], 'cancelled' if status == 'queued' else status)
            self.assertEqual(cascade.call_count, int(status in ('queued', 'running')))
            self.assertEqual(event.call_count, int(status == 'queued'))

    async def test_general_cancel_keeps_access_control(self):
        with patch.object(router, '_load_skill_run_base_row', return_value={'runner_scope': 'general'}), \
             patch.object(router, 'fetch_one', return_value={'inputs_json': '{}'}), \
             patch.object(router, 'check_object_read_access', return_value='forbidden'), \
             patch.object(lifecycle, 'request_cancel_cascade') as cascade:
            with self.assertRaises(router.SkillRunRouteError):
                await router.cancel_skill_run(MagicMock(), 'r', user_id='other', role='user', department=None, is_department_head=False)
            cascade.assert_not_called()

    async def test_read_access_does_not_allow_cancelling_another_owners_run(self):
        with patch.object(router, '_load_skill_run_base_row', return_value={'runner_scope': 'general', 'user_id': 'owner'}), \
             patch.object(router, 'fetch_one', return_value={'inputs_json': '{}'}), \
             patch.object(router, 'check_object_read_access', return_value=None), \
             patch.object(lifecycle, 'request_cancel_cascade') as cascade:
            with self.assertRaises(router.SkillRunRouteError):
                await router.cancel_skill_run(MagicMock(), 'r', user_id='reader', role='user', department=None, is_department_head=False)
            cascade.assert_not_called()


class DefaultCancelTests(unittest.TestCase):
    def test_workflow_cancel_signal_is_saved_as_cancelled(self):
        conn = MagicMock()
        cm = MagicMock(); cm.__enter__.return_value = conn
        version = {'runtime_mode': 'workflow', 'compiled_dsl_json': '{"format":"general_workflow_v1"}'}
        def fetch(_conn, sql, params=()):
            if 'UPDATE general_runs' in sql: return {'run_id': 'r'}
            return {'user_id': 'u', 'run_purpose': 'studio_eval', 'inputs_json': '{}'}
        with patch.object(general, 'get_conn', return_value=cm), \
             patch.object(general, 'run_heartbeat_sync', return_value=nullcontext()), \
             patch.object(general, 'fetch_one', side_effect=fetch), \
             patch.object(general, '_enrich_version_with_skill_metadata', return_value=version), \
             patch.object(general, '_build_file_role_context', return_value={}), \
             patch.object(general, 'append_general_run_event'), \
             patch('app.services.general_workflow_runtime.execute_general_workflow', side_effect=ValueError('CANCELLED')) as workflow, \
             patch.object(general, 'mark_run_terminal') as terminal:
            general._run_task('r', {'input_text': 'test'}, version)
        workflow.assert_called_once()
        terminal.assert_called_once_with('r', 'cancelled', 'user_stop')

    def test_cancel_after_model_stops_before_any_tool(self):
        cancelled = False
        def check(_):
            if cancelled: raise lifecycle.GeneralRunCancelled()
        def model(*args, **kwargs):
            nonlocal cancelled
            cancelled = True
            return {'choices': [{'message': {'content': '', 'tool_calls': []}}]}
        with patch.object(lifecycle, 'run_heartbeat_sync', return_value=nullcontext()), \
             patch.object(lifecycle, 'check_general_run_control', side_effect=check), \
             patch.object(general, 'check_general_run_control', side_effect=check), \
             patch.object(general, '_build_system_prompt', return_value='test'), \
             patch.object(general, '_call_llm_with_tools', side_effect=model) as call:
            result = general._execute_default({}, 'test', run_id='r', tools=[{'type': 'function', 'function': {'name': 'unused'}}])
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(call.call_count, 1)

    def test_no_tools_cancel_after_model_does_not_finalize(self):
        stopped = False
        def check(_):
            if stopped: raise lifecycle.GeneralRunCancelled()
        def model(*args, **kwargs):
            nonlocal stopped
            stopped = True
            return 'discard this output'
        with patch.object(lifecycle, 'run_heartbeat_sync', return_value=nullcontext()), \
             patch.object(lifecycle, 'check_general_run_control', side_effect=check), \
             patch.object(general, 'check_general_run_control', side_effect=check), \
             patch.object(general, '_build_system_prompt', return_value='test'), \
             patch.object(general, '_call_llm_raw', side_effect=model), \
             patch.object(general, '_finalize_default_result') as finalize:
            result = general._execute_default({}, 'test', run_id='r')
        self.assertEqual(result['status'], 'cancelled')
        finalize.assert_not_called()


class HeartbeatReaperTests(unittest.TestCase):
    def test_real_sql_old_null_stale_fresh_and_terminal(self):
        with psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row) as conn:
            conn.execute('CREATE TEMP TABLE general_runs (run_id text,status text,scheduled_task_id text,started_at text,created_at text,inputs_json text,last_heartbeat_at timestamptz,cancel_requested_at timestamptz,error_text text,error_stage text,ended_at text,parent_run_id text,user_id text,options_json text, output text, output_object_json text, trace_json text, agent_trace_json text, skill_version_snapshot_json text, completion_state text, limit_codes text[], completion_summary_json text)')
            # Match the scheduling fields used by the production reaper. The
            # temporary table shadows the migrated table, so it needs these too.
            conn.execute('''CREATE TEMP TABLE scheduled_tasks (
                task_id text, trigger_type text NOT NULL DEFAULT 'cron', run_at text,
                completed_at text, is_active boolean NOT NULL DEFAULT TRUE,
                next_run_at text, current_run_id text, lease_acquired_at text,
                last_run_id text, last_run_status text, last_run_at text,
                total_runs int DEFAULT 0, total_failures int DEFAULT 0, updated_at text)''')
            now = datetime.now(timezone.utc); old = (now-timedelta(hours=4)).isoformat()
            next_run = (now+timedelta(hours=1)).isoformat()
            task_ids = {'null': 'task', 'once': 'once-task', 'fresh': 'fresh-task', 'terminal': 'terminal-task'}
            for rid, status, heartbeat in [('null', 'running', None), ('stale', 'running', now-timedelta(minutes=11)),
                                            ('fresh', 'running', now), ('terminal', 'success', None), ('queued', 'queued', None),
                                            ('once', 'running', now-timedelta(minutes=11))]:
                conn.execute('INSERT INTO general_runs(run_id,status,started_at,created_at,inputs_json,last_heartbeat_at,scheduled_task_id) VALUES (%s,%s,%s,%s,%s,%s,%s)',
                             (rid,status,old,old,'{}',heartbeat,task_ids.get(rid)))
            for task_id, rid, trigger in [('task', 'null', 'cron'), ('once-task', 'once', 'run_at'),
                                           ('fresh-task', 'fresh', 'run_at'), ('terminal-task', 'terminal', 'run_at'),
                                           ('unrelated-task', 'stale', 'cron')]:
                conn.execute('''INSERT INTO scheduled_tasks(task_id,current_run_id,trigger_type,run_at,next_run_at)
                    VALUES (%s,%s,%s,%s,%s)''', (task_id,rid,trigger,next_run if trigger == 'run_at' else None,next_run))
            before = {r['task_id']: r for r in conn.execute('SELECT * FROM scheduled_tasks')}
            with patch.object(general, 'append_general_run_event'), patch.object(general, 'get_settings', return_value=SimpleNamespace(general_run_stale_heartbeat_seconds=600)):
                self.assertEqual(general.janitor_cleanup_stale_general_runs(conn), 4)
                self.assertEqual(general.janitor_cleanup_stale_general_runs(conn), 0)
            rows = {r['run_id']: r for r in conn.execute('SELECT * FROM general_runs')}
            self.assertEqual(rows['fresh']['status'], 'running')
            self.assertEqual(rows['terminal']['status'], 'success')
            self.assertEqual(rows['null']['error_stage'], '服务重启或进程中断，运行已终止，可重新运行')
            self.assertIn('可重新运行', rows['null']['error_text'])
            for rid in ('null', 'stale', 'queued', 'once'):
                self.assertEqual(rows[rid]['status'], 'failed')
            tasks = {r['task_id']: r for r in conn.execute('SELECT * FROM scheduled_tasks')}
            for task_id, rid in [('task', 'null'), ('once-task', 'once')]:
                self.assertIsNone(tasks[task_id]['current_run_id'])
                self.assertEqual(tasks[task_id]['last_run_id'], rid)
                self.assertEqual(tasks[task_id]['last_run_status'], 'failed')
                self.assertEqual(tasks[task_id]['total_runs'], 1)
                self.assertEqual(tasks[task_id]['total_failures'], 1)
            self.assertTrue(tasks['task']['is_active'])
            self.assertEqual(tasks['task']['next_run_at'], next_run)
            self.assertIsNone(tasks['task']['completed_at'])
            self.assertFalse(tasks['once-task']['is_active'])
            self.assertIsNone(tasks['once-task']['next_run_at'])
            self.assertIsNotNone(tasks['once-task']['completed_at'])
            for task_id in ('fresh-task', 'terminal-task', 'unrelated-task'):
                self.assertEqual(tasks[task_id], before[task_id])

    def test_durable_cancel_control_writes_heartbeat_only_for_live_run(self):
        for status, requested in [('running', None), ('running', 'now'), ('cancelled', 'now')]:
            cm = MagicMock(); conn = cm.__enter__.return_value
            with self.subTest(status=status, requested=requested), \
                 patch.object(lifecycle, 'bounded_run_connection', return_value=cm), \
                 patch.object(lifecycle, 'fetch_one', return_value={'status': status, 'cancel_requested_at': requested}), \
                 patch.object(lifecycle, '_update_heartbeat_sync') as beat:
                if requested:
                    with self.assertRaises(lifecycle.GeneralRunCancelled): lifecycle.check_general_run_control('r')
                    beat.assert_not_called()
                else:
                    lifecycle.check_general_run_control('r')
                    beat.assert_called_once_with('r', conn)

    def test_concurrent_heartbeat_winner_is_not_failed(self):
        stale = dict(run_id='r', status='running', inputs_json='{}')
        with patch.object(general, 'get_settings', return_value=SimpleNamespace(general_run_stale_heartbeat_seconds=600)), \
             patch.object(general, 'fetch_all', return_value=[stale]), \
             patch.object(general, 'fetch_one', return_value=None) as update, \
             patch.object(general, 'append_general_run_event') as event:
            self.assertEqual(general.janitor_cleanup_stale_general_runs(MagicMock()), 0)
        self.assertIn('last_heartbeat_at', update.call_args.args[1])
        event.assert_not_called()


class MisclassifiedMarginTests(unittest.TestCase):
    setUp = admission_tests.MineruContentAdmissionTests.setUp

    def test_unique_ingredients_and_holder_survive_parser_header_role(self):
        raw = copy.deepcopy(self.raw)
        raw['pages'][0]['items'] = [dict(self.body, type='page_header', bbox=[160, 80, 870, 142],
                                      content={'text': 'Inactive Ingredients: example filler. Distributed by Example Pharma.'})]
        blocks = mineru.normalize_mineru_blocks(manifest={'source_file_sha256': self.source_hash,
            'mineru_content_policy': mineru.MINERU_CONTENT_POLICY}, structured_content=raw, source_path=self.path)
        self.assertEqual(blocks[0]['role_hint'], 'body')
        self.assertEqual(blocks[0]['source_boundary_status'], 'ocr_accepted')

    def test_administrative_footer_is_still_excluded(self):
        raw = copy.deepcopy(self.raw)
        raw['pages'][0]['items'] = [dict(self.body, type='page_footer', bbox=[50,965,190,979], content={'text': 'Reference ID: 1234567'})]
        blocks = mineru.normalize_mineru_blocks(manifest={'source_file_sha256': self.source_hash,
            'mineru_content_policy': mineru.MINERU_CONTENT_POLICY}, structured_content=raw, source_path=self.path)
        self.assertEqual(blocks[0]['role_hint'], 'footer')
        self.assertEqual(blocks[0]['source_boundary_status'], 'not_applicable')
