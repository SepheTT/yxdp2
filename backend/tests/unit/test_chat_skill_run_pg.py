"""C: real local PostgreSQL transactions, concurrent launches and live ACL checks.

Only transports/executor/model resolution are faked by the existing encounter fixture.
No real model, remote host, application database or environment file is used.
"""
from tests.support import test_env  # noqa: F401
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import unittest
import uuid
from unittest.mock import patch

from fastapi import HTTPException
from app.core import database_pg as db
from app.schemas.skill_runs import ChatRunOrigin, SkillRunCreateRequest
from app.services import chat_skill_run_service as chat, chat_service, general_task_service as tasks
from app.services import patient_record_run_context as contexts, skill_run_router_service as router
from app.services import agent_session_lifecycle_service as lifecycle
from tests.unit import test_skill_run_encounter_contract as fixture


class ChatSkillRunPG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Private schemas do not share DDL. Avoid unrelated suites' global startup lock.
        with patch.object(db, 'SCHEMA_MIGRATION_LOCK_ID', uuid.uuid4().int % (2**63)):
            fixture.EncounterInputPGContracts.setUpClass.__func__(cls)
    tearDownClass = classmethod(fixture.EncounterInputPGContracts.tearDownClass.__func__)
    connection = fixture.EncounterInputPGContracts.connection
    client = fixture.EncounterInputPGContracts.client
    upload = fixture.EncounterInputPGContracts.upload
    encounter = fixture.EncounterInputPGContracts.encounter
    readable = fixture.EncounterInputPGContracts.readable
    raw = fixture.EncounterInputPGContracts.raw

    def setUp(self):
        fixture.EncounterInputPGContracts.setUp(self)
        self.session_id = str(uuid.uuid4())
        self.request_id = str(uuid.uuid4())
        with self.connection() as conn:
            conn.execute("""INSERT INTO chat_sessions(session_id,user_id,runtime_kind,title,created_at,updated_at)
                VALUES(%s,%s,'pi_v1','test','test','test')""", (self.session_id, self.owner))
        self.stack.enter_context(patch.object(router, '_ensure_general_engine_enabled'))

    def payload(self, text='原始要求'):
        return SkillRunCreateRequest(skill_id=self.sid, skill_version_id=self.svid, general_input=self.raw(),
            chat_origin=ChatRunOrigin(session_id=self.session_id, client_request_id=self.request_id, user_text=text))

    def create(self, conn, payload=None):
        return asyncio.run(router.create_skill_run(conn, payload or self.payload(), user_id=self.owner,
                                                   is_admin=False, role='member'))

    def counts(self, conn):
        queries = [
            ('SELECT count(*) AS n FROM general_runs WHERE user_id=%s', self.owner),
            ('SELECT count(*) AS n FROM encounter_run_bindings b JOIN general_runs r ON r.run_id=b.run_id WHERE r.user_id=%s', self.owner),
            ('SELECT count(*) AS n FROM chat_messages WHERE session_id=%s', self.session_id),
            ('SELECT count(*) AS n FROM chat_skill_run_links WHERE session_id=%s', self.session_id)]
        return tuple(conn.execute(q, (v,)).fetchone()['n'] for q, v in queries)

    def test_same_id_same_body_single_run_and_disconnect_after_commit_replay(self):
        # The service has committed, but its caller never receives the response.
        with self.assertRaises(ConnectionError):
            with self.connection() as conn:
                self.create(conn)
                raise ConnectionError('response lost after COMMIT')
        with self.connection() as conn:
            first = conn.execute('SELECT run_id FROM chat_skill_run_links WHERE session_id=%s', (self.session_id,)).fetchone()
            with patch.object(contexts, 'bind_run', side_effect=AssertionError('replay must not freeze again')):
                replay = self.create(conn)
            self.assertEqual(first['run_id'], replay['run_id'])
            self.assertEqual(self.counts(conn), (1, 1, 2, 1))
            rows = conn.execute('SELECT * FROM chat_messages WHERE session_id=%s ORDER BY seq', (self.session_id,)).fetchall()
            self.assertEqual([r['message_type'] for r in rows], ['skill_run_request', 'skill_run_card'])
            self.assertEqual(rows[0]['content'], '原始要求')
            self.assertEqual(set(json.loads(rows[1]['artifact_json'])), {'schema', 'run_id', 'link_id'})
            self.assertEqual(conn.execute('SELECT message_count FROM chat_sessions WHERE session_id=%s',
                                         (self.session_id,)).fetchone()['message_count'], 2)
        self.assertEqual(self.submit.submit.call_count, 1)

    def test_same_id_different_body_409(self):
        with self.connection() as conn: self.create(conn)
        with self.connection() as conn:
            with self.assertRaises(HTTPException) as error: self.create(conn, self.payload('已修改'))
            self.assertEqual(error.exception.status_code, 409)
            conn.commit()
            self.assertEqual(self.counts(conn), (1, 1, 2, 1))

    def test_concurrent_identical_requests_create_and_enqueue_once(self):
        barrier = threading.Barrier(2)
        def send():
            with self.connection() as conn:
                barrier.wait(timeout=10)
                return self.create(conn)['run_id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: send(), range(2)))
        self.assertEqual(results[0], results[1])
        with self.connection() as conn: self.assertEqual(self.counts(conn), (1, 1, 2, 1))
        self.assertEqual(self.submit.submit.call_count, 1)

    def test_concurrent_conflicting_requests_one_409(self):
        barrier = threading.Barrier(2)
        def send(text):
            with self.connection() as conn:
                barrier.wait(timeout=10)
                try: return self.create(conn, self.payload(text))['run_id']
                except HTTPException as exc: return exc.status_code
        with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(send, ['a', 'b']))
        self.assertEqual(results.count(409), 1)
        with self.connection() as conn: self.assertEqual(self.counts(conn), (1, 1, 2, 1))

    def test_message_failure_rolls_back_run_binding_both_messages_and_counters(self):
        original = chat_service.append_message
        def fail(*args, **kwargs):
            result = original(*args, **kwargs)
            if kwargs.get('message_type') == 'skill_run_card': raise RuntimeError('message write failed')
            return result
        with self.connection() as conn, patch.object(chat_service, 'append_message', side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, 'message write failed'): self.create(conn)
            conn.commit()  # A caller catching the exception cannot accidentally persist half a run.
            self.assertEqual(self.counts(conn), (0, 0, 0, 0))
            self.assertEqual(conn.execute('SELECT message_count FROM chat_sessions WHERE session_id=%s',
                                         (self.session_id,)).fetchone()['message_count'], 0)
        self.submit.submit.assert_not_called()

    def test_freeze_failure_has_no_card_even_if_caller_commits(self):
        real = contexts.bind_run
        def fail(*args, **kwargs):
            real(*args, **kwargs)
            raise RuntimeError('freeze failed')
        with self.connection() as conn, patch.object(contexts, 'bind_run', side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, 'freeze failed'): self.create(conn)
            conn.commit()
            self.assertEqual(self.counts(conn), (0, 0, 0, 0))
        self.submit.submit.assert_not_called()

    def test_executor_failure_remains_visible_and_replay_does_not_submit_again(self):
        self.submit.submit.side_effect = RuntimeError('synthetic submit failure')
        with self.connection() as conn: first = self.create(conn)
        with self.connection() as conn:
            replay = self.create(conn)
            self.assertEqual(replay['run_id'], first['run_id'])
            self.assertEqual(replay['status'], 'failed')
            card = chat.project_chat_run_card(conn, self.session_id, first['run_id'],
                                               current_user=contexts.load_user(conn, self.owner))
            self.assertEqual(card['status'], 'failed')
            self.assertEqual(self.counts(conn), (1, 1, 2, 1))
        self.assertEqual(self.submit.submit.call_count, 1)

    def test_live_permission_revocation_hides_card_and_denies_replay(self):
        with self.connection() as conn: rid = self.create(conn)['run_id']
        with self.connection() as conn:
            actor = contexts.load_user(conn, self.owner)
            self.assertEqual(chat.project_chat_run_card(conn, self.session_id, rid, current_user=actor)['run_id'], rid)
            other = contexts.load_user(conn, self.other)
            with self.assertRaises(HTTPException): chat.project_chat_run_card(conn, self.session_id, rid, current_user=other)
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, self.eid))
        with self.connection() as conn:
            with self.assertRaises((HTTPException, router.SkillRunRouteError)): self.create(conn)
            cards = chat.card_lookup(conn, self.session_id, user_id=self.owner)
            card = next(iter(cards.values()))
            self.assertEqual(card['status'], 'unavailable')
            self.assertEqual(card['issues_preview'], [])
            self.assertFalse(card['can_export'])
            self.assertEqual(card['report_href'], '')

    def test_reset_delete_and_bulk_delete_block_active_then_preserve_run(self):
        with self.connection() as conn: rid = self.create(conn)['run_id']
        for action in ('reset', 'delete', 'bulk'):
            with self.subTest(action=action), self.connection() as conn:
                with self.assertRaises(HTTPException) as error:
                    if action == 'bulk': lifecycle.create_bulk_delete_request(conn, subject_user_id=self.owner,
                        department_id=None, request_id=str(uuid.uuid4()))
                    else: lifecycle.create_lifecycle_operation(conn, chat_session_id=self.session_id,
                        request_id=str(uuid.uuid4()), action=action, subject_user_id=self.owner, department_id=None)
                self.assertEqual(error.exception.status_code, 409)
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='cancelled' WHERE run_id=%s", (rid,))
            lifecycle.create_lifecycle_operation(conn, chat_session_id=self.session_id, request_id=str(uuid.uuid4()),
                action='reset', subject_user_id=self.owner, department_id=None)
        with self.connection() as conn:
            with self.assertRaises(HTTPException): self.create(conn)
            conn.execute('DELETE FROM chat_messages WHERE session_id=%s', (self.session_id,))
            self.assertEqual(self.counts(conn), (1, 1, 0, 0))

    def test_real_postgres_commit_failure_rolls_back_and_never_enqueues(self):
        import psycopg
        with self.connection() as conn:
            conn.execute("""CREATE FUNCTION fail_chat_launch_commit() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'synthetic commit failure'; END $$""")
            conn.execute("""CREATE CONSTRAINT TRIGGER fail_chat_launch_commit AFTER INSERT ON chat_skill_run_links
                DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fail_chat_launch_commit()""")
        try:
            with self.connection() as conn:
                with self.assertRaises(psycopg.errors.RaiseException): self.create(conn)
                conn.rollback()
                self.assertEqual(self.counts(conn), (0, 0, 0, 0))
            self.submit.submit.assert_not_called()
        finally:
            with self.connection() as conn:
                conn.execute('DROP TRIGGER fail_chat_launch_commit ON chat_skill_run_links')
                conn.execute('DROP FUNCTION fail_chat_launch_commit()')

    def test_lifecycle_lock_closes_concurrent_launch_window(self):
        with self.connection() as conn:
            lifecycle.create_lifecycle_operation(conn, chat_session_id=self.session_id,
                request_id=str(uuid.uuid4()), action='reset', subject_user_id=self.owner, department_id=None)
            started = threading.Event()
            def send():
                with self.connection() as other:
                    started.set()
                    try: return self.create(other)
                    except HTTPException as exc: return exc.status_code
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(send)
                self.assertTrue(started.wait(5))
                conn.commit()
                self.assertEqual(future.result(timeout=10), 409)
            self.assertEqual(self.counts(conn), (0, 0, 0, 0))
        self.submit.submit.assert_not_called()

    def test_card_endpoint_no_store_and_existing_export_recheck_live_record_acl(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1 import chat as chat_api, skill_runs
        with self.connection() as conn:
            rid = self.create(conn)['run_id']
            actor = contexts.load_user(conn, self.owner)
        app = FastAPI()
        app.include_router(chat_api.router, prefix='/api/v1')
        app.include_router(skill_runs.router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: actor
        def connect():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = connect
        url = f'/api/v1/chat/sessions/{self.session_id}/skill-runs/{rid}/card'
        with patch.object(chat_api, 'get_conn', self.connection), TestClient(app) as client:
            response = client.get(url)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers['cache-control'], 'private, no-store')
            self.assertIs(response.json()['success'], True)
            self.assertIsNone(response.json()['error'])
            self.assertEqual(response.json()['data']['schema'], 'chat_skill_run_card/v1')
            self.assertEqual(response.json()['data']['run_id'], rid)
            with self.connection() as conn:
                conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, self.eid))
            response = client.get(url)
            self.assertEqual(response.status_code, 403, response.text)
            self.assertNotIn(self.vid, response.text)
            exported = client.get(f'/api/v1/skill-runs/{rid}/result-view/export')
            self.assertEqual(exported.status_code, 403, exported.text)
            self.assertNotIn(self.vid, exported.text)

    def test_additive_ddl_is_idempotent_on_existing_chat_schema(self):
        with self.connection() as conn:
            conn.execute(db.CHAT_SKILL_RUN_LINKS_DDL)
            conn.execute(db.CHAT_SKILL_RUN_LINKS_INDEX_DDL)
            conn.execute(db.CHAT_SKILL_RUN_LINKS_DDL)
            conn.execute(db.CHAT_SKILL_RUN_LINKS_INDEX_DDL)
            constraints = conn.execute("SELECT contype FROM pg_constraint WHERE conrelid='chat_skill_run_links'::regclass").fetchall()
            self.assertEqual(sum(c['contype'] == 'f' for c in constraints), 6)


