"""Hospital task contracts and automatic confirmation with synthetic PostgreSQL rows."""
from tests.support import test_env  # noqa: F401

import asyncio
import base64
import json
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException
from sqlalchemy import text

from app.api.v1 import batch_jobs, medcase_import, medcases
from app.core.config import get_settings
from app.core import database_pg as db
from app.schemas.auth import CurrentUser
from app.schemas.chat import SendMessageRequest
from app.services import agent_task_service
from app.services import medcase_auto_read_service as service, patient_record_snapshots as snapshots
from app.services import patient_record_chat as chat
from app.services import patient_record_qa_store as qa_store
from app.services import patient_record_prerun_refresh, patient_record_sourceqa_service
from app.services.medcase_categories import identity
from app.services.patient_record_qa_contract import BindInput
from app.services.patient_record_run_context import load_user
from tests.support.his_snapshot import SnapshotPGBase


class MedcaseAutoReadTest(SnapshotPGBase):
    def setUp(self):
        super().setUp()
        self.ext = 'EXT-' + uuid.uuid4().hex[:10]
        self.code = 'TEST' + uuid.uuid4().hex[:8] + '-1'
        with self.connection() as conn:
            conn.execute("""INSERT INTO users(user_id,username,password_hash,role,med_ext_id,created_at,updated_at)
                VALUES(%s,%s,'unused','member',%s,'','')""", (self.owner, self.owner, self.ext))
            self.account = identity(conn, self.owner)
        self.addCleanup(patch.stopall)
        patch.object(service, 'get_conn', self.connection).start()
        patch.object(snapshots, 'get_conn', self.connection).start()
        patch.dict(os.environ, {'MEDCASE_CATEGORY_SIGNING_KEY': 'synthetic-test-key-' * 3,
                                'MEDCASE_IMPORT_API_URL': 'http://import.test'}).start()

    def api(self, owner=None):
        client = self.client(owner)
        client.app.include_router(medcase_import.router, prefix='/api/v1')
        self.addCleanup(client.close)
        return client

    def source(self, *, empty=False, code=None):
        mcid = self.seed('合成明细', empty=empty)
        with self.connection() as conn:
            conn.execute("UPDATE mda_medcase_info SET instid='H2000',mc_code=%s,visit_number=NULL WHERE id=%s", (code or self.code, mcid))
        return mcid

    def submit(self, kind='inpatient', *, timeout=False):
        task_id, batch_id = uuid.uuid4().hex, uuid.uuid4().hex
        result = ({'batch_id': batch_id, 'items': [{'mc_code': self.code, 'task_id': task_id, 'status': 'pending'}]}
                  if kind == 'inpatient' else {'success': True, 'data': {'results': [{'mc_code': self.code, 'status': 'success'}]}})
        with patch.object(medcase_import.httpx, 'post', return_value=httpx.Response(200, json=result),
                          side_effect=httpx.ReadTimeout('synthetic timeout') if timeout else None) as post:
            response = self.api().post('/api/v1/medcase-import', json={'kind': kind, 'mc_codes': [self.code]})
            self.assertEqual(response.status_code, 502 if timeout else 200, response.text)
            payload = post.call_args.kwargs['json']
            encoded = payload['category_context'].split('.')[0]
            context = json.loads(base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)))
            self.assertEqual(post.call_count, 1)
        if timeout or 'auto_read_submission_id' in context:
            self.assertEqual(context['user_id'], self.account['owner'])
            return self.job(submission=context['auto_read_submission_id']), context
        return None, context

    def job(self, job_id=None, *, submission=None):
        with self.connection() as conn:
            if submission:
                return conn.execute('SELECT * FROM medcase_auto_read_jobs WHERE submission_id=%s', (submission,)).fetchone()
            return conn.execute('SELECT * FROM medcase_auto_read_jobs WHERE job_id=%s', (job_id,)).fetchone()

    def manual(self, mcid, owner=None):
        with self.connection() as conn:
            return service.enqueue_manual_read(conn, load_user(conn, owner or self.owner), mcid)

    def poll(self, job, handler):
        async def check():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                await service.poll_one(client, job)
        asyncio.run(check())
        return self.job(job['job_id'])

    def inpatient(self, job, state, mcid=None):
        def handler(request):
            self.assertTrue(request.url.path.endswith('/batch/' + job['batch_id']))
            self.assertEqual(request.headers['X-User-Id'], self.ext)
            return httpx.Response(200, json={'items': [{'task_id': job['remote_task_id'], 'mc_code': self.code,
                                                         'status': state, 'mcid': mcid}]})
        return self.poll(job, handler)

    def complete(self, job):
        service.run_auto_read_sync(job['job_id'])
        job = self.job(job['job_id'])
        self.assertEqual(job['status'], 'processing', job['error_code'])
        snapshots.run_snapshot_sync(job['operation_id'])
        service.processing_one(job)
        job = self.job(job['job_id'])
        self.assertEqual(job['status'], 'succeeded', job['error_code'])
        return job

    def test_inpatient_success_is_required_then_read_and_reimport_same_encounter(self):
        mcid = self.source()
        job, _ = self.submit()
        self.assertEqual(job['status'], 'waiting_remote')
        service.run_auto_read_sync(job['job_id'])
        self.assertIsNone(self.job(job['job_id'])['version_id'])
        job = self.inpatient(job, 'running', mcid)
        self.assertEqual(job['status'], 'waiting_remote')
        job = self.complete(self.inpatient(job, 'success', mcid))
        with self.connection() as conn:
            version = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s', (job['version_id'],)).fetchone()
            enc = conn.execute('SELECT * FROM encounters WHERE encounter_id=%s', (job['encounter_id'],)).fetchone()
            audit = conn.execute('SELECT * FROM encounter_identity_confirmations WHERE version_id=%s', (job['version_id'],)).fetchone()
            self.assertEqual(version['uploaded_by'], self.owner)
            self.assertEqual(enc['default_readable_version_id'], version['version_id'])
            self.assertEqual(json.loads(audit['match_result_json'])['auto_read_job_id'], job['job_id'])
            conn.execute("UPDATE mda_medcase_data SET data_content='更新的合成明细' WHERE mcid=%s", (mcid,))
        later, _ = self.submit()
        later = self.complete(self.inpatient(later, 'success', mcid))
        self.assertEqual(later['encounter_id'], job['encounter_id'])
        self.assertNotEqual(later['version_id'], job['version_id'])
        same, _ = self.submit()
        same = self.complete(self.inpatient(same, 'success', mcid))
        self.assertEqual(same['version_id'], later['version_id'])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_versions WHERE uploaded_by=%s', (self.owner,)).fetchone()['n'], 2)

    def test_discharged_discovery_pages_and_requires_submission_nonce(self):
        mcid = self.source(code='TRANSFORMED-CODE')
        job, context = self.submit('discharged', timeout=True)
        self.assertEqual(job['status'], 'submission_unknown')
        task_type = 'import_medical_record_online'
        def handler(request):
            params = request.url.params
            if request.url.path.endswith('/tasks'):
                self.assertEqual(params['scope'], 'mine')
                task_id = 'old-task' if params['page'] == '1' else 'new-task'
                return httpx.Response(200, json={'total': 101, 'tasks': [{'id': task_id, 'task_type': task_type,
                                                                          'task_entity_key': 'sdent-' + self.code}]})
            task_id = params['task_id']
            nonce = context['auto_read_submission_id'] if task_id == 'new-task' else 'older-submission'
            return httpx.Response(200, json={'id': task_id, 'task_type': task_type, 'status': 5,
                'task_data': {'mc_code': self.code, 'category_context': {**context, 'auto_read_submission_id': nonce}},
                'result': {'mcid': mcid, 'mc_code': 'TRANSFORMED-CODE'}})
        job = self.poll(job, handler)
        self.assertIsNone(job['remote_task_id'])
        self.assertEqual(job['discovery_page'], 2)
        job = self.poll(job, handler)
        self.assertEqual(job['remote_task_id'], 'new-task')
        self.assertEqual(job['source_record_id'], mcid)
        self.complete(job)

    def test_disable_skips_registration_and_pauses_existing_work(self):
        mcid = self.source()
        job, _ = self.submit()
        job = self.inpatient(job, 'success', mcid)
        with patch.object(service, 'enabled', return_value=False):
            config = self.api().get('/api/v1/medcase-import/config').json()['data']
            self.assertFalse(config['auto_read_enabled'])
            self.assertIsNone(self.submit()[0])
            service.run_auto_read_sync(job['job_id'])
            self.assertEqual(self.job(job['job_id'])['status'], 'queued')
            asyncio.run(service.dispatch_auto_reads({'redis': AsyncMock()}))
        self.complete(job)

    def test_manual_reads_run_with_automatic_disabled_and_reread_latest_source(self):
        mcid = self.source()
        with self.connection() as conn:
            conn.execute('UPDATE users SET med_ext_id=NULL WHERE user_id=%s', (self.owner,))
        with patch.object(service, 'enabled', return_value=False):
            first = self.manual(mcid)
            self.assertEqual((first['kind'], first['status']), ('manual', 'queued'))
            self.assertEqual(self.manual(mcid)['job_id'], first['job_id'])
            redis = AsyncMock()
            asyncio.run(service.dispatch_auto_reads({'redis': redis}))
            self.assertEqual(redis.enqueue_job.call_args.args, ('run_auto_read', first['job_id']))
            first = self.complete(self.job(first['job_id']))
            with self.connection() as conn:
                conn.execute("UPDATE mda_medcase_data SET data_content='主动重读的新内容' WHERE mcid=%s", (mcid,))
            second = self.complete(self.job(self.manual(mcid)['job_id']))
            self.assertEqual(second['encounter_id'], first['encounter_id'])
            self.assertNotEqual(second['version_id'], first['version_id'])
            same = self.complete(self.job(self.manual(mcid)['job_id']))
            self.assertEqual(same['version_id'], second['version_id'])

    def test_manual_read_enqueue_is_synchronously_deduplicated(self):
        mcid, barrier = self.source(), Barrier(2)
        def enqueue():
            with self.connection() as conn:
                user = load_user(conn, self.owner)
                barrier.wait(timeout=5)
                return service.enqueue_manual_read(conn, user, mcid)['job_id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = list(pool.map(lambda _: enqueue(), range(2)))
        self.assertEqual(jobs[0], jobs[1])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM medcase_auto_read_jobs WHERE actor_id=%s', (self.owner,)).fetchone()['n'], 1)

    def test_manual_reads_are_actor_scoped_and_require_source_details(self):
        mcid = self.source()
        with self.connection() as conn:
            conn.execute("""INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                VALUES(%s,%s,'unused','member','','')""", (self.other, self.other))
        first, other = self.manual(mcid), self.manual(mcid, self.other)
        self.assertNotEqual(first['job_id'], other['job_id'])
        with self.connection() as conn:
            with self.assertRaises(HTTPException) as caught:
                service.retry_read(conn, first['job_id'], self.other)
            self.assertEqual(caught.exception.status_code, 404)
        for source_id, code in ((uuid.uuid4().hex, 'HIS_SOURCE_NOT_FOUND'),
                                (self.source(empty=True), 'AUTO_READ_SOURCE_EMPTY')):
            with self.assertRaises(HTTPException) as caught:
                self.manual(source_id)
            self.assertEqual(caught.exception.detail, code)
        with self.connection() as conn:
            conn.execute('UPDATE mda_medcase_info SET instid=NULL WHERE id=%s', (mcid,))
        with self.assertRaises(HTTPException) as caught:
            self.manual(mcid)
        self.assertEqual(caught.exception.detail, 'AUTO_READ_SOURCE_IDENTITY_MISSING')

    def test_manual_read_reuses_active_import_only_when_it_can_advance(self):
        mcid = self.source()
        imported, _ = self.submit()
        self.assertEqual(self.manual(mcid)['job_id'], imported['job_id'])
        with patch.object(service, 'enabled', return_value=False):
            with self.assertRaises(HTTPException) as caught:
                self.manual(mcid)
            self.assertEqual(caught.exception.detail, 'AUTO_READ_SOURCE_IMPORT_PENDING')
            redis = AsyncMock()
            asyncio.run(service.dispatch_auto_reads({'redis': redis}))
            dispatched = [call.args[1] for call in redis.enqueue_job.call_args_list]
            self.assertNotIn(imported['job_id'], dispatched)
            self.assertTrue(all(self.job(job_id)['kind'] == 'manual' for job_id in dispatched))
        self.assertEqual(self.job(imported['job_id'])['status'], 'waiting_remote')
        resolved = self.inpatient(imported, 'success', mcid)
        other_case = self.source()
        other_read = self.manual(other_case)
        self.assertEqual(resolved['source_record_id'], mcid)
        self.assertNotEqual(other_read['job_id'], resolved['job_id'])
        self.assertEqual(self.job(other_read['job_id'])['source_record_id'], other_case)

    def test_manual_read_rejects_known_failed_import_mirror_until_new_success(self):
        mcid = self.source()
        failed, _ = self.submit()
        self.inpatient(failed, 'failed', mcid)
        with self.assertRaises(HTTPException) as caught:
            self.manual(mcid)
        self.assertEqual(caught.exception.detail, 'AUTO_READ_SOURCE_UNCERTAIN')
        success, _ = self.submit()
        self.complete(self.inpatient(success, 'success', mcid))
        self.assertEqual(self.manual(mcid)['kind'], 'manual')

    def test_manual_read_waits_for_import_that_started_after_enqueue(self):
        mcid = self.source()
        manual = self.manual(mcid)
        incoming, _ = self.submit()
        service.run_auto_read_sync(manual['job_id'])
        self.assertEqual(self.job(manual['job_id'])['status'], 'waiting_source')
        self.inpatient(incoming, 'failed', mcid)
        with self.connection() as conn:
            conn.execute('UPDATE medcase_auto_read_jobs SET next_attempt_at=0 WHERE job_id=%s', (manual['job_id'],))
            service.prepare_dispatch(conn)
        service.run_auto_read_sync(manual['job_id'])
        job = self.job(manual['job_id'])
        self.assertEqual(job['error_code'], 'AUTO_READ_SOURCE_UNCERTAIN')
        self.assertFalse(service.job_view(job)['can_retry'])
        self.assertIsNone(job['version_id'])

    def test_manual_read_reuses_and_resumes_failed_same_content_version(self):
        mcid = self.source()
        first = self.manual(mcid)
        service.run_auto_read_sync(first['job_id'])
        first = self.job(first['job_id'])
        with self.connection() as conn:
            conn.execute("UPDATE patient_record_snapshot_imports SET status='failed',attempts=3 WHERE operation_id=%s", (first['operation_id'],))
            conn.execute("UPDATE document_parse_runs SET parse_status='failed' WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)", (first['version_id'],))
            conn.execute("UPDATE medcase_auto_read_jobs SET status='failed',error_code='AUTO_READ_PROCESSING_FAILED' WHERE job_id=%s", (first['job_id'],))
        second = self.manual(mcid)
        service.run_auto_read_sync(second['job_id'])
        second = self.job(second['job_id'])
        self.assertEqual(second['version_id'], first['version_id'])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT status FROM patient_record_snapshot_imports WHERE operation_id=%s', (first['operation_id'],)).fetchone()['status'], 'queued')
        snapshots.run_snapshot_sync(first['operation_id'])
        service.processing_one(second)
        self.assertEqual(self.job(second['job_id'])['status'], 'succeeded')

    def test_manual_retry_and_snapshot_crash_recovery_with_automatic_disabled(self):
        mcid = self.source()
        manual = self.manual(mcid)
        with self.connection() as conn:
            operation = snapshots.import_snapshot(conn, self.owner, mcid, 'auto-read:' + manual['job_id'])
            conn.execute("UPDATE medcase_auto_read_jobs SET status='running',lease_until=0 WHERE job_id=%s", (manual['job_id'],))
        with patch.object(service, 'enabled', return_value=False):
            with self.connection() as conn:
                service.prepare_dispatch(conn)
            recovered = self.complete(self.job(manual['job_id']))
            self.assertEqual(recovered['version_id'], operation['version_id'])
            with self.connection() as conn:
                conn.execute("UPDATE medcase_auto_read_jobs SET status='failed' WHERE job_id=%s", (manual['job_id'],))
                retried = service.retry_read(conn, manual['job_id'], self.owner)
            self.assertEqual(retried['status'], 'queued')
            self.complete(self.job(manual['job_id']))

    def test_manual_identity_conflict_retains_version_for_confirmation(self):
        mcid = self.source()
        self.complete(self.job(self.manual(mcid)['job_id']))
        with self.connection() as conn:
            conn.execute("UPDATE mda_medcase_info SET patient_name='合成身份变化' WHERE id=%s", (mcid,))
        job = self.manual(mcid)
        service.run_auto_read_sync(job['job_id'])
        view = service.job_view(self.job(job['job_id']))
        self.assertEqual((view['kind'], view['status'], view['error_code']),
                         ('manual', 'needs_manual', 'AUTO_READ_IDENTITY_CONFLICT'))
        self.assertTrue(view['version_id'])
        self.assertIsNone(view['encounter_id'])

    def test_manual_read_legacy_source_without_import_account_or_case_code(self):
        mcid = self.source()
        with self.connection() as conn:
            conn.execute('UPDATE users SET med_ext_id=NULL WHERE user_id=%s', (self.owner,))
            conn.execute("UPDATE mda_medcase_info SET mc_code=NULL,visit_number='LEGACY-42' WHERE id=%s", (mcid,))
        self.complete(self.job(self.manual(mcid)['job_id']))

    def test_existing_schema_upgrades_manual_kind_and_optional_chat_source(self):
        with self.engine.begin() as conn:
            conn.execute(text('ALTER TABLE medcase_auto_read_jobs DROP CONSTRAINT ck_medcase_auto_read_kind'))
            conn.execute(text("""ALTER TABLE medcase_auto_read_jobs ADD CONSTRAINT ck_medcase_auto_read_kind
                CHECK (kind IN ('inpatient','discharged')) NOT VALID"""))
            conn.execute(text('ALTER TABLE chat_patient_record_bindings DROP COLUMN medcase_id'))
        with patch.object(db, 'get_engine', return_value=self.engine), patch.object(
                db, 'get_settings', return_value=replace(get_settings(), pg_schema=self.schema)):
            db.init_pg_tables()
            with self.connection() as conn:
                before = conn.execute("""SELECT oid FROM pg_constraint WHERE conrelid='medcase_auto_read_jobs'::regclass
                    AND conname='ck_medcase_auto_read_kind'""").fetchone()['oid']
            db.init_pg_tables()
        with self.connection() as conn:
            current = conn.execute("""SELECT oid,convalidated,pg_get_constraintdef(oid) AS definition FROM pg_constraint
                WHERE conrelid='medcase_auto_read_jobs'::regclass AND conname='ck_medcase_auto_read_kind'""").fetchone()
            self.assertEqual(current['oid'], before)
            self.assertTrue(current['convalidated'])
            self.assertIn("'manual'", current['definition'])
            column = conn.execute("""SELECT is_nullable,character_maximum_length FROM information_schema.columns
                WHERE table_schema=%s AND table_name='chat_patient_record_bindings' AND column_name='medcase_id'""", (self.schema,)).fetchone()
            self.assertEqual((column['is_nullable'], column['character_maximum_length']), ('YES', 40))
        self.assertEqual(self.manual(self.source())['kind'], 'manual')

    def test_empty_source_retries_and_crash_after_snapshot_recovers(self):
        mcid = self.source(empty=True)
        job, _ = self.submit()
        job = self.inpatient(job, 'success', mcid)
        service.run_auto_read_sync(job['job_id'])
        self.assertEqual(self.job(job['job_id'])['error_code'], 'AUTO_READ_SOURCE_EMPTY')
        with self.connection() as conn:
            conn.execute("INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content) VALUES(%s,%s,'SUMMARY','CASE_INFO','合成摘要')", (uuid.uuid4().hex, mcid))
            op = snapshots.import_snapshot(conn, self.owner, mcid, 'auto-read:' + job['job_id'])
            conn.execute("UPDATE medcase_auto_read_jobs SET status='running',lease_until=0,next_attempt_at=0 WHERE job_id=%s", (job['job_id'],))
            service.prepare_dispatch(conn)
        recovered = self.complete(self.job(job['job_id']))
        self.assertEqual(recovered['version_id'], op['version_id'])
        self.assertEqual(recovered['operation_id'], op['operation_id'])

    def test_identity_conflict_is_manual_and_task_status_private(self):
        mcid = self.source()
        first, _ = self.submit()
        self.complete(self.inpatient(first, 'success', mcid))
        with self.connection() as conn:
            conn.execute("UPDATE mda_medcase_info SET patient_name='合成不同姓名' WHERE id=%s", (mcid,))
        later, _ = self.submit()
        service.run_auto_read_sync(self.inpatient(later, 'success', mcid)['job_id'])
        later = self.job(later['job_id'])
        self.assertEqual(later['status'], 'needs_manual')
        self.assertEqual(later['error_code'], 'AUTO_READ_IDENTITY_CONFLICT')
        self.assertIsNone(later['encounter_id'])
        query = '/api/v1/medcase-import/auto-reads/query'
        body = {'kind': 'inpatient', 'task_ids': [later['remote_task_id']]}
        self.assertEqual(self.api().post(query, json=body).json()['data']['items'][0]['version_id'], later['version_id'])
        self.assertEqual(self.api(self.other).post(query, json=body).json()['data']['items'], [])
        self.assertEqual(self.api(self.other).post(f"/api/v1/medcase-import/auto-reads/{later['job_id']}/retry").status_code, 404)

    def test_remote_failure_and_retry_do_not_start_read_until_success(self):
        mcid = self.source()
        job, _ = self.submit()
        job = self.inpatient(job, 'failed', mcid)
        self.assertEqual(job['status'], 'import_failed')
        self.assertIsNone(job['version_id'])
        reply = httpx.Response(200, json={'success': True, 'message': 'queued'}, request=httpx.Request('PUT', 'http://import.test'))
        with patch.object(medcase_import.httpx, 'put', return_value=reply):
            response = self.api().post('/api/v1/medcase-import/retry', json={'kind': 'inpatient', 'task_id': job['remote_task_id']})
            self.assertEqual(response.status_code, 200, response.text)
        job = self.job(job['job_id'])
        self.assertEqual(job['status'], 'waiting_remote')
        self.complete(self.inpatient(job, 'success', mcid))

    def test_setting_defaults_true_and_rejects_invalid_values(self):
        try:
            with patch.dict(os.environ):
                os.environ.pop('MEDCASE_AUTO_READ_ENABLED', None)
                get_settings.cache_clear()
                self.assertTrue(service.enabled())
                os.environ['MEDCASE_AUTO_READ_ENABLED'] = 'false'
                get_settings.cache_clear()
                self.assertFalse(service.enabled())
                os.environ['MEDCASE_AUTO_READ_ENABLED'] = 'unexpected'
                get_settings.cache_clear()
                with self.assertRaisesRegex(ValueError, 'MEDCASE_AUTO_READ_ENABLED'):
                    service.enabled()
        finally:
            get_settings.cache_clear()

    def test_reimport_preserves_prior_manual_number_and_respects_void(self):
        mcid = self.source()
        client = self.api()
        read = client.post('/api/v1/patient-records/his-records/read', json={'source_record_id': mcid},
                           headers={'Idempotency-Key': uuid.uuid4().hex}).json()['data']
        base = '/api/v1/patient-records/versions/' + read['version_id']
        candidates = client.get(base + '/identity-candidates').json()['data']
        candidate = next(c for c in candidates['candidates'] if c['field'] == 'medical_record_no')
        manual = client.post(base + '/identity-confirmation', json={'revision': candidates['revision'], 'action': 'new',
            'values': [{'field': 'medical_record_no', 'value': 'CORRECTED-1', 'candidate_id': candidate['candidate_id']}],
            'modification_basis': '合成测试：原件核对'}).json()['data']
        with self.connection() as conn:
            conn.execute("UPDATE mda_medcase_data SET data_content='重导合成明细' WHERE mcid=%s", (mcid,))
        job, _ = self.submit()
        job = self.complete(self.inpatient(job, 'success', mcid))
        self.assertEqual(job['encounter_id'], manual['encounter_id'])
        with self.connection() as conn:
            confirmation = conn.execute('SELECT confirmed_values_json FROM encounter_identity_confirmations WHERE version_id=%s',
                                        (job['version_id'],)).fetchone()
            number = next(v for v in json.loads(confirmation['confirmed_values_json']) if v['field'] == 'medical_record_no')
            self.assertEqual(number['value'], 'CORRECTED-1')
            self.assertTrue(number['manual'])
            self.assertTrue(number['inherited_from_confirmation_id'])
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE encounter_id=%s", (job['encounter_id'],))
        again, _ = self.submit()
        service.run_auto_read_sync(self.inpatient(again, 'success', mcid)['job_id'])
        self.assertEqual(self.job(again['job_id'])['error_code'], 'AUTO_READ_VERSION_VOIDED')

    def test_reimport_waits_for_newer_import_and_follows_merged_encounter(self):
        mcid = self.source()
        first, _ = self.submit()
        first = self.complete(self.inpatient(first, 'success', mcid))
        root = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("INSERT INTO encounters(encounter_id,uploaded_by,created_at) VALUES(%s,%s,'')", (root, self.owner))
            conn.execute("""INSERT INTO encounter_merges(merge_id,source_encounter_id,target_encounter_id,confirmed_by,
                reason,source_revision,target_revision,confirmation_basis_json,created_at)
                VALUES(%s,%s,%s,%s,'合成合并记录',1,1,'{}','')""", (uuid.uuid4().hex, first['encounter_id'], root, self.owner))
            conn.execute("UPDATE mda_medcase_data SET data_content='合并后更新' WHERE mcid=%s", (mcid,))
        update, _ = self.submit()
        update = self.inpatient(update, 'success', mcid)
        newer, _ = self.submit()
        service.run_auto_read_sync(update['job_id'])
        self.assertEqual(self.job(update['job_id'])['status'], 'waiting_source')
        self.assertIsNone(self.job(update['job_id'])['version_id'])
        self.inpatient(newer, 'success', mcid)
        with self.connection() as conn:
            conn.execute('UPDATE medcase_auto_read_jobs SET next_attempt_at=0 WHERE job_id=%s', (update['job_id'],))
            service.prepare_dispatch(conn)
        update = self.complete(self.job(update['job_id']))
        self.assertEqual(update['encounter_id'], root)
        self.assertNotEqual(update['version_id'], first['version_id'])
        service.run_auto_read_sync(update['job_id'])
        self.assertEqual(self.job(update['job_id'])['status'], 'succeeded')

    def test_wrong_source_identifier_cannot_freeze_another_case(self):
        mcid = self.source(code='OTHER-CASE')
        job, _ = self.submit()
        service.run_auto_read_sync(self.inpatient(job, 'success', mcid)['job_id'])
        job = self.job(job['job_id'])
        self.assertEqual(job['error_code'], 'AUTO_READ_SOURCE_CONFLICT')
        self.assertIsNone(job['version_id'])

    def test_older_success_cannot_freeze_rows_after_newer_failed_import(self):
        mcid = self.source()
        earlier, _ = self.submit()
        earlier = self.inpatient(earlier, 'success', mcid)
        newer, _ = self.submit()
        self.inpatient(newer, 'failed')
        service.run_auto_read_sync(earlier['job_id'])
        earlier = self.job(earlier['job_id'])
        self.assertEqual(earlier['error_code'], 'AUTO_READ_SOURCE_UNCERTAIN')
        self.assertIsNone(earlier['version_id'])

    def test_discharged_cancel_before_discovery_checks_owner_and_stops_tracking(self):
        job, context = self.submit('discharged')
        task_id = 'synthetic-cancel'
        detail = {'id': task_id, 'task_type': 'import_medical_record_online', 'task_data': {
            'userid': 'another-external-user', 'instid': 'H2000', 'mc_code': self.code, 'category_context': context}}
        def response(method, payload):
            return httpx.Response(200, json=payload, request=httpx.Request(method, 'http://import.test'))
        body = {'kind': 'discharged', 'task_id': task_id}
        route = '/api/v1/medcase-import/cancel'
        with patch.object(medcase_import.httpx, 'get', return_value=response('GET', detail)), patch.object(medcase_import.httpx, 'put') as put:
            self.assertEqual(self.api().post(route, json=body).status_code, 404)
            put.assert_not_called()
        detail['task_data']['userid'] = self.ext
        with patch.object(medcase_import.httpx, 'get', return_value=response('GET', detail)), patch.object(medcase_import.httpx, 'put', return_value=response('PUT', {'success': True})):
            self.assertEqual(self.api().post(route, json=body).status_code, 200)
        job = self.job(job['job_id'])
        self.assertEqual((job['status'], job['remote_task_id']), ('cancelled', task_id))
        self.assertIsNone(job['version_id'])


class MedcaseReadStateTests(SnapshotPGBase):
    def setUp(self):
        super().setUp()
        self.actor = CurrentUser(self.owner, "member", "test", "test", "standard")
        for dependency in (
            patch.dict(os.environ, {"PATIENT_RECORD_FACTS_ENABLED": "false"}),
            patch.object(service, "get_conn", self.connection),
            patch.object(snapshots, "get_conn", self.connection),
        ):
            dependency.start()
            self.addCleanup(dependency.stop)
        with self.connection() as conn:
            conn.execute("""INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                VALUES(%s,%s,'unused','member','','')""", (self.owner, self.owner))
        self.api = self.client()
        self.addCleanup(self.api.close)
        self.api.app.include_router(medcases.router, prefix="/api/v1")
        self.api.app.include_router(batch_jobs.router, prefix="/api/v1")

    def enqueue(self, case_id):
        result = self.api.post(f"/api/v1/medcases/{case_id}/read")
        self.assertEqual(result.status_code, 202, result.text)
        return result.json()["data"]["job_id"]

    def job(self, job_id):
        with self.connection() as conn:
            return service.owned_job(conn, job_id, self.owner)

    def state(self, case_id, api=None):
        result = (api or self.api).get(f"/api/v1/medcases/{case_id}/workspace")
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["data"]["medcase"]["read_state"]

    def finish(self, job_id):
        job = self.job(job_id)
        snapshots.run_snapshot_sync(job["operation_id"])
        service.processing_one(job)
        self.assertEqual(self.job(job_id)["status"], "succeeded")

    def test_old_schema_without_source_code_recovers_the_single_read_endpoint(self):
        case_id = self.seed()
        old_case = self.seed()
        original_job = self.enqueue(old_case)
        with self.connection() as conn:
            conn.execute("ALTER TABLE medcase_auto_read_jobs DROP COLUMN source_mc_code")
        before = self.api.post(f"/api/v1/medcases/{case_id}/read")
        self.assertEqual(before.status_code, 500)
        with patch.object(db, "get_engine", return_value=self.engine), patch.object(
            db, "get_settings", return_value=replace(get_settings(), pg_schema=self.schema),
        ):
            db.init_pg_tables()
            db.init_pg_tables()
        self.assertEqual(self.job(original_job)["source_record_id"], old_case)
        self.assertEqual(self.job(self.enqueue(case_id))["source_record_id"], case_id)

    def test_legacy_source_and_snapshot_without_read_receipts(self):
        case_id = self.seed()
        self.assertEqual(self.state(case_id)["status"], "unread")
        job_id = self.enqueue(case_id)
        service.run_auto_read_sync(job_id)
        self.finish(job_id)
        version_id = self.job(job_id)["version_id"]
        with self.connection() as conn:
            conn.execute("DELETE FROM medcase_auto_read_jobs WHERE job_id=%s", (job_id,))
            conn.execute("DELETE FROM patient_record_snapshot_imports WHERE version_id=%s", (version_id,))
        legacy = self.state(case_id)
        self.assertEqual((legacy["status"], legacy["version_id"], legacy["job"]),
                         ("succeeded", version_id, None))
        self.assertTrue(legacy["last_read_at"])
        with self.connection() as conn:
            conn.execute("""UPDATE document_parse_runs SET parse_status='queued'
                WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)""",
                (version_id,))
        self.assertEqual(self.state(case_id)["status"], "not_ready")
        self.assertIsNone(self.state(case_id)["version_id"])
        recovered = self.enqueue(case_id)
        service.run_auto_read_sync(recovered)
        self.finish(recovered)
        self.assertNotEqual(self.state(case_id)["version_id"], version_id)

    def test_read_filter_counts_before_pagination_and_matches_usable_fallback(self):
        first, second, unread = [self.seed() for _ in range(3)]
        code = uuid.uuid4().hex[:12]
        with self.connection() as conn:
            for suffix, case_id in enumerate((first, second, unread)):
                number = f"{code}-{suffix}"
                conn.execute("UPDATE mda_medcase_info SET mc_code=%s,visit_number=%s WHERE id=%s",
                             (number, number, case_id))
        for case_id in (first, second):
            job_id = self.enqueue(case_id)
            service.run_auto_read_sync(job_id)
            self.finish(job_id)
        with self.connection() as conn:
            conn.execute("UPDATE mda_medcase_data SET data_content='合成更新' WHERE mcid=%s", (first,))
        update = self.enqueue(first)
        service.run_auto_read_sync(update)
        self.assertEqual(self.state(first)["status"], "waiting_processing")
        with self.connection() as conn:
            conn.execute("UPDATE medcase_auto_read_jobs SET status='failed' WHERE job_id=%s", (update,))
        def listed(api, status, page=1):
            response = api.get("/api/v1/medcases", params={
                "mc_code": code, "visit_type": 2, "order_by": "mc_code", "order_dir": "asc",
                "page": page, "page_size": 1, "read_status": status,
            })
            self.assertEqual(response.status_code, 200, response.text)
            data = response.json()["data"]
            return [item["id"] for item in data["items"]], data["total"]
        self.assertEqual(listed(self.api, "read"), ([first], 2))
        self.assertEqual(listed(self.api, "read", 2), ([second], 2))
        self.assertEqual(listed(self.api, "unread"), ([unread], 1))
        self.assertEqual(listed(self.api, "failed"), ([first], 1))
        with self.client(self.other) as other:
            other.app.include_router(medcases.router, prefix="/api/v1")
            self.assertEqual(listed(other, "read"), ([], 0))

    def test_batch_reports_duplicate_and_partial_failures(self):
        fresh, reused, empty = self.seed(), self.seed(), self.seed(empty=True)
        missing = uuid.uuid4().hex
        current_job = self.enqueue(reused)
        response = self.api.post("/api/v1/medcases/read-batch", json={
            "medcase_ids": [fresh, reused, empty, missing, fresh],
        })
        self.assertEqual(response.status_code, 202, response.text)
        items = response.json()["data"]["items"]
        self.assertEqual([item["medcase_id"] for item in items], [fresh, reused, empty, missing])
        self.assertEqual([item["status"] for item in items], ["accepted", "reused", "failed", "failed"])
        self.assertEqual(items[1]["job"]["job_id"], current_job)
        self.assertEqual([item["error_code"] for item in items[2:]],
                         ["AUTO_READ_SOURCE_EMPTY", "HIS_SOURCE_NOT_FOUND"])
        self.assertTrue(self.job(items[0]["job"]["job_id"])["is_batch"])
        self.assertFalse(self.job(current_job)["is_batch"])

    def test_batch_concurrency_caps_five_jobs_at_two_and_recovers_interruption(self):
        case_ids = [self.seed() for _ in range(5)]
        with self.connection() as conn:
            for case_id in case_ids:
                conn.execute("UPDATE mda_medcase_info SET mc_code=%s,visit_number=%s WHERE id=%s",
                             (case_id, case_id, case_id))
        response = self.api.post("/api/v1/medcases/read-batch", json={"medcase_ids": case_ids})
        self.assertEqual(response.status_code, 202, response.text)
        job_ids = {item["job"]["job_id"] for item in response.json()["data"]["items"]}
        active = set()
        attempted = []
        peak = 0

        async def child(ctx, job_id):
            nonlocal peak
            self.assertIn(job_id, job_ids)
            active.add(job_id)
            peak = max(peak, len(active))
            attempted.append(job_id)
            try:
                await asyncio.sleep(0)
                if len(attempted) == 2 and job_id == attempted[0]:
                    with self.connection() as conn:
                        conn.execute("""UPDATE medcase_auto_read_jobs SET status='running',lease_token='lost',
                            lease_until=0 WHERE job_id=%s""", (job_id,))
                    raise TimeoutError("synthetic child exit")
                service.run_auto_read_sync(job_id)
            finally:
                active.remove(job_id)

        with patch.object(service, "run_auto_read", side_effect=child):
            redis = AsyncMock()
            asyncio.run(service.dispatch_auto_reads({"redis": redis}))
            self.assertEqual(sum(call.args[0] == "run_auto_read_batch" and
                                 call.kwargs["_job_id"] == service.BATCH_DISPATCH_ID
                                 for call in redis.enqueue_job.call_args_list), 1)
            asyncio.run(service.run_auto_read_batch({}))
            interrupted = attempted[0]
            self.assertEqual(self.job(interrupted)["status"], "running")
            self.assertEqual(self.job(attempted[1])["status"], "processing")
            for _ in range(2):
                asyncio.run(service.run_auto_read_batch({}))
            self.assertEqual(set(attempted), job_ids)
            with self.connection() as conn:
                service.prepare_dispatch(conn)
            asyncio.run(service.run_auto_read_batch({}))
        self.assertEqual(peak, 2)
        self.assertEqual(self.job(interrupted)["interruption_count"], 1)
        self.assertEqual(self.job(interrupted)["status"], "processing")
        for job_id in job_ids:
            self.finish(job_id)

    def test_three_lost_execution_leases_allow_a_new_manual_read(self):
        case_id = self.seed()
        job_id = self.enqueue(case_id)
        for attempt in range(3):
            with self.connection() as conn:
                conn.execute("""UPDATE medcase_auto_read_jobs SET status='running',lease_token='lost',
                    lease_until=0 WHERE job_id=%s""", (job_id,))
                service.prepare_dispatch(conn)
            row = self.job(job_id)
            self.assertEqual(row["interruption_count"], attempt + 1)
            self.assertEqual(row["status"], "failed" if attempt == 2 else "queued")
        self.assertEqual(row["error_code"], "AUTO_READ_INTERRUPTED_EXHAUSTED")
        self.assertNotEqual(self.enqueue(case_id), job_id)

    def test_stalled_organization_is_retryable_without_expiring_normal_queue(self):
        case_id = self.seed()
        job_id = self.enqueue(case_id)
        service.run_auto_read_sync(job_id)
        job = self.job(job_id)

        def expire_progress():
            with self.connection() as conn:
                conn.execute("UPDATE medcase_auto_read_jobs SET progress_at=%s WHERE job_id=%s",
                             (time.time() - service.PROCESSING_STALL_SECONDS - 60, job_id))
        service.processing_one(job)
        expire_progress()
        service.processing_one(job)
        self.assertEqual(self.job(job_id)["status"], "processing")
        with self.connection() as conn:
            conn.execute("UPDATE patient_record_snapshot_imports SET status='succeeded' WHERE operation_id=%s",
                         (job["operation_id"],))
        service.processing_one(job)
        expire_progress()
        service.processing_one(job)
        stalled = self.job(job_id)
        self.assertEqual((stalled["status"], stalled["error_code"]),
                         ("failed", "AUTO_READ_PROCESSING_STALLED"))
        fresh = self.enqueue(case_id)
        service.run_auto_read_sync(fresh)
        self.finish(fresh)

    def test_read_status_requires_valid_execution_lease(self):
        case_id = self.seed()
        job_id = self.enqueue(case_id)
        with self.connection() as conn:
            conn.execute("UPDATE medcase_auto_read_jobs SET status='running',lease_token='active',lease_until=%s WHERE job_id=%s",
                         (time.time() + 60, job_id))
        self.assertEqual(self.state(case_id)["status"], "running")
        with self.connection() as conn:
            conn.execute("UPDATE medcase_auto_read_jobs SET lease_until=0 WHERE job_id=%s", (job_id,))
        self.assertEqual(self.state(case_id)["status"], "queued")

    def test_reread_fallback_and_mixed_batch_rejection(self):
        exact, same_chart_number = self.seed(), self.seed()
        job_id = self.enqueue(exact)
        self.assertEqual(self.enqueue(exact), job_id)
        self.assertIsNone(self.state(exact)["version_id"])
        service.run_auto_read_sync(job_id)
        self.assertIsNone(self.state(exact)["version_id"])
        self.finish(job_id)
        first = self.state(exact)
        self.assertIsNotNone(first["version_id"])
        self.assertIsNone(self.state(same_chart_number)["version_id"])

        with self.client(self.other, role="admin") as other:
            other.app.include_router(medcases.router, prefix="/api/v1")
            self.assertIsNone(self.state(exact, api=other)["version_id"])
        rejected = self.api.post("/api/v1/batch-jobs", json={
            "job_name": "合成批次", "medcase_ids": [exact, same_chart_number],
            "agent_id": "test-agent", "request_id": uuid.uuid4().hex,
        })
        self.assertEqual(rejected.status_code, 409, rejected.text)

        with self.connection() as conn:
            conn.execute("UPDATE mda_medcase_data SET data_content='合成更新' WHERE mcid=%s", (exact,))
        update = self.enqueue(exact)
        service.run_auto_read_sync(update)
        while_processing = self.state(exact)
        self.assertEqual(while_processing["version_id"], first["version_id"])
        self.assertTrue(while_processing["using_previous"])
        with self.connection() as conn:
            conn.execute("UPDATE medcase_auto_read_jobs SET status='failed' WHERE job_id=%s", (update,))
        fallback = self.state(exact)
        self.assertEqual(fallback["status"], "failed")
        self.assertTrue(fallback["using_previous"])
        self.assertEqual(fallback["version_id"], first["version_id"])
        with (
            patch.object(agent_task_service, "get_conn", self.connection),
            patch.object(agent_task_service, "_load_runnable_version", return_value={"skill_version_id": "v"}),
            patch.object(agent_task_service, "_encounter_field_key", return_value="record"),
            patch.object(agent_task_service, "create_general_task", return_value={"run_id": "run"}) as launch,
        ):
            with self.assertRaisesRegex(ValueError, "agent_task_medcase_not_ready"):
                agent_task_service.submit_agent_task(user_id=self.owner, skill_id="synthetic",
                    hospital_case_id="00012345", medcase_id=same_chart_number)
            launch.assert_not_called()
            agent_task_service.submit_agent_task(user_id=self.owner, skill_id="synthetic",
                hospital_case_id="00012345", medcase_id=exact)
            self.assertEqual(launch.call_args.args[1]["general_input"]["record"]["version_id"],
                             first["version_id"])
            self.assertFalse(launch.call_args.kwargs["refresh_patient_record_source"])
        with self.connection() as conn:
            conn.execute("UPDATE medcase_auto_read_jobs SET status='processing' WHERE job_id=%s", (update,))
        self.finish(update)
        latest = self.state(exact)
        self.assertNotEqual(latest["version_id"], first["version_id"])
        self.assertFalse(latest["using_previous"])

    def test_chat_binding_checks_exact_case_and_blocks_unread_version(self):
        exact, unrelated = self.seed(), self.seed()
        job_id = self.enqueue(exact)
        service.run_auto_read_sync(job_id)
        pending = self.job(job_id)
        request = BindInput(encounter_id=pending["encounter_id"], version_id=pending["version_id"],
                            medcase_id=exact)
        from app.services.chat_service import create_session
        with self.connection() as conn:
            session_id = create_session(conn, user_id=self.owner)["session_id"]
        with self.assertRaises(HTTPException) as unready, self.connection() as conn:
            chat.bind(conn, session_id, self.actor, request)
        self.assertEqual(unready.exception.status_code, 409)
        self.finish(job_id)
        with self.assertRaises(HTTPException) as wrong_case, self.connection() as conn:
            chat.bind(conn, session_id, self.actor, request.model_copy(update={"medcase_id": unrelated}))
        self.assertEqual(wrong_case.exception.status_code, 409)
        with self.connection() as conn:
            binding = chat.bind(conn, session_id, self.actor, request)
            self.assertEqual(binding["medcase_id"], exact)
            self.assertEqual(binding["version_id"], pending["version_id"])
            conn.execute("UPDATE mda_medcase_data SET data_content='合成新版明细' WHERE mcid=%s", (exact,))
        update = self.enqueue(exact)
        service.run_auto_read_sync(update)
        with (
            patch.object(qa_store, "get_conn", self.connection),
            patch.object(patient_record_sourceqa_service, "engine_choice", return_value="source_qa"),
            patch.object(patient_record_prerun_refresh, "before_launch") as refresh,
        ):
            _, created, (context, _, _) = qa_store.accept(session_id, self.actor, SendMessageRequest(
                content="演示病案有哪些明细？", client_message_id=uuid.uuid4().hex,
                patient_record_binding_revision=1,
            ))
            self.assertTrue(created)
            self.assertEqual(context["version_id"], pending["version_id"])
            refresh.assert_not_called()
        self.finish(update)
        latest = self.state(exact)
        self.assertNotEqual(latest["version_id"], pending["version_id"])
        with self.connection() as conn:
            new_session = create_session(conn, user_id=self.owner)["session_id"]
        with self.assertRaises(HTTPException) as changed, self.connection() as conn:
            chat.bind(conn, new_session, self.actor, request)
        self.assertEqual(changed.exception.status_code, 409)
        with self.connection() as conn:
            current = chat.bind(conn, new_session, self.actor, request.model_copy(
                update={"version_id": latest["version_id"], "encounter_id": latest["encounter_id"]},
            ))
            self.assertEqual(current["version_id"], latest["version_id"])
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s",
                         (pending["version_id"],))
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s",
                         (latest["version_id"],))
        self.assertIsNone(self.state(exact)["version_id"])
        with self.assertRaises(HTTPException) as voided, self.connection() as conn:
            chat.start_context(conn, session_id, self.actor, revision=1)
        self.assertEqual(voided.exception.status_code, 409)
