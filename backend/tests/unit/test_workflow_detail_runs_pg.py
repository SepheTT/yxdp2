"""Exact workflow histories and pinned-chat result ACL, without running a model."""
from tests.support import test_env  # noqa: F401
import json
import os
import unittest
from dataclasses import replace
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.services import skill_run_router_service as runs
from app.services.general_workflow_v2_studio_projection import list_workflow_v2_test_runs
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


class WorkflowDetailRunsPG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='workflow_detail')

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def connection(self):
        return psycopg.connect(os.environ['PG_DSN'], row_factory=dict_row)

    def setUp(self):
        self.flags = patch.object(runs, 'get_settings', return_value=replace(get_settings(), feature_general_engine=True))
        self.flags.start()
        self.addCleanup(self.flags.stop)
        with self.connection() as conn:
            conn.execute('DELETE FROM general_runs')
            conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,skill_kind,
                applicable_review_type,execution_profile,status,visibility_scope,owner_user_id,created_at,updated_at)
                VALUES ('flow','测试流程','flow','general','workflow','general','general_flexible','published','private','owner','fixture','fixture')
                ON CONFLICT(skill_id) DO NOTHING""")
            for vid in ['v0','v1','v2']:
                conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,is_published,
                    runtime_mode,runtime_adapter,created_at) VALUES(%s,'flow',%s,1,'workflow','workflow','fixture')
                    ON CONFLICT(skill_version_id) DO NOTHING""",(vid,vid))

    def insert(self, conn, rid, *, purpose='production_review', version='v1', owner='owner',
               origin='internal', parent=None, external=None, created='2026-10-10T01:00:00Z'):
        conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,status,input_text,
            runtime_mode,run_purpose,runtime_origin,parent_run_id,external_run_id,created_at,output,
            skill_version_snapshot_json)
            VALUES(%s,'flow',%s,%s,'success','合成输入','workflow',%s,%s,%s,%s,%s,%s,%s)""",
            (rid,version,owner,purpose,origin,parent,external,created,'原运行结果',
             json.dumps({'skill_id':'flow','skill_version_id':version,'version_label':version})))

    def history(self, conn, **kwargs):
        return runs.list_skill_runs(conn, skill_id='flow', skill_version_id='v1', user_id='owner',
            role='member', department=None, is_department_head=False, **kwargs)

    def read(self, conn, rid, *, user='owner', role='member'):
        return runs.get_skill_run_detail(conn, rid, user_id=user, role=role,
            department=None,is_department_head=False)

    def test_formal_lists_manual_and_pinned_chat_same_version_excludes_trials_children_and_external(self):
        with self.connection() as conn:
            self.insert(conn,'manual')
            self.insert(conn,'pinned',purpose='pinned_skill_chat')
            for rid,options in [('trial',{'purpose':'studio_eval'}),('chat_tool',{'purpose':'chat_tool'}),
                ('scheduled',{'purpose':'scheduled_task'}),('foreign-version',{'version':'v2'}),
                ('private-other',{'owner':'other'}),('child',{'purpose':'pinned_skill_chat','parent':'pinned'}),
                ('external-id',{'purpose':'pinned_skill_chat','external':'facade-id'}),
                ('external-origin',{'purpose':'pinned_skill_chat','origin':'external_facade'})]:
                self.insert(conn,rid,**options)
            result=self.history(conn)
            self.assertEqual({r['run_id'] for r in result['items']},{'manual','pinned'})
            self.assertEqual(result['total'],2)
            self.assertEqual(self.history(conn,page=1,page_size=1)['total'],2)
            self.assertEqual(len(self.history(conn,page=2,page_size=1)['items']),1)

    def test_pinned_detail_progress_and_events_keep_existing_acl(self):
        with self.connection() as conn:
            self.insert(conn,'pinned',purpose='pinned_skill_chat')
            detail=self.read(conn,'pinned')
            self.assertEqual(detail['run_id'],'pinned')
            self.assertEqual(detail['analysis_result']['output'],'原运行结果')
            self.assertEqual(detail['skill_version_snapshot']['skill_version_id'],'v1')
            self.assertIsNone(runs.get_general_task(conn,'pinned'))
            self.assertEqual(self.read(conn,'pinned',user='admin',role='admin')['run_id'],'pinned')
            for method in [runs.get_skill_run_detail,runs.get_skill_run_progress,runs.get_skill_run_events]:
                options={} if method is runs.get_skill_run_detail else {'after_seq':0}
                with self.assertRaises(runs.SkillRunRouteError) as error:
                    method(conn,'pinned',user_id='other',role='member',department=None,is_department_head=False,**options)
                self.assertEqual(error.exception.status_code,403)
            self.assertEqual(runs.get_skill_run_progress(conn,'pinned',after_seq=0,user_id='owner',role='member',
                department=None,is_department_head=False)['run_id'],'pinned')
            with self.assertRaises(runs.SkillRunRouteError) as error:
                runs.get_skill_run_events(conn,'pinned',after_seq=0,user_id='owner',role='member',
                    department=None,is_department_head=False)
            self.assertEqual(error.exception.status_code,403)
            events=runs.get_skill_run_events(conn,'pinned',after_seq=0,user_id='admin',role='admin',
                department=None,is_department_head=False)
            self.assertTrue(events['technical_access'])
            self.assertEqual(events['items'],[])

    def test_external_cannot_be_read_as_formal_pinned_chat(self):
        with self.connection() as conn:
            self.insert(conn,'trial',purpose='studio_eval')
            self.insert(conn,'external',purpose='pinned_skill_chat',external='external')
            self.insert(conn,'origin',purpose='pinned_skill_chat',origin='external_facade')
            for rid in ['external','origin']:
                with self.assertRaises(runs.SkillRunRouteError) as error:
                    self.read(conn,rid,user='admin',role='admin')
                self.assertEqual(error.exception.status_code,404)

    def test_unpublished_studio_trial_standard_detail_progress_and_owner_acl(self):
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET is_published=0 WHERE skill_version_id='v0'")
            self.insert(conn,'trial',purpose='studio_eval',version='v0')
            self.assertEqual(self.read(conn,'trial')['analysis_result']['output'],'原运行结果')
            self.assertEqual(self.read(conn,'trial')['skill_version_snapshot']['skill_version_id'],'v0')
            self.assertEqual(self.read(conn,'trial',user='admin',role='admin')['run_id'],'trial')
            self.assertEqual(runs.get_skill_run_progress(conn,'trial',after_seq=0,user_id='owner',role='member',
                department=None,is_department_head=False)['run_id'],'trial')
            for reader,options in [(self.read,{}),(runs.get_skill_run_progress,dict(after_seq=0)),(runs.get_skill_run_events,dict(after_seq=0))]:
                with self.assertRaises(runs.SkillRunRouteError) as error:
                    if reader==self.read: reader(conn,'trial',user='other')
                    else: reader(conn,'trial',user_id='other',role='member',department=None,is_department_head=False,**options)
                self.assertEqual(error.exception.status_code,404)
            self.assertEqual(self.history(conn)['total'],0)

    def test_trial_is_durable_exact_and_not_dependent_on_form_preview_pointer(self):
        with self.connection() as conn:
            self.insert(conn,'publish-proof',purpose='studio_eval')
            self.insert(conn,'old-version',purpose='studio_eval',version='v0')
            self.insert(conn,'formal',purpose='pinned_skill_chat')
            self.insert(conn,'other-owner',purpose='studio_eval',owner='other')
            result=list_workflow_v2_test_runs(conn,skill_id='flow',version_id='v1',user_id='owner',is_admin=False)
            self.assertEqual([r['run_id'] for r in result['items']],['publish-proof'])
            result=list_workflow_v2_test_runs(conn,skill_id='flow',version_id='v1',user_id='admin',is_admin=True)
            self.assertEqual({r['run_id'] for r in result['items']},{'publish-proof','other-owner'})