from tests.unit import test_batch_check_s3s4_pg as batch_fixture
from app.services import batch_check_service as batch, general_workflow_v2_service as v2
from app.schemas.skill_runs import BatchCheckCreateRequest


class ChatRecordBatchPG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(db, 'SCHEMA_MIGRATION_LOCK_ID', uuid.uuid4().int % (2**63)):
            batch_fixture.BatchLedgerPG.setUpClass.__func__(cls)
    tearDownClass = classmethod(batch_fixture.BatchLedgerPG.tearDownClass.__func__)
    connection = batch_fixture.BatchLedgerPG.connection
    client = batch_fixture.BatchLedgerPG.client
    upload = batch_fixture.BatchLedgerPG.upload
    encounter = batch_fixture.BatchLedgerPG.encounter
    readable = batch_fixture.BatchLedgerPG.readable
    raw = batch_fixture.BatchLedgerPG.raw

    def setUp(self):
        batch_fixture.BatchLedgerPG.setUp(self)
        self.session_id, self.request_id = str(uuid.uuid4()), str(uuid.uuid4())
        with self.connection() as conn:
            conn.execute("""INSERT INTO chat_sessions(session_id,user_id,runtime_kind,created_at,updated_at)
                VALUES(%s,%s,'pi_v1','test','test')""", (self.session_id, self.owner))
        self.stack.enter_context(patch.object(v2, 'require_workflow_v2_enabled'))
        self.stack.enter_context(patch.object(router, '_ensure_general_engine_enabled'))
        def policy(*args, **kwargs):
            version = self.wrapper if kwargs.get('explicit_version_id') == self.wrapper_id else self.version
            return dict(can_run=True, skill=self.skill, version=version)
        self.stack.enter_context(patch.object(tasks, 'resolve_runtime_policy', side_effect=policy))
        second = dict(zip(('encounter_id', 'version_id'), self.readable()))
        self.payload = BatchCheckCreateRequest(skill_id=self.sid, skill_version_id=self.svid,
            encounters=[self.raw()['record'], second], focus='固定范围', chat_origin=ChatRunOrigin(
                session_id=self.session_id, client_request_id=self.request_id, user_text='逐份处理'))

    def test_two_records_one_formal_parent_link_and_one_frozen_child_per_record(self):
        with self.connection() as conn: first = batch.create_batch(conn, self.payload, user_id=self.owner)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE parent_run_id=%s',
                (first['run_id'],)).fetchone()['n'], 0)
            from app.services import workflow_v2_iteration_store as store
            with store.executor_lock(conn, first['run_id']) as acquired:
                self.assertTrue(acquired)
                batch.prepare_submitted_batch(conn, first['run_id'])
        with self.connection() as conn:
            replay = batch.create_batch(conn, self.payload, user_id=self.owner)
            self.assertEqual(replay['run_id'], first['run_id'])
            children = conn.execute('SELECT run_id FROM general_runs WHERE parent_run_id=%s', (first['run_id'],)).fetchall()
            self.assertEqual(len(children), 2)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM workflow_v2_iteration_items WHERE parent_run_id=%s',
                                         (first['run_id'],)).fetchone()['n'], 2)
            link = conn.execute('SELECT * FROM chat_skill_run_links WHERE run_id=%s', (first['run_id'],)).fetchone()
            self.assertEqual((link['requested_skill_id'], link['requested_version_id'], link['launch_kind']),
                             (self.sid, self.svid, 'record_batch'))
            run = conn.execute('SELECT skill_version_id FROM general_runs WHERE run_id=%s', (first['run_id'],)).fetchone()
            self.assertEqual(run['skill_version_id'], self.wrapper_id)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM chat_messages WHERE session_id=%s',
                                         (self.session_id,)).fetchone()['n'], 2)
        self.assertEqual(self.submit.submit.call_count, 1)

    def test_record_batch_retains_the_pre_uuid_chat_request_hash(self):
        with self.connection() as conn:
            # The historical request did not contain the new optional field,
            # including its null default. Existing saved link hashes must match.
            legacy = self.payload.model_dump(exclude={'chat_origin', 'client_request_id'})
            expected = chat.validate_chat_origin(conn, self.payload.chat_origin,
                actor=contexts.load_user(conn, self.owner), requested_skill_id=self.sid,
                requested_version_id=self.svid, launch_kind='record_batch', business_request=legacy)
            first = batch.create_batch(conn, self.payload, user_id=self.owner)
        with self.connection() as conn:
            saved = conn.execute('SELECT request_hash FROM chat_skill_run_links WHERE run_id=%s', (first['run_id'],)).fetchone()
            self.assertEqual(saved['request_hash'], expected.request_hash)
            self.assertEqual(batch.create_batch(conn, self.payload, user_id=self.owner)['run_id'], first['run_id'])
        self.assertEqual(self.submit.submit.call_count, 1)

    def test_batch_message_failure_rolls_back_parent_children_ledger_and_card(self):
        with self.connection() as conn:
            before = conn.execute('SELECT count(*) AS n FROM general_runs WHERE user_id=%s', (self.owner,)).fetchone()['n']
            with patch.object(chat_service, 'append_message', side_effect=RuntimeError('message failure')):
                with self.assertRaises(RuntimeError): batch.create_batch(conn, self.payload, user_id=self.owner)
            conn.commit()
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE user_id=%s', (self.owner,)).fetchone()['n'], before)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM chat_skill_run_links WHERE session_id=%s', (self.session_id,)).fetchone()['n'], 0)
            self.assertEqual(conn.execute('''SELECT count(*) AS n FROM workflow_v2_iteration_items i
                JOIN general_runs r ON r.run_id=i.parent_run_id WHERE r.user_id=%s''', (self.owner,)).fetchone()['n'], 0)
        self.submit.submit.assert_not_called()


