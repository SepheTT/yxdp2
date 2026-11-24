"""Run detail actions against private PostgreSQL tables and real route ACL."""
from tests.support import test_env  # noqa: F401
import json
import os
import unittest
import uuid
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1 import external_admin, scheduled_tasks, skill_test, workflow_v2_studio
from app.api.v1.skill_runs import router
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from tests.unit import test_patient_record_api as fixture


class RunControlsPG(unittest.TestCase):
    setUpClass = classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = fixture.PatientRecordApiTests.connection

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {'FEATURE_GENERAL_ENGINE':'true','FEATURE_RETRY_INHERIT_SNAPSHOT':'true',
            'FEATURE_SKILL_STUDIO':'true','FEATURE_GENERAL_WORKFLOW_V2':'true'}))
        get_settings.cache_clear(); self.addCleanup(get_settings.cache_clear)
        self.owner, self.other, self.admin, self.viewer = [uuid.uuid4().hex for _ in range(4)]
        self.sid, self.vid, self.rid = [uuid.uuid4().hex for _ in range(3)]
        self.inputs = {'input_text': '合成输入', 'input_files': [], 'options': {'synthetic_option': 'fixed'}}
        with self.connection() as conn:
            for uid, role in [(self.owner,'member'),(self.other,'member'),(self.admin,'admin'),(self.viewer,'viewer')]:
                conn.execute("INSERT INTO users(user_id,username,password_hash,role,department,created_at,updated_at) VALUES(%s,%s,'test-only',%s,'synthetic-dept','fixture','fixture')",(uid,uid,role))
            conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,
                execution_profile,skill_scope,status,owner_user_id,visibility_scope,created_at,updated_at)
                VALUES(%s,'合成能力',%s,'general','general','general_flexible','general','published',%s,'user','fixture','fixture')""",(self.sid,self.sid,self.owner))
            conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,runtime_mode,execution_protocol,
                runtime_status,is_published,compiled_dsl_json,created_at) VALUES(%s,%s,'v1','default','tool_runtime_v1','ready',1,'{}','fixture')""",(self.vid,self.sid))
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at,
                inputs_json,visibility_scope,department_id,run_purpose) VALUES(%s,%s,%s,%s,'合成输入','success','fixture',%s,'shared','synthetic-dept','production_review')""",
                (self.rid,self.sid,self.vid,self.owner,json.dumps(self.inputs)))
        self.actor = CurrentUser(user_id=self.owner, display_name='synthetic',auth_method='debug',department='synthetic-dept',role='member')
        app = FastAPI()
        for test_router in (router, external_admin.router, scheduled_tasks.router, skill_test.router, workflow_v2_studio.router):
            app.include_router(test_router, prefix='/api/v1')
        self.enterContext(patch.object(scheduled_tasks, 'get_conn', self.connection))
        def db():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = db
        app.dependency_overrides[get_current_user] = lambda: self.actor
        self.client = TestClient(app)
        self.enterContext(patch('app.services.general_task_service._EXECUTOR.submit'))
        self.enterContext(patch('app.services.skill_run_control_service.get_settings', return_value=get_settings()))

    def set_actor(self, uid, role):
        self.actor = CurrentUser(user_id=uid, display_name='synthetic',auth_method='debug',department='synthetic-dept',role=role)

    def controls(self):
        return self.client.get(f'/api/v1/skill-runs/{self.rid}/controls')

    def rerun(self):
        return self.client.post(f'/api/v1/skill-runs/{self.rid}/rerun')

    def update(self, sql, args=()):
        with self.connection() as conn:
            conn.execute(sql, args or (self.rid,))

    def test_member_own_and_admin_exact_version_input_new_run(self):
        # Actual creator persists the snapshot; only background dispatch is mocked.
        for uid, role in [(self.owner,'member'), (self.admin,'admin')]:
            self.set_actor(uid, role)
            control = self.controls(); self.assertEqual(control.status_code,200,control.text)
            self.assertTrue(control.json()['data']['can_rerun'],control.text)
            response = self.rerun(); self.assertEqual(response.status_code,200,response.text)
            rid=response.json()['data']['run_id']; self.assertNotEqual(rid,self.rid)
            with self.connection() as conn:
                row=conn.execute('SELECT skill_id,skill_version_id,user_id,inputs_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            self.assertEqual(row['skill_version_id'],self.vid); self.assertEqual(row['skill_id'],self.sid)
            self.assertEqual(row['user_id'],uid)
            saved=json.loads(row['inputs_json']); self.assertEqual(saved['input_text'],self.inputs['input_text'])
            self.assertEqual(saved['options']['synthetic_option'],'fixed')

    def test_other_member_and_viewer_cannot_write(self):
        for uid, role in [(self.other,'member'),(self.viewer,'viewer')]:
            self.set_actor(uid,role)
            response=self.controls(); self.assertEqual(response.status_code,200,response.text)
            self.assertFalse(response.json()['data']['can_rerun'])
            self.assertEqual(self.rerun().status_code,403)
            self.assertEqual(self.client.post(f'/api/v1/skill-runs/{self.rid}/cancel').status_code,403)

    def test_member_and_admin_can_stop_then_rerun(self):
        for uid, role in [(self.owner,'member'),(self.admin,'admin')]:
            self.update("UPDATE general_runs SET status='queued',cancel_requested_at=NULL WHERE run_id=%s")
            self.set_actor(uid,role)
            self.assertTrue(self.controls().json()['data']['can_stop'])
            self.assertEqual(self.rerun().status_code,409)
            stopped=self.client.post(f'/api/v1/skill-runs/{self.rid}/cancel')
            self.assertEqual(stopped.status_code,200,stopped.text)
            self.assertEqual(stopped.json()['data']['status'],'cancelled')

    def test_unpublished_version_and_missing_file_do_not_insert(self):
        self.update('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s',(self.vid,))
        self.assertFalse(self.controls().json()['data']['can_rerun'])
        self.assertEqual(self.rerun().status_code,409)
        self.update('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s',(self.vid,))
        inputs={**self.inputs,'input_files':['deleted-synthetic-file']}
        self.update('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',(json.dumps(inputs),self.rid))
        self.assertIn('文件',self.controls().json()['data']['rerun_reason'])
        self.assertEqual(self.rerun().status_code,409)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE skill_id=%s',(self.sid,)).fetchone()['n'],1)

    def test_terminal_states_and_missing_snapshot(self):
        for status in ('success','failed','cancelled','partial_failed','blocked'):
            self.update('UPDATE general_runs SET status=%s WHERE run_id=%s',(status,self.rid))
            self.assertTrue(self.controls().json()['data']['can_rerun'])
        self.update("UPDATE general_runs SET inputs_json='{}' WHERE run_id=%s")
        self.assertIn('快照',self.controls().json()['data']['rerun_reason'])
        self.assertEqual(self.rerun().status_code,409)

    def test_private_run_denies_other_reader(self):
        self.update("UPDATE general_runs SET visibility_scope='user' WHERE run_id=%s")
        self.set_actor(self.other,'member')
        self.assertEqual(self.controls().status_code,403)
        self.assertEqual(self.rerun().status_code,403)

    def test_schedule_history_detail_progress_controls_and_cancel_share_acl(self):
        task_id=uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("""INSERT INTO scheduled_tasks(task_id,task_name,skill_id,user_id,trigger_type,
                interval_seconds,config_updated_at,created_at,updated_at) VALUES(%s,'合成定时任务',%s,%s,'interval',3600,'fixture','fixture','fixture')""",
                (task_id,self.sid,self.owner))
            conn.execute("UPDATE general_runs SET run_purpose='scheduled_task',scheduled_task_id=%s,status='queued' WHERE run_id=%s",(task_id,self.rid))
        task=self.client.get('/api/v1/skill-runs/'+self.rid)
        self.assertEqual(task.status_code,200,task.text)
        self.assertEqual(task.json()['data']['run_id'],self.rid)
        progress=self.client.get('/api/v1/skill-runs/'+self.rid+'/progress')
        self.assertEqual(progress.status_code,200,progress.text)
        self.assertTrue(self.controls().json()['data']['can_stop'])
        from app.services.scheduled_task_service import get_scheduled_task_detail
        with self.connection() as conn:
            history=get_scheduled_task_detail(conn,task_id,self.owner)['recent_runs']
        self.assertEqual([r['run_id'] for r in history],[self.rid])
        stopped=self.client.post('/api/v1/skill-runs/'+self.rid+'/cancel')
        self.assertEqual(stopped.status_code,200,stopped.text)
        result=self.rerun();self.assertEqual(result.status_code,200,result.text)
        new_id=result.json()['data']['run_id']
        with self.connection() as conn:
            new=conn.execute('SELECT skill_version_id,scheduled_task_id,inputs_json FROM general_runs WHERE run_id=%s',(new_id,)).fetchone()
        self.assertEqual(new['skill_version_id'],self.vid)
        self.assertIsNone(new['scheduled_task_id'])  # Independent manual run, no lease/history mutation.
        self.assertEqual(json.loads(new['inputs_json'])['input_text'],self.inputs['input_text'])
        for uid,role in [(self.other,'member'),(self.viewer,'viewer')]:
            self.set_actor(uid,role)
            self.assertFalse(self.controls().json()['data']['can_rerun'])
            self.assertEqual(self.rerun().status_code,403)

    def test_external_internal_run_cannot_escape_facade_via_manual_rerun(self):
        self.update("UPDATE general_runs SET runtime_origin='external_facade',external_run_id='synthetic-facade' WHERE run_id=%s")
        self.set_actor(self.admin,'admin')
        self.assertIn('外部 API',self.controls().json()['data']['rerun_reason'])
        self.assertEqual(self.rerun().status_code,409)

    def test_pinned_chat_stop_uses_its_owner_but_rerun_requires_context(self):
        self.update("UPDATE general_runs SET run_purpose='pinned_skill_chat',status='queued' WHERE run_id=%s")
        self.assertTrue(self.controls().json()['data']['can_stop'])
        stopped=self.client.post('/api/v1/skill-runs/'+self.rid+'/cancel')
        self.assertEqual(stopped.status_code,200,stopped.text)
        self.assertEqual(stopped.json()['data']['status'],'cancelled')
        self.assertIn('上下文',self.controls().json()['data']['rerun_reason'])
        self.assertEqual(self.rerun().status_code,409)

    def archive(self, *, archived=True, run_id=None):
        return self.client.patch(f'/api/v1/skill-runs/{run_id or self.rid}/archive', json={'archived': archived})

    def test_fixed_skill_archive_and_permission_contract(self):
        self.update("UPDATE general_runs SET run_purpose='pinned_skill_chat' WHERE run_id=%s")
        self.assertEqual(self.archive().status_code, 403)
        self.set_actor(self.admin, 'admin')
        listing = '/api/v1/skill-runs'
        detail = f'{listing}/{self.rid}'
        ids = {'skill_id': self.sid}
        self.assertEqual(self.archive(run_id='missing').status_code, 404)
        self.update("UPDATE general_runs SET inputs_json=%s WHERE run_id=%s",
                    (json.dumps({'_document_sections': {'material_hash': 'missing'}}), self.rid))
        self.assertFalse(self.client.get(listing, params=ids).json()['data']['items'][0]['can_archive'])
        self.assertEqual(self.archive().status_code, 403)
        self.update("UPDATE general_runs SET status='queued',inputs_json=%s WHERE run_id=%s",
                    (json.dumps(self.inputs), self.rid))
        self.assertFalse(self.client.get(listing, params=ids).json()['data']['items'][0]['can_archive'])
        self.assertEqual(self.archive().status_code, 409)

        parent_id = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("""INSERT INTO general_runs(run_id, skill_id, input_text, created_at, run_purpose)
                VALUES (%s,%s,'','2026-01-01T00:00:00Z','studio_eval')""", (parent_id, self.sid))
        self.update("UPDATE general_runs SET status='success',parent_run_id=%s WHERE run_id=%s", (parent_id, self.rid))
        self.assertEqual(self.archive().status_code, 409)
        self.update("UPDATE general_runs SET parent_run_id=NULL WHERE run_id=%s")

        def items(**filters):
            return self.client.get(listing, params={**ids, **filters}).json()['data']['items']

        self.assertTrue(items()[0]['can_archive'])
        self.assertEqual(self.archive().status_code, 200)
        self.assertEqual(items(), [])
        exported = self.client.get(f'{listing}/export', params=ids)
        self.assertEqual(exported.status_code, 404)
        self.assertEqual(exported.json()['detail'], 'no_runs_to_export')
        archived = items(archived=True)
        self.assertEqual([r['run_id'] for r in archived], [self.rid])
        self.assertTrue(archived[0]['can_archive'])
        self.assertEqual(self.client.get(detail).status_code, 200)
        self.assertEqual(self.client.get(f'{detail}/events').status_code, 200)
        self.assertEqual(self.archive(archived=False).status_code, 200)
        self.assertEqual([r['run_id'] for r in items()], [self.rid])

    def test_studio_archive_both_exact_version_histories_and_original_details(self):
        self.update("UPDATE general_runs SET run_purpose='studio_eval' WHERE run_id=%s")
        paths = [f'/api/v1/skill-editor/{self.sid}/versions/{self.vid}/previews',
                 f'/api/v1/workflow-v2/skills/{self.sid}/versions/{self.vid}/test-runs']
        self.set_actor(self.admin, 'admin')
        for path in paths:
            response = self.client.get(path)
            payload = response.json().get('data', response.json())
            self.assertTrue(payload['items'][0]['can_archive'], response.text)
        self.assertEqual(self.archive().status_code, 200)
        for path in paths:
            current = self.client.get(path).json()
            archived = self.client.get(path, params={'archived': 'true'}).json()
            self.assertEqual(current.get('data', current)['items'], [])
            self.assertEqual([r['run_id'] for r in archived.get('data', archived)['items']], [self.rid])
        self.set_actor(self.owner, 'member')
        self.assertEqual(self.client.get(f'/api/v1/skill-editor/previews/{self.rid}').status_code, 200)
        self.assertEqual(self.client.get(f'/api/v1/workflow-v2/test-runs/{self.rid}/events').status_code, 200)
        for path in paths:
            self.assertEqual(self.client.get(path, params={'archived': 'true'}).status_code, 403)
        self.set_actor(self.other, 'member')
        self.assertEqual(self.client.get(f'/api/v1/skill-editor/previews/{self.rid}').status_code, 404)
        self.set_actor(self.admin, 'admin')
        self.assertEqual(self.archive(archived=False).status_code, 200)

    def test_scheduled_archive_filters_before_limit_and_preserves_pointer(self):
        task_id = uuid.uuid4().hex
        self.set_actor(self.owner, 'admin')
        with self.connection() as conn:
            conn.execute("""INSERT INTO scheduled_tasks(task_id,task_name,skill_id,user_id,trigger_type,
                interval_seconds,config_updated_at,created_at,updated_at,last_run_id)
                VALUES(%s,'合成定时任务',%s,%s,'interval',3600,'fixture','fixture','fixture',%s)""",
                (task_id, self.sid, self.owner, self.rid))
            conn.execute("""UPDATE general_runs SET run_purpose='scheduled_task',scheduled_task_id=%s,
                created_at='2026-02-01' WHERE run_id=%s""", (task_id, self.rid))
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,user_id,input_text,status,
                created_at,run_purpose,scheduled_task_id)
                SELECT %s || n::text,%s,%s,'','success','2026-01-' || lpad(n::text,2,'0'),'scheduled_task',%s
                FROM generate_series(1,20) n""", (task_id, self.sid, self.owner, task_id))
        path = f'/api/v1/scheduled-tasks/{task_id}'
        current = self.client.get(path).json()
        self.assertEqual(len(current['recent_runs']), 20)
        self.assertTrue(current['recent_runs'][0]['can_archive'])
        self.assertEqual(self.archive().status_code, 200)
        current = self.client.get(path).json()
        self.assertEqual(current['last_run_id'], self.rid)
        self.assertEqual(len(current['recent_runs']), 20)
        self.assertNotIn(self.rid, [r['run_id'] for r in current['recent_runs']])
        archived = self.client.get(path, params={'archived': 'true'}).json()
        self.assertEqual([r['run_id'] for r in archived['recent_runs']], [self.rid])
        self.set_actor(self.owner, 'member')
        self.assertEqual(self.client.get(path, params={'archived': 'true'}).status_code, 403)
        self.set_actor(self.admin, 'admin')
        self.assertEqual(self.client.get(path, params={'archived': 'true'}).status_code, 403)
        self.assertEqual(self.archive(archived=False).status_code, 200)

    def test_external_archive_requires_exact_link_and_both_terminal(self):
        from app.services.external_skill_facade_service import ExternalAuthContext, cancel_external_run, get_external_run

        external_id, other_id, tenant_id, key_id, exposure_id = [str(uuid.uuid4()) for _ in range(5)]
        with self.connection() as conn:
            conn.execute("""INSERT INTO external_tenants(tenant_id,tenant_name,created_at,updated_at)
                VALUES(%s,'合成调用方',now(),now())""", (tenant_id,))
            conn.execute("""INSERT INTO external_api_keys(api_key_id,tenant_id,key_prefix,key_hash,created_at)
                VALUES(%s,%s,'synthetic',%s,now())""", (key_id, tenant_id, key_id))
            conn.execute("""INSERT INTO external_skill_exposures(exposure_id,tenant_id,external_skill_id,
                display_name,skill_id,skill_version_id,adapter_kind,status,created_at,updated_at)
                VALUES(%s,%s,'synthetic','合成能力',%s,%s,'general_file_skill','active',now(),now())""",
                (exposure_id, tenant_id, self.sid, self.vid))
            for ext_id, date in ((external_id, '2026-02-01'), (other_id, '2026-01-01')):
                conn.execute("""INSERT INTO external_skill_runs(external_run_id,tenant_id,api_key_id,exposure_id,
                    external_skill_id,mode,status,idempotency_key,facade_user_id,created_at)
                    VALUES(%s,%s,%s,%s,'synthetic','async','succeeded',%s,%s,%s)""",
                    (ext_id, tenant_id, key_id, exposure_id, ext_id, self.owner, date))
            conn.execute("UPDATE general_runs SET external_run_id=%s WHERE run_id=%s", (external_id, self.rid))

        def wrapper(ref, status='succeeded', ext_id=external_id):
            self.update("UPDATE external_skill_runs SET internal_run_ref_json=%s,status=%s WHERE external_run_id=%s",
                        (ref, status, ext_id))

        def listed(**filters):
            response = self.client.get('/api/v1/admin/external/skill-runs', params={
                'tenant_id': tenant_id, 'limit': 1, **filters})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()['runs']

        valid = json.dumps({'kind': 'general_run', 'run_id': self.rid})
        self.set_actor(self.admin, 'admin')
        for ref, status in ((None, 'succeeded'), ('{broken', 'succeeded'), (valid, 'running'),
                            (json.dumps({'kind': 'review_run', 'run_id': self.rid}), 'succeeded'),
                            (json.dumps({'kind': 'general_run', 'run_id': 'wrong'}), 'succeeded')):
            with self.subTest(status=status, ref=ref):
                wrapper(ref, status)
                self.assertIsNone(listed()[0]['archive_run_id'])
                self.assertEqual(self.archive().status_code, 409)
        wrapper(valid)
        wrapper(valid, ext_id=other_id)  # A backlink alone cannot archive that other wrapper.
        context = ExternalAuthContext(key_id, tenant_id, ['async'], [])
        for origin in ('external_facade', 'internal'):
            with self.subTest(origin=origin):
                self.update("UPDATE general_runs SET runtime_origin=%s WHERE run_id=%s", (origin, self.rid))
                with self.connection() as conn:
                    public_before = get_external_run(conn, context, external_id)
                self.assertEqual(listed()[0]['archive_run_id'], self.rid)
                self.assertEqual(self.archive().status_code, 200)
                self.assertEqual(listed()[0]['external_run_id'], other_id)
                self.assertIsNone(listed()[0]['archive_run_id'])
                self.assertEqual(listed(archived='true')[0]['archive_run_id'], self.rid)
                tenant = self.client.get(f'/api/v1/admin/external/tenants/{tenant_id}', params={'archived': 'true'})
                self.assertEqual(tenant.status_code, 200, tenant.text)
                self.assertEqual([r['external_run_id'] for r in tenant.json()['runs']], [external_id])
                with self.connection() as conn:
                    self.assertEqual(get_external_run(conn, context, external_id), public_before)
                    self.assertEqual(cancel_external_run(conn, context, external_id), public_before)
                self.assertEqual(self.archive(archived=False).status_code, 200)
