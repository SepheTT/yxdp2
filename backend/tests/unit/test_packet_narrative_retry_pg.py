"""Manual recovery uses private PG, synthetic inputs and deterministic transports."""
from tests.support import test_env  # noqa: F401
import json
from copy import deepcopy
from unittest.mock import patch
from tests.unit import test_packet_narrative_pg as fixture
from app.services import packet_narrative_runtime as runtime, general_task_service as tasks
from app.services import workflow_v2_iteration_store as store
from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET


class ManualNarrativeRetryPG(fixture.NarrativePG):
    # Run just this module's cases, rather than inheriting the complete suite.
    def timeout_once(self):
        import httpx
        original = self.model
        sent = []
        def model(messages, tools, **kwargs):
            if kwargs.get('source_context', {}).get('stage') == store.NARRATIVE_PROFILE and not sent:
                sent.append(1)
                budget = ACTIVE_TOOL_LOOP_BUDGET.get()
                budget.reserve_attempt(budget.payload(messages, tools, kwargs))
                budget.input_sent(messages)
                raise httpx.ReadTimeout('synthetic timeout after sending')
            return original(messages, tools, **kwargs)
        with patch.object(self, 'model', side_effect=model):
            parent, report, _ = self.exercise()
        return parent, report

    def test_manual_retry_is_single_use_and_success_is_reused(self):
        parent, report = self.timeout_once()
        key = report['preparation_ref']['preparation_key']
        with self.connection() as conn:
            before = deepcopy(store.narrative_items(conn, key))
        count = len(self.extract_calls)
        _, blocked, _ = self.exercise()
        self.assertEqual(len(self.extract_calls), count)
        self.assertGreater(blocked['completion']['uncompleted_pairs'], 0)
        from app.services import packet_narrative_retry_service as retry
        # Exercise runtime authorization separately from HTTP/creation gates.
        with self.connection() as conn:
            grant = retry.authorize(conn, source_run=parent, target=before[0],
                new_run_id='bound-by-test', actor_id=self.owner)
            conn.commit()
        original = runtime.prepare
        seen = []
        def bind(conn, host, *args, **kwargs):
            if not seen and not kwargs.get('kind'):
                bind_grant(conn, grant, host.run_id)
                seen.append(host.run_id)
            return original(conn, host, *args, **kwargs)
        def bind_grant(conn, grant, run_id):
            state = json.loads(conn.execute('SELECT retry_json FROM record_narrative_preparations WHERE preparation_key=%s', (key,)).fetchone()['retry_json'])
            state['authorizations'][grant['authorization_id']]['new_run_id'] = run_id
            conn.execute('UPDATE record_narrative_preparations SET retry_json=%s WHERE preparation_key=%s', (json.dumps(state), key))
            conn.commit()
        with patch.object(runtime, 'prepare', side_effect=bind):
            recovered_parent, recovered, _ = self.exercise()
        self.assertEqual(len(self.extract_calls), count + 1)
        self.assertEqual(recovered['completion']['uncompleted_pairs'], 0)
        with self.connection() as conn:
            originals = conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE iteration_node_id=%s ORDER BY item_index', ('prepare:'+key,)).fetchall()
            self.assertEqual(originals, before)
            old = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (parent['run_id'],)).fetchone()
            self.assertEqual(old, parent)
            grant_again = retry.authorize(conn, source_run=parent, target=before[0],
                new_run_id='must-not-be-used', actor_id=self.owner)
            self.assertEqual(grant_again['authorization_id'], grant['authorization_id'])
        _, future, _ = self.exercise()
        self.assertEqual(len(self.extract_calls), count + 1)
        self.assertEqual(future['preparation_ref']['new_calls'], 0)
        self.assertEqual(future['completion']['uncompleted_pairs'], 0)

    def retry_client(self, user_id, role):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1.skill_runs import router
        from app.schemas.auth import CurrentUser
        app = FastAPI()
        app.include_router(router, prefix='/api/v1')
        def db():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = db
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id=user_id, role=role,
            display_name='synthetic', auth_method='debug')
        return TestClient(app)

    def test_http_permissions_confirmation_admin_subject_and_idempotent_queued_replay(self):
        import uuid
        parent, report = self.timeout_once()
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET run_purpose='production_review' WHERE run_id=%s", (parent['run_id'],))
            conn.execute("UPDATE skills SET status='published' WHERE skill_id=%s", (self.sid,))
            conn.execute("UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s", (self.version_id,))
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.owner,))
            admin = uuid.uuid4().hex
            conn.execute("INSERT INTO users(user_id,username,password_hash,role,is_active,created_at,updated_at) VALUES(%s,%s,'synthetic','admin',true,'fixture','fixture')", (admin,admin))
        url = '/api/v1/skill-runs/'+parent['run_id']+'/retry-preparation'
        owner = self.retry_client(self.owner, 'member')
        self.assertEqual(owner.post(url, json={}).status_code, 409)
        self.assertIn(self.retry_client(uuid.uuid4().hex, 'member').post(url, json={'duplicate_cost_confirmed':True}).status_code, (403,404))
        self.assertEqual(self.retry_client(self.owner, 'viewer').post(url, json={'duplicate_cost_confirmed':True}).status_code, 403)
        from app.services.skill_runtime_policy import resolve_runtime_policy
        self.enterContext(patch.object(tasks, 'resolve_runtime_policy', side_effect=resolve_runtime_policy))
        # Simulate commit-before-submit crash, then retry from the same source.
        with patch.object(tasks._EXECUTOR, 'submit', side_effect=RuntimeError('synthetic lost launch')):
            with self.assertRaisesRegex(RuntimeError, 'synthetic lost launch'):
                launch = self.retry_client(admin,'admin').post(url, json={'duplicate_cost_confirmed':True})
                self.assertEqual(launch.status_code, 200, launch.text)
        with patch.object(tasks._EXECUTOR, 'submit') as submitted:
            first = owner.post(url, json={'duplicate_cost_confirmed':True})
            self.assertEqual(first.status_code, 200, first.text)
            again = owner.post(url, json={'duplicate_cost_confirmed':True})
            self.assertEqual(again.status_code, 200, again.text)
            self.assertEqual(first.json()['data']['run_id'], again.json()['data']['run_id'])
            self.assertEqual(submitted.call_count, 2)
        new_id = first.json()['data']['run_id']
        with self.connection() as conn:
            new = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(new_id,)).fetchone()
            self.assertEqual(new['user_id'], self.owner)
            self.assertIsNone(new['parent_run_id'])
            audit = conn.execute("SELECT payload_json FROM general_run_events WHERE run_id=%s AND event_type='preparation_retry_authorized'", (new_id,)).fetchall()
            self.assertEqual(len(audit),1)
            self.assertEqual(json.loads(audit[0]['payload_json'])['authorization']['actor_id'],admin)
            self.assertTrue(json.loads(audit[0]['payload_json'])['authorization']['duplicate_cost_confirmed'])

    def test_different_old_runs_cannot_authorize_the_same_predecessor(self):
        from app.services import packet_narrative_retry_service as retry
        parent, report = self.timeout_once()
        other, _, _ = self.exercise()
        with self.connection() as conn:
            target = store.narrative_items(conn, report['preparation_ref']['preparation_key'])[0]
            retry.authorize(conn, source_run=parent, target=target, new_run_id='one', actor_id=self.owner)
            with self.assertRaisesRegex(ValueError, '已创建重试'):
                retry.authorize(conn, source_run=other, target=target, new_run_id='two', actor_id=self.owner)

    def test_second_unknown_requires_new_confirmation_and_late_success_replays_after_aggregate_crash(self):
        from app.services import packet_narrative_retry_service as retry
        from app.services.check_items_contract import digest
        parent, report = self.timeout_once()
        key = report['preparation_ref']['preparation_key']
        with self.connection() as conn:
            target = store.narrative_items(conn, key)[0]
        original = runtime.prepare
        def authorize_for(source, item):
            def bound(conn, host, *args, **kwargs):
                if not kwargs.get('kind'):
                    retry.authorize(conn, source_run=source, target=item, new_run_id=host.run_id, actor_id=self.owner)
                    conn.commit()
                return original(conn, host, *args, **kwargs)
            return bound
        with patch.object(runtime,'prepare',side_effect=authorize_for(parent,target)):
            second, again = self.timeout_once()
        with self.connection() as conn:
            next_target = retry.target_for_run(conn, second)['item']
            self.assertNotEqual(next_target['iteration_node_id'],target['iteration_node_id'])
            old_hash = digest(conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(parent['run_id'],)).fetchone())
        count = len(self.extract_calls)
        _, blocked, _ = self.exercise()
        self.assertEqual(len(self.extract_calls),count)
        self.assertGreater(blocked['completion']['uncompleted_pairs'],0)
        real_finalize = runtime.narrative.finalize
        def crash(plan, results):
            if all(r['status']=='completed' for r in results):
                raise RuntimeError('synthetic crash before aggregate adoption')
            return real_finalize(plan,results)
        with patch.object(runtime,'prepare',side_effect=authorize_for(second,next_target)), patch.object(runtime.narrative,'finalize',side_effect=crash):
            # The existing entry seals the execution failure rather than returning a report.
            with patch.object(tasks,'_call_llm_with_tools',side_effect=self.model):
                self.preview(self.version_id)
        self.assertEqual(len(self.extract_calls),count+1)
        _, recovered, _ = self.exercise()
        self.assertEqual(recovered['completion']['uncompleted_pairs'],0)
        self.assertEqual(len(self.extract_calls),count+1)
        self.assertEqual(recovered['preparation_ref']['new_calls'],0)
        with self.connection() as conn:
            self.assertEqual(digest(conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(parent['run_id'],)).fetchone()),old_hash)

    def test_admin_cannot_retry_for_subject_demoted_to_viewer(self):
        from app.services import packet_narrative_retry_service as retry, skill_run_control_service as controls
        import asyncio
        parent, report = self.timeout_once()
        with self.connection() as conn:
            before = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
            conn.execute("UPDATE users SET role='viewer' WHERE user_id=%s",(self.owner,))
            with patch.object(controls,'read_run',return_value=('general',parent)), patch.object(tasks._EXECUTOR,'submit') as submit:
                with self.assertRaisesRegex(Exception,'原发起人当前没有运行权限'):
                    asyncio.run(retry.retry_run(conn,parent['run_id'],confirmed=True,user_id='synthetic-admin',role='admin'))
                submit.assert_not_called()
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'],before)
            self.assertEqual(json.loads(conn.execute('SELECT retry_json FROM record_narrative_preparations WHERE preparation_key=%s',
                (report['preparation_ref']['preparation_key'],)).fetchone()['retry_json']),{})

    def test_source_restarted_before_executor_lock_is_rejected(self):
        from contextlib import contextmanager
        import asyncio
        from app.services import packet_narrative_retry_service as retry, skill_run_control_service as controls
        parent, report = self.timeout_once()
        real_lock = store.executor_lock
        @contextmanager
        def restarted(conn, run_id):
            with real_lock(conn, run_id) as free:
                if run_id == parent['run_id']:
                    conn.execute("UPDATE general_runs SET status='queued' WHERE run_id=%s",(run_id,))
                    conn.commit()
                yield free
        with self.connection() as conn, patch.object(controls,'read_run',return_value=('general',parent)), patch.object(store,'executor_lock',restarted), patch.object(tasks._EXECUTOR,'submit') as submit:
            with self.assertRaisesRegex(Exception,'请等本次运行结束'):
                asyncio.run(retry.retry_run(conn,parent['run_id'],confirmed=True,user_id=self.owner,role='admin'))
            submit.assert_not_called()
            self.assertEqual(json.loads(conn.execute('SELECT retry_json FROM record_narrative_preparations WHERE preparation_key=%s',
                (report['preparation_ref']['preparation_key'],)).fetchone()['retry_json']),{})

    def test_reference_is_frozen_before_preparation_lock_is_released(self):
        from contextlib import contextmanager
        from app.services import packet_narrative_retry_service as retry
        real_lock, real_refs = runtime.preparation_lock, retry.references
        held = []
        @contextmanager
        def lock(*args):
            with real_lock(*args):
                held.append(True)
                try:
                    yield
                finally:
                    held.pop()
        def references(*args):
            self.assertTrue(held, 'a newer selected attempt can appear after unlock')
            return real_refs(*args)
        with patch.object(runtime,'preparation_lock',lock),patch.object(retry,'references',side_effect=references):
            _,report = self.timeout_once()
        self.assertTrue(report['preparation_ref']['segment_refs'])

    def test_same_recovery_contract_for_charge_and_laboratory_sources(self):
        for source, kind in [('FEE_DETAIL','CHARGE_ITEM'),('LABORATORY_REPORT','LAB_ITEM')]:
            with self.subTest(kind=kind):
                self.set_rows(2,data_source=source,data_type=kind)
                self.content['output_schema']['result_contract']['source_rows']['selections'][0]['data_types']=[kind]
                self.content['skill_config']['material_plan']['fact_preparation']['source_sets'][0]['data_types']=[kind]
                self.create_version()
                self.test_manual_retry_is_single_use_and_success_is_reused()

    def test_received_response_survives_processing_crash_without_resending(self):
        from app.services import packet_narrative_retry_service as retry
        parent, report = self.timeout_once()
        key = report['preparation_ref']['preparation_key']
        with self.connection() as conn:
            before = deepcopy(store.narrative_items(conn, key))
        original = runtime.prepare
        def authorized(conn, host, *args, **kwargs):
            if not kwargs.get('kind'):
                retry.authorize(conn, source_run=parent, target=before[0], new_run_id=host.run_id, actor_id=self.owner)
                conn.commit()
            return original(conn, host, *args, **kwargs)
        calls = len(self.extract_calls)
        with patch.object(runtime,'prepare',side_effect=authorized),patch.object(runtime.narrative,'process',side_effect=RuntimeError('synthetic process crash after response commit')),patch.object(tasks,'_call_llm_with_tools',side_effect=self.model):
            self.preview(self.version_id)
        self.assertEqual(len(self.extract_calls),calls+1)
        with self.connection() as conn:
            _, state = retry.state_for(conn,key)
            appended = retry.load_item(conn,next(iter(state['authorizations'].values()))['execution'])
            self.assertIsNone(appended['result_json'])
            self.assertTrue(json.loads(appended['attempts_json'])[-1]['narrative_response'])
        _, recovered, _ = self.exercise()
        self.assertEqual(recovered['completion']['uncompleted_pairs'],0)
        self.assertEqual(recovered['preparation_ref']['new_calls'],0)
        self.assertEqual(len(self.extract_calls),calls+1)
        with self.connection() as conn:
            self.assertEqual(store.narrative_items(conn,key),before)


# Reuse the setup/helpers without collecting inherited test cases a second time.
for name in list(dir(ManualNarrativeRetryPG)):
    if name.startswith('test_') and name not in ManualNarrativeRetryPG.__dict__:
        setattr(ManualNarrativeRetryPG, name, None)