from tests.unit import test_user_table_formal_start as table_fixture
from app.services import user_table_review


class ChatTableLaunchPG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(db, 'SCHEMA_MIGRATION_LOCK_ID', uuid.uuid4().int % (2**63)):
            table_fixture.PublishedTableStartTests.setUpClass.__func__(cls)
    tearDownClass = classmethod(table_fixture.PublishedTableStartTests.tearDownClass.__func__)
    connection = table_fixture.PublishedTableStartTests.connection
    install = table_fixture.PublishedTableStartTests.install
    client = table_fixture.PublishedTableStartTests.client

    def setUp(self):
        table_fixture.PublishedTableStartTests.setUp(self)
        self.install(user_table_review.definition('核对每组'))
        self.session_id = str(uuid.uuid4())
        from app.services.table_review_entry_service import preview
        with self.connection() as conn:
            conn.execute("""INSERT INTO chat_sessions(session_id,user_id,runtime_kind,created_at,updated_at)
                VALUES(%s,%s,'pi_v1','test','test')""", (self.session_id, self.user))
            prepared = preview(conn, file_id=self.fid, mapping=self.mapping, user_id=self.user, generic=True)
        self.payload = dict(skill_id=self.sid, skill_version_id=self.vid, file_id=self.fid,
            mapping=self.mapping, material_hash=prepared['material_hash'], chat_origin=dict(session_id=self.session_id,
                client_request_id=str(uuid.uuid4()), user_text='核对表格'))

    def test_table_same_payload_frozen_hash_and_postcommit_retry_without_repreview(self):
        with patch.object(tasks._EXECUTOR, 'submit') as submit, self.client() as client:
            first = client.post('/api/v1/skill-runs/table-review/start', json=self.payload)
            self.assertEqual(first.status_code, 200, first.text)
            rid = first.json()['data']['run_id']
            with patch('app.services.table_review_entry_service.preview', side_effect=AssertionError('replay must not reprepare')):
                replay = client.post('/api/v1/skill-runs/table-review/start', json=self.payload)
            self.assertEqual(replay.status_code, 200, replay.text)
            self.assertEqual(replay.json()['data']['run_id'], rid)
            self.assertEqual(submit.call_count, 1)
        with self.connection() as conn:
            run = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (rid,)).fetchone()
            inputs = json.loads(run['inputs_json'])
            self.assertEqual(inputs['input_files'], [self.fid])
            self.assertEqual(inputs['general_input'], dict(file=self.fid, mapping=json.dumps(self.mapping, ensure_ascii=False)))
            self.assertEqual(inputs['options']['table_material_hash'], self.payload['material_hash'])
            self.assertEqual(conn.execute('SELECT launch_kind FROM chat_skill_run_links WHERE run_id=%s', (rid,)).fetchone()['launch_kind'], 'table')
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM chat_messages WHERE session_id=%s', (self.session_id,)).fetchone()['n'], 2)

    def test_table_unconfirmed_hash_never_creates_run_or_card(self):
        with patch.object(tasks._EXECUTOR, 'submit') as submit, self.client() as client:
            response = client.post('/api/v1/skill-runs/table-review/start', json={**self.payload, 'material_hash': 'changed'})
            self.assertEqual(response.status_code, 409, response.text)
            submit.assert_not_called()
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE user_id=%s', (self.user,)).fetchone()['n'], 0)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM chat_skill_run_links WHERE session_id=%s', (self.session_id,)).fetchone()['n'], 0)
