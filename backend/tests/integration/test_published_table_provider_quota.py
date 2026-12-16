"""Published table and automatic report against test PG, Redis and fake HTTP."""

from tests.support import test_env  # noqa: F401

import asyncio
import base64
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from threading import Event, Lock, local
from time import monotonic
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
import redis
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.v1.skill_runs import router
from app.core.config import get_settings
from app.core.database import get_conn, holds_open_transaction
from app.llm.key_manager import reset_key_manager_cache
from app.llm import provider_quota as quota
from app.schemas.auth import CurrentUser
from app.services import batch_report_service as reports, general_task_service as tasks, user_table_review
from app.services import deep_agent_tool_runtime_service as tool_runtime
from app.services.general_workflow_v2_service import prepare_workflow_v2_run
from app.services.llm_registry_service import create_model, create_provider
from app.services.table_review_entry_service import preview
from tests.support.pg_temp_schema import clear_runtime_caches, set_up_temp_pg_schema
from tests.unit.test_batch_report_service import SHAPE


class PublishedTableQuotaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='published_quota')

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            'FEATURE_GENERAL_ENGINE': 'true',
            'FEATURE_GENERAL_WORKFLOW_V2': 'true',
            'DEEP_AGENT_TOOL_RUNTIME_ENABLED': 'true',
            'LLM_ENABLED': 'true',
            'LLM_MOCK_MODE': 'false',
            'MODEL_REGISTRY_ENABLED': 'true',
            'SETTINGS_ENCRYPTION_KEY': base64.b64encode(bytes(32)).decode(),
        }))
        clear_runtime_caches()
        self.addCleanup(clear_runtime_caches)
        reset_key_manager_cache()
        self.addCleanup(reset_key_manager_cache)
        self.settings = get_settings()
        self.redis = redis.Redis.from_url(self.settings.redis_url)
        self.addCleanup(self.redis.close)
        self.assertTrue(self.redis.ping())
        self.user, self.child, self.child_version, self.wrapper, self.wrapper_version, self.file_id = (
            uuid4().hex for _ in range(6)
        )
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bundle = root / 'bundle'
        self.bundle.mkdir()
        self.csv = root / 'items.csv'
        self.csv.write_text('对象,值\nA,1\nB,2\nC,3\n', encoding='utf-8')
        self.mapping = dict(sheet='CSV', header_rows=[1], data_start_row=2,
            column_mapping={'对象': 'A', '值': 'B'}, mapping_version='user-table-coordinates/v1')

    def install(self, max_concurrency):
        with get_conn() as conn:
            provider = create_provider(conn, provider_name=self.wrapper, display_name='Synthetic',
                api_base='https://provider.invalid/v1', api_key='synthetic-only')
            self.provider_id = provider['provider_id']
            create_model(conn, provider_id=self.provider_id, model_alias=self.wrapper,
                model_name='synthetic-model', display_name=None, capabilities=['chat'], is_default_chat=True)
            conn.execute("""INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                VALUES(%s,%s,'synthetic','member','test','test')""", (self.user, self.user))
            for skill in (self.child, self.wrapper):
                conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,
                    applicable_review_type,execution_profile,skill_scope,status,owner_user_id,
                    visibility_scope,created_at,updated_at)
                    VALUES(%s,'synthetic table',%s,'general','general','general_flexible','general',
                    'published',%s,'user','test','test')""", (skill, skill, self.user))
            conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,
                runtime_mode,runtime_status,execution_protocol,is_published,input_schema_json,output_schema_json,
                bundle_root_path,created_at)
                VALUES(%s,%s,'v1','deep_agent','ready','tool_runtime_v1',1,%s,%s,%s,'test')""", (
                self.child_version, self.child,
                json.dumps({'fields': [{'key': 'input', 'type': 'text', 'required': True}]}),
                json.dumps({'result_contract': {'kind': 'text'}, 'author_shape': SHAPE,
                            'batch_report': {'requirement': '按结论汇总'}}),
                str(self.bundle),
            ))
            graph = user_table_review.definition('核对每个对象',
                reviewer={'skill_id': self.child, 'skill_version_id': self.child_version},
                max_concurrency=max_concurrency)
            graph, _, _ = prepare_workflow_v2_run(conn, parent_skill_id=self.wrapper,
                workflow_definition=graph, user_id=self.user, is_admin=False)
            conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,
                runtime_mode,runtime_status,is_published,compiled_dsl_json,created_at)
                VALUES(%s,%s,'v1','workflow','ready',1,%s,'test')""",
                (self.wrapper_version, self.wrapper, json.dumps(graph)))
            data = self.csv.read_bytes()
            conn.execute("""INSERT INTO files(file_id,original_name,stored_path,storage_key,file_sha256,
                file_size_bytes,source_channel,owner_user_id,visibility_scope,created_at)
                VALUES(%s,%s,%s,%s,%s,%s,'library',%s,'user','test')""",
                (self.file_id, self.csv.name, str(self.csv), self.file_id + '/' + self.csv.name,
                 hashlib.sha256(data).hexdigest(), len(data), self.user))
            conn.commit()

    def launch(self):
        app = FastAPI()
        app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            self.user, 'member', 'synthetic', 'test', 'standard')
        with get_conn() as conn:
            material = preview(conn, file_id=self.file_id, mapping=self.mapping,
                               user_id=self.user, generic=True)
        self.assertTrue(material['ready'])
        with patch.object(tasks._EXECUTOR, 'submit') as submit, TestClient(app) as client:
            response = client.post('/api/v1/skill-runs/table-review/start', json={
                'skill_id': self.wrapper, 'skill_version_id': self.wrapper_version,
                'file_id': self.file_id, 'mapping': self.mapping, 'material_hash': material['material_hash'],
            })
        self.assertEqual(response.status_code, 200, response.text)
        submit.assert_called_once()
        self.run_id = response.json()['data']['run_id']
        worker, run_id, payload, version = submit.call_args.args
        self.assertEqual(run_id, self.run_id)
        return worker, payload, version

    def replay(self, *, reject_first_child, max_concurrency=1):
        concurrent = max_concurrency > 1
        if concurrent:
            self.csv.write_text('对象,值\n' + ''.join(f'对象{row},{row}\n' for row in range(max_concurrency)),
                                encoding='utf-8')
        self.install(max_concurrency)
        worker, payload, version = self.launch()
        breaker = quota.circuit(self.settings)
        open_key, gate_key = breaker.keys(self.provider_id)
        self.addCleanup(self.redis.delete, open_key, gate_key)
        original_admit = quota._wait_or_admit
        original_probe = quota.QuotaCircuit.admit
        original_trip = quota.QuotaCircuit.trip
        original_jitter = quota.random.uniform
        original_child = tasks.run_skill_sync
        original_runtime = tool_runtime.run_tool_runtime_agent
        real_client = httpx.Client
        observations, http_statuses = [], []
        phase = 'child'
        runtime_context = local()
        coordination = Lock()
        gate_opened = Event()
        trigger_elected = False
        blocked_children = 0
        staggered_children = 0

        def observe_child(conn, **kwargs):
            runtime_context.host = conn
            try:
                return original_child(conn, **kwargs)
            finally:
                del runtime_context.host

        def observe_runtime(**kwargs):
            self.assertIs(runtime_context.host, kwargs['host_conn'])
            runtime_context.in_tool_runtime = True
            try:
                return original_runtime(**kwargs)
            finally:
                del runtime_context.in_tool_runtime

        def observe_admission(circuit, provider, budget, **kwargs):
            nonlocal trigger_elected
            in_tool_runtime = getattr(runtime_context, 'in_tool_runtime', False)
            if concurrent and in_tool_runtime:
                with coordination:
                    trigger = not trigger_elected
                    trigger_elected = True
                if not trigger:
                    self.assertTrue(gate_opened.wait(timeout=15), 'trigger did not open quota gate')
            reason = self.redis.get(open_key)
            host = getattr(runtime_context, 'host', None)
            entry = dict(phase=phase, open_transaction=holds_open_transaction(), budget=budget, open_reason=reason,
                         in_tool_runtime=in_tool_runtime,
                         host_transaction=host.info.transaction_status.name if host is not None else None)
            runtime_context.admission = entry
            observations.append(entry)
            if host is not None:
                pid = host.info.backend_pid
                with get_conn() as observer:
                    self.assertNotEqual(observer.info.backend_pid, pid)
                    locks = observer.execute('''SELECT pid,classid,objid,objsubid,mode FROM pg_locks
                        WHERE pid=%s AND locktype='advisory' AND granted''', (pid,)).fetchall()
                entry['advisory_locks'] = locks
                self.assertEqual(locks, [], entry)
            if reason == b'insufficient_quota' and budget > 0 and (not concurrent or phase == 'report'):
                self.redis.pexpire(gate_key, 50)
            admitted = original_admit(circuit, provider, budget, **kwargs)
            entry['waited'] = admitted[1]
            return admitted

        def observe_trip(circuit, provider, *args):
            original_trip(circuit, provider, *args)
            if concurrent and phase == 'child':
                gate_opened.set()

        def observe_probe(circuit, provider):
            nonlocal blocked_children
            entry = getattr(runtime_context, 'admission', {})
            try:
                token = original_probe(circuit, provider)
            except quota.ProviderQuotaExhausted as error:
                if concurrent and entry.get('in_tool_runtime') and error.waitable:
                    with coordination:
                        if not entry.get('initially_blocked'):
                            entry['initially_blocked'] = True
                            blocked_children += 1
                            if blocked_children == max_concurrency - 1:
                                # Every follower has entered the real wait loop while the gate was closed.
                                self.redis.pexpire(gate_key, 50)
                raise
            if token is not None:
                entry['probe'] = True
            return token

        def stagger(minimum, maximum):
            nonlocal staggered_children
            entry = getattr(runtime_context, 'admission', {})
            if not concurrent or not entry.get('in_tool_runtime'):
                return original_jitter(minimum, maximum)
            self.assertEqual((minimum, maximum), (0, 3))
            with coordination:
                staggered_children += 1
                delay = staggered_children * .1
            entry['stagger'] = (monotonic(), delay)
            return delay

        def handle(request):
            self.assertEqual(request.url.host, 'provider.invalid')
            entry = runtime_context.admission
            entry['sent_at'] = monotonic()
            if reject_first_child and phase == 'child' and not http_statuses:
                entry['status'] = 429
                http_statuses.append(429)
                return httpx.Response(429, json={'error': {'code': 'insufficient_quota'}})
            entry['status'] = 200
            http_statuses.append(200)
            content = '总体结论：合理\n已核对合成对象。' if phase == 'child' else '已完成汇总'
            payload = json.loads(request.content)
            message = {'content': content}
            finish = 'stop'
            if any(tool['function']['name'] == 'submit_result' for tool in payload.get('tools', [])):
                message = {'tool_calls': [{'index': 0, 'id': 'call1', 'type': 'function',
                    'function': {'name': 'submit_result', 'arguments': json.dumps({'结论': '通过'})}}]}
                finish = 'tool_calls'
            if not payload.get('stream'):
                return httpx.Response(200, json={'choices': [{'message': message, 'finish_reason': finish}]})
            chunk = {'choices': [{'delta': message, 'finish_reason': finish}]}
            return httpx.Response(200, content=f'data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n'.encode())

        with patch.object(tasks.httpx, 'Client', side_effect=lambda **kw: real_client(
                transport=httpx.MockTransport(handle), **kw)), \
             patch.object(quota, 'COOLDOWN_SECONDS', 30), \
             patch.object(quota, '_wait_or_admit', side_effect=observe_admission), \
             patch.object(quota.QuotaCircuit, 'trip', new=observe_trip), \
             patch.object(quota.QuotaCircuit, 'admit', new=observe_probe), \
             patch.object(quota.random, 'uniform', new=stagger), \
             patch.object(tasks, 'run_skill_sync', side_effect=observe_child), \
             patch.object(tool_runtime, 'run_tool_runtime_agent', side_effect=observe_runtime):
            worker(self.run_id, payload, version)
            self.assertFalse(any(entry.get('advisory_locks') for entry in observations), observations)
            with get_conn() as conn:
                parent = conn.execute('SELECT status,error_text FROM general_runs WHERE run_id=%s',
                                      (self.run_id,)).fetchone()
                items = conn.execute('''SELECT status,error_code,
                    COALESCE(child_run_id, result_json::jsonb #>> '{child_run,run_id}') AS run_id
                    FROM workflow_v2_iteration_items
                    WHERE parent_run_id=%s ORDER BY item_index''', (self.run_id,)).fetchall()
                queued_report = conn.execute('SELECT status,trigger FROM batch_reports WHERE parent_run_id=%s',
                                             (self.run_id,)).fetchone()
            self.assertIsNotNone(queued_report, (parent, items, observations))
            self.assertEqual(queued_report, {'status': 'pending', 'trigger': 'auto'})
            phase = 'report'
            # The automatic worker can arrive while another caller has the same provider open.
            breaker.trip(self.provider_id, 'insufficient_quota')
            asyncio.run(reports.run_batch_report_job({}, self.run_id))

        with get_conn() as conn:
            report = conn.execute('SELECT status,docx_path,xlsx_path,model_name FROM batch_reports WHERE parent_run_id=%s',
                                  (self.run_id,)).fetchone()
            audit = conn.execute('''SELECT task_name,source_kind,source_id,status_code,error_kind,
                logical_call_id,retry_index,
                generation_params_json ? 'budget_attempt_id' AS has_budget_attempt
                FROM llm_call_audit WHERE provider_id=%s ORDER BY created_at''', (self.provider_id,)).fetchall()
        report_calls = [entry for entry in observations if entry['phase'] == 'report']
        self.assertEqual(report_calls, [])
        self.assertEqual(report['status'], 'done', report)
        self.assertTrue(report['docx_path'].startswith('exports/batch-blueprint-'))
        self.assertTrue(report['xlsx_path'].startswith('exports/batch-blueprint-'))
        self.assertIsNone(report['model_name'])
        self.assertFalse(any(row['task_name'] == 'generate_report' for row in audit), audit)
        return parent, items, observations, audit

    def test_healthy_children_and_automatic_report_waiting(self):
        parent, items, _, audit = self.replay(reject_first_child=False)
        self.assertEqual([item['status'] for item in items], ['success'] * 3, (parent, items, audit))
        self.assertTrue(all(row['status_code'] == 200 for row in audit), audit)

    def test_published_children_wait_out_provider_quota(self):
        parent, items, observations, audit = self.replay(reject_first_child=True)
        child_calls = [entry for entry in observations if entry['phase'] == 'child']
        self.assertTrue(child_calls, (parent, items, audit))
        runtime_calls = [entry for entry in child_calls if entry['in_tool_runtime']]
        self.assertEqual(len(runtime_calls), 3, child_calls)
        self.assertTrue(all(entry['host_transaction'] == 'IDLE' and entry.get('advisory_locks') == []
                            for entry in child_calls), child_calls)
        child_audit = [row for row in audit if row['task_name'] == 'general_task']
        self.assertTrue(child_audit, audit)
        self.assertTrue(all(row['source_kind'] == 'general_run' and
                            not row['has_budget_attempt'] for row in child_audit),
                        child_audit)
        self.assertEqual(sum(row['status_code'] == 429 for row in child_audit), 1, child_audit)
        self.assertTrue(all(row['status_code'] in (200, 429) for row in child_audit), child_audit)
        with self.subTest('published child admission'):
            self.assertTrue(all(not entry['open_transaction'] and entry['budget'] > 0
                                for entry in child_calls), child_calls)
            self.assertTrue(any(entry.get('waited') for entry in runtime_calls), runtime_calls)
        with self.subTest('only the triggering row fails'):
            self.assertEqual([item['status'] for item in items], ['failed', 'success', 'success'],
                             (items, child_calls, child_audit))

    def test_triggering_row_recovers_when_insufficient_quota_resend_is_enabled(self):
        self.enterContext(patch.dict(os.environ, {'LLM_REJECTION_REQUEUE_CODES': 'insufficient_quota'}))
        parent, items, observations, audit = self.replay(reject_first_child=True)
        child_calls = [entry for entry in observations if entry['phase'] == 'child']
        self.assertTrue(all(not entry['open_transaction'] and entry.get('advisory_locks') == []
                            for entry in child_calls), child_calls)
        self.assertEqual([item['status'] for item in items], ['success'] * 3, (parent, items, audit))
        child_audit = [row for row in audit if row['task_name'] == 'general_task']
        [rejection] = [row for row in child_audit if row['status_code'] == 429]
        same_call = [row for row in child_audit if row['logical_call_id'] == rejection['logical_call_id']]
        self.assertEqual([(row['retry_index'], row['status_code']) for row in same_call],
                         [(rejection['retry_index'], 429), (rejection['retry_index'] + 1, 200)])
        self.assertTrue(any(entry.get('waited') for entry in child_calls if entry['in_tool_runtime']), child_calls)

    def test_triggering_row_still_fails_when_waiting_is_forbidden(self):
        self.enterContext(patch.dict(os.environ, {'LLM_REJECTION_REQUEUE_CODES': 'insufficient_quota'}))
        self.enterContext(patch.object(quota, 'wait_blocked', return_value=True))
        _, items, _, audit = self.replay(reject_first_child=True)
        self.assertEqual(items[0]['status'], 'failed', (items, audit))
        child_audit = [row for row in audit if row['task_name'] == 'general_task']
        self.assertEqual(sum(row['status_code'] == 429 for row in child_audit), 1, child_audit)

    def test_published_concurrent_children_share_probe_and_stagger(self):
        _, items, observations, audit = self.replay(reject_first_child=True, max_concurrency=4)
        runtime_calls = [entry for entry in observations if entry['in_tool_runtime']]
        self.assertEqual(len(runtime_calls), 4, runtime_calls)
        self.assertTrue(all(not entry['open_transaction'] and entry['budget'] > 0 for entry in runtime_calls),
                        runtime_calls)
        followers = [entry for entry in runtime_calls if entry.get('initially_blocked')]
        self.assertEqual(len(followers), 3, runtime_calls)
        self.assertTrue(all(entry['waited'] and entry['status'] == 200 for entry in followers), followers)
        [probe] = [entry for entry in followers if entry.get('probe')]
        self.assertNotIn('stagger', probe)
        staggered = [entry for entry in followers if entry is not probe]
        self.assertCountEqual([entry['stagger'][1] for entry in staggered], [.1, .2])
        for entry in staggered:
            started, delay = entry['stagger']
            self.assertGreaterEqual(entry['sent_at'] - started, delay)
        [rejection] = [row for row in audit if row['status_code'] == 429]
        self.assertCountEqual([(item['run_id'], item['status']) for item in items if item['status'] != 'success'],
                              [(rejection['source_id'], 'failed')])
        self.assertEqual(len([item for item in items if item['status'] == 'success']), 3)
