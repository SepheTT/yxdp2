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
from app.api.v1.skill_runs import router
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from tests.unit import test_patient_record_api as fixture


class RunControlsPG(unittest.TestCase):
    setUpClass = classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = fixture.PatientRecordApiTests.connection

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {'FEATURE_GENERAL_ENGINE':'true','FEATURE_RETRY_INHERIT_SNAPSHOT':'true'}))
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
        app = FastAPI(); app.include_router(router, prefix='/api/v1')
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

    def case_run(self):
        case_id=uuid.uuid4().hex
        snapshot=[dict(skill_id=self.sid,skill_version_id=self.vid,product_id='synthetic',runtime_adapter='clinical_case',
            snapshot_schema_version='v1',authoring_bundle_snapshot={'launch_contract':{'input_kind':'case'}})]
        with self.connection() as conn:
            conn.execute("INSERT INTO review_cases(case_id,case_name,patient_id_masked,case_version,created_at) VALUES(%s,'合成病例','synthetic',1,'fixture')",(case_id,))
            conn.execute("""INSERT INTO review_runs(run_id,case_id,status,owner_user_id,visibility_scope,department_id,
                run_purpose,case_snapshot_version,selected_skills_json,skill_ids_json,review_types_json,runtime_options_json,created_at)
                VALUES(%s,%s,'success',%s,'shared','synthetic-dept','production_review',1,%s,%s,'[]','{}','fixture')""",
                (self.rid+'case',case_id,self.owner,json.dumps(snapshot),json.dumps([self.sid])))
        self.rid+='case'
        return case_id

    def test_case_permissions_and_existing_snapshot_retry(self):
        from unittest.mock import AsyncMock
        self.case_run()
        with patch('app.services.skill_run_router_service.retry_review_queued',new_callable=AsyncMock,
                   return_value=('synthetic-new-case','queued')) as retry:
            for uid, role, allowed in [(self.owner,'member',True),(self.admin,'admin',True),
                                       (self.other,'member',False),(self.viewer,'viewer',False)]:
                self.set_actor(uid,role)
                response=self.controls(); self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(response.json()['data']['can_rerun'],allowed,response.text)
                result=self.rerun(); self.assertEqual(result.status_code,200 if allowed else 403,result.text)
            self.assertEqual(retry.await_count,2)

    def test_changed_case_or_unpublished_version_blocks_before_retry(self):
        case_id=self.case_run()
        self.update('UPDATE review_cases SET case_version=2 WHERE case_id=%s',(case_id,))
        self.assertFalse(self.controls().json()['data']['can_rerun'])
        self.assertEqual(self.rerun().status_code,409)
        self.update('UPDATE review_cases SET case_version=1 WHERE case_id=%s',(case_id,))
        self.update('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s',(self.vid,))
        self.assertFalse(self.controls().json()['data']['can_rerun'])
        self.assertEqual(self.rerun().status_code,409)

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
