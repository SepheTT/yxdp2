"""Real *_test PG, synthetic rows only; all model calls forbidden."""
from tests.support import test_env  # noqa
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from fastapi import HTTPException
from app.schemas.auth import CurrentUser
from app.schemas.chat import SendMessageRequest
from app.services import patient_record_prerun_refresh as refresh, patient_record_snapshots as snapshots
from app.services import patient_record_run_context as contexts, patient_record_qa_store as qa
from tests.support.his_snapshot import SnapshotPGBase
from tests.unit import test_his_snapshot_reading_pg as reading
from tests.unit import test_patient_record_p2m1_pg as m1


class RefreshPG(SnapshotPGBase):
    read = reading.SnapshotReadingPGTests.read
    freeze = reading.SnapshotReadingPGTests.freeze
    confirm = reading.SnapshotReadingPGTests.confirm
    host_run = m1.PatientRecordM1PGTests.host_run

    def setUp(self):
        super().setUp()
        self.user = CurrentUser(self.owner, 'member', 'synthetic', 'synthetic', 'standard')
        self.enterContext(patch.object(refresh, 'get_conn', self.connection))
        self.enterContext(patch.object(qa, 'get_conn', self.connection))
        # QA acceptance now records the exact route target even without a paid call.
        # This connection is the private test schema, never the local platform DB.
        from app.services import llm_registry_service as registry
        with self.connection() as conn:
            conn.execute('DELETE FROM llm_task_routing')
            conn.execute('UPDATE llm_model_registry SET is_default_chat=false')
            provider = registry.create_provider(conn, provider_name='synthetic-refresh-' + self.owner,
                display_name='Synthetic', api_base='http://127.0.0.1:9/v1', api_key='synthetic-test-only')
            self.qa_model = registry.create_model(conn, provider_id=provider['provider_id'],
                model_alias='synthetic-refresh-' + self.owner, model_name='qwen3.6-35b-a3b',
                display_name='Synthetic', capabilities=['chat'], is_default_chat=True)
        self.source = self.seed()
        self.operation = self.read(self.source)
        self.version = self.freeze(self.operation)
        self.eid = self.confirm(self.version['version_id'])

    def age(self):
        timestamp = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat()
        with self.connection() as conn:
            conn.execute("UPDATE patient_record_snapshot_imports SET source_identity_json=jsonb_set(source_identity_json,'{read_completed_at}',to_jsonb(%s::text)) WHERE operation_id=%s",
                         (timestamp, self.operation['operation_id']))

    def counts(self):
        with self.connection() as conn:
            return tuple(conn.execute('SELECT (SELECT count(*) FROM encounter_versions WHERE uploaded_by=%s) AS versions,(SELECT count(*) FROM document_parse_runs WHERE created_by=%s) AS parses,(SELECT count(*) FROM patient_record_structures WHERE version_id=%s) AS directories',
                                      (self.owner, self.owner, self.version['version_id'])).fetchone().values())

    def test_ten_minutes_within_does_not_read(self):
        with patch.object(snapshots, 'read_source', side_effect=AssertionError('unexpected refresh')):
            self.assertEqual(refresh.before_launch(self.version, self.user)['status'], 'fresh')

    def test_expired_unchanged_reuses_and_second_launch_no_transcription(self):
        self.age(); counts = self.counts()
        with patch.object(snapshots, 'read_source', wraps=snapshots.read_source) as read:
            result = refresh.before_launch(self.version, self.user)
            self.assertEqual(result['status'], 'refreshed')
            self.assertEqual(result['version_id'], self.version['version_id'])
            self.assertEqual(refresh.before_launch(self.version, self.user)['status'], 'fresh')
            self.assertEqual(read.call_count, 1)
        self.assertEqual(self.counts(), counts)

    def test_changed_queues_once_no_half_finished_binding_and_old_run_frozen(self):
        run_id = self.source_only_run()
        with self.connection() as conn:
            frozen = contexts.bind_run(conn, run_id, self.eid, self.version['version_id'])
            self.assertIsNone(frozen['generation_id'])
            self.assertTrue(frozen['structure_id'])
        self.age()
        with self.connection() as conn:
            conn.execute("UPDATE mda_medcase_data SET data_content='合成更新' WHERE mcid=%s", (self.source,))
        with self.assertRaises(HTTPException) as caught:
            refresh.before_launch(self.version, self.user)
        new_id = caught.exception.detail['new_version_id']
        with self.connection() as conn:
            new = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s', (new_id,)).fetchone()
            operation = conn.execute('SELECT * FROM patient_record_snapshot_imports WHERE version_id=%s', (new_id,)).fetchone()
            self.assertEqual(operation['status'], 'queued'); self.assertIsNone(new['encounter_id'])
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM document_content_units WHERE parse_run_id=%s', (new['parse_run_id'],)).fetchone()['n'], 0)
            self.assertEqual(contexts.start_run_context(conn, run_id)[0], frozen)
            with self.assertRaises(HTTPException): contexts.authorized_version(conn, self.eid, new_id, self.user)
        with self.assertRaises(HTTPException): refresh.before_launch(self.version, self.user)
        self.assertEqual(self.counts()[0], 2)
        prepared = self.freeze(operation)
        self.assertEqual(self.confirm(new_id) is not None, True)
        self.assertEqual(refresh.before_launch(prepared, self.user)['status'], 'fresh')

    def test_unreachable_source_falls_back_and_launch_still_binds_old(self):
        self.age()
        with self.connection() as conn: conn.execute('ALTER TABLE mda_medcase_data RENAME TO source_unreachable')
        try:
            result = refresh.before_launch(self.version, self.user)
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['read_at'], self.version['source_metadata_json']['source']['source_read_completed_at'])
            run_id = self.source_only_run()
            with self.connection() as conn:
                self.assertEqual(contexts.bind_run(conn, run_id, self.eid, self.version['version_id'])['version_id'], self.version['version_id'])
        finally:
            with self.connection() as conn: conn.execute('ALTER TABLE source_unreachable RENAME TO mda_medcase_data')

    def test_http_preflight_acl_no_payload_and_private_headers(self):
        url = '/api/v1/patient-records/versions/' + self.version['version_id'] + '/prerun-refresh'
        response = self.client().post(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        self.assertEqual(response.json()['data']['status'], 'fresh')
        self.assertEqual(self.client(self.other).post(url).status_code, 404)
        self.assertEqual(self.client(profile='chat_first').post(url).status_code, 403)
        self.assertNotIn('data_content', response.text)

    def bound_session(self):
        from app.services import patient_record_chat as chat
        import uuid
        session = str(uuid.uuid4())
        self.host_run(self.owner)  # create the live actor, without executing it
        with self.connection() as conn:
            conn.execute("INSERT INTO chat_sessions(session_id,user_id,title,created_at,updated_at,session_type,runtime_kind) VALUES(%s,%s,'synthetic','fixture','fixture','patient_record','legacy')", (session,self.owner))
            from app.services.patient_record_qa_contract import BindInput
            chat.bind(conn, session, self.user, BindInput(encounter_id=self.eid, version_id=self.version['version_id'], revision=0))
        return session

    def test_qa_accept_changes_block_before_messages_and_replay_never_refreshes(self):
        session = self.bound_session()
        request = SendMessageRequest(content='合成问答', client_message_id='one', patient_record_binding_revision=1)
        first = qa.accept(session, self.user, request)
        self.age()
        with self.connection() as conn:
            conn.execute("UPDATE mda_medcase_data SET data_content='合成变化' WHERE mcid=%s", (self.source,))
        with patch.object(refresh, 'before_launch', side_effect=AssertionError('replay refresh forbidden')):
            self.assertEqual(qa.accept(session, self.user, request)[0], first[0])
        with self.assertRaises(HTTPException):
            qa.accept(session, self.user, request.model_copy(update={'client_message_id': 'two'}))
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM chat_messages WHERE session_id=%s', (session,)).fetchone()['n'], 2)

    def test_qa_read_failure_accepts_old_version_and_persists_warning(self):
        session = self.bound_session(); self.age()
        with self.connection() as conn: conn.execute('ALTER TABLE mda_medcase_data RENAME TO source_unreachable')
        try:
            run_id, created, accepted = qa.accept(session, self.user, SendMessageRequest(
                content='合成问答', client_message_id='fallback', patient_record_binding_revision=1))
            self.assertTrue(created)
            context, state, _ = accepted
            self.assertEqual(context['version_id'], self.version['version_id'])
            self.assertEqual(context['source_refresh']['status'], 'failed')
            state.update(status='insufficient', result={'status':'insufficient','gaps':[]})
            with self.connection() as conn: qa.write_terminal(conn, run_id, state)
            self.assertEqual(qa.load(session, self.user, run_id)['result']['source_refresh']['read_at'],
                             self.version['source_metadata_json']['source']['source_read_completed_at'])
        finally:
            with self.connection() as conn: conn.execute('ALTER TABLE source_unreachable RENAME TO mda_medcase_data')
