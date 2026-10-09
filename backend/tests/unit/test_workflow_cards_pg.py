"""Synthetic published children, real discovery/compile/Apply and PG persistence."""
from tests.support import test_env  # noqa: F401
import json
import os
import unittest
from dataclasses import replace
from unittest.mock import patch
import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.services import general_workflow_v2_service as v2
from app.services import workflow_cards_service as cards
from app.services import general_authoring_service as authoring
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema
from tests.unit.test_workflow_cards import draft, card, source

class CardsPG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='workflow_cards')

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def connection(self):
        return psycopg.connect(os.environ['PG_DSN'], row_factory=dict_row)

    def setUp(self):
        flags = replace(get_settings(), feature_general_engine=True, feature_general_workflow_v2=True)
        for owner in ['app.services.runtime_capability_catalog_service.get_settings', 'app.services.skill_service.get_settings']:
            p=patch(owner,return_value=flags);p.start();self.addCleanup(p.stop)
        p=patch.object(v2,'workflow_v2_enabled',return_value=True);p.start();self.addCleanup(p.stop)
        with self.connection() as conn:
            conn.execute("""INSERT INTO users(user_id,username,password_hash,display_name,role,is_active,created_at,updated_at)
                VALUES('cards-user','cards-user','offline-unused','合成调用者','member',true,'fixture','fixture')
                ON CONFLICT(user_id) DO NOTHING""")
            for sid in 'abc':
                skill='child_'+sid
                conn.execute('DELETE FROM skill_versions WHERE skill_id=%s',(skill,))
                conn.execute('DELETE FROM skills WHERE skill_id=%s',(skill,))
                conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,
                    execution_profile,status,visibility_scope,owner_user_id,created_at,updated_at)
                    VALUES(%s,'合成调用能力',%s,'general','general','general_flexible','published','shared','cards-owner','fixture','fixture')""",(skill,skill))
                for version,created in [('version_'+sid,'2026-01-01'),('new_'+sid,'2026-02-01')]:
                    conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,is_published,
                        runtime_mode,runtime_status,input_schema_json,output_schema_json,created_at)
                        VALUES(%s,%s,%s,1,'deep_agent','ready',%s,'{}',%s)""",
                        (version,skill,version,json.dumps({'fields':[dict(key='context',label='材料',type='textarea',required=True)]}),created))

    def prepare(self,conn,value=None):
        return cards.assemble_workflow_cards(conn,value or draft(),user_id='cards-user')

    def test_compile_apply_replay_one_unpublished_parent_exact_manifest(self):
        with self.connection() as conn:
            before=conn.execute('SELECT count(*) AS n FROM skill_versions').fetchone()['n']
            result=self.prepare(conn)
            self.assertEqual(result['issues'],[],result)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions').fetchone()['n'],before)
            self.assertIsNone(result['projection']['frozen_dependencies'])
            session=dict(session_id='cards-apply-fixed',request_id='cards-apply-fixed',object_type='workflow',
                operation='create',workflow_format='general_workflow_v2',resources=[],
                current_valid_snapshot=dict(display_name='合成卡片流程',description='离线编译接既有Apply',
                    workflow_spec={'workflow_definition':result['projection']}))
            # Route readiness is fixture-only; no provider/model invocation or configuration.
            with patch.object(authoring,'_runtime_model_ready',return_value=True):
                first=authoring.apply_session_candidate(conn,session=session,user_id='cards-user',is_admin=False)
                second=authoring.apply_session_candidate(conn,session=session,user_id='cards-user',is_admin=False)
            self.assertEqual(first['version_id'],second['version_id'])
            versions=conn.execute('SELECT is_published,runtime_mode,compiled_dsl_json FROM skill_versions WHERE skill_id=%s',(first['skill_id'],)).fetchall()
            self.assertEqual(len(versions),1)
            self.assertEqual(versions[0]['is_published'],0)
            self.assertEqual(versions[0]['runtime_mode'],'workflow')
            stored=json.loads(versions[0]['compiled_dsl_json'])
            frozen=stored['frozen_dependencies']['skills']
            for sid in 'ab':
                self.assertEqual(frozen[result['step_node_map'][sid]['skill']]['skill_version_id'],'version_'+sid)
            self.assertEqual(v2.compute_execution_definition_hash(stored),result['execution_definition_hash'])

    def test_real_pin_required_type_acl_and_readiness_refusals(self):
        with self.connection() as conn:
            for sql in ["UPDATE skill_versions SET is_published=0 WHERE skill_version_id='version_a'",
                        "UPDATE skill_versions SET runtime_status='pending' WHERE skill_version_id='version_a'",
                        "UPDATE skills SET visibility_scope='private' WHERE skill_id='child_a'"]:
                with conn.transaction(force_rollback=True):
                    conn.execute(sql)
                    result=self.prepare(conn)
                    self.assertIn('workflow_skill_unavailable',[i['code'] for i in result['issues']])
                    self.assertNotIn('projection',result)
            with conn.transaction(force_rollback=True):
                conn.execute("UPDATE skill_versions SET input_schema_json=%s WHERE skill_version_id='version_a'",
                    (json.dumps({'fields':[dict(key='context',type='number',required=True)]}),))
                result=self.prepare(conn)
                self.assertIn('workflow_skill_input_invalid',[i['code'] for i in result['issues']],result)
            value=draft();value['steps'][0]['inputs']={}
            self.assertNotIn('projection',self.prepare(conn,value))

    def test_real_three_child_wait_all_and_each_json_contracts(self):
        with self.connection() as conn:
            value=draft()
            last=card('c',source('collect','values'));last['inputs']['context']['encoding']='json_text'
            last['collect_sources']=[dict(key='first',source=source('step','text','a')),dict(key='second',source=source('step','text','b'))]
            value['steps'].append(last);value['output_fields'][0]['source']=source('step','text','c')
            result=self.prepare(conn,value)
            self.assertEqual(result['issues'],[],result)
            value=draft();value['start_fields'].append(dict(key='files',label='文件',type='list<file>',required=True))
            value['steps'][0].update(handling='each',items_source=source('start','files'))
            value['steps'][0]['inputs']['context'].update(source=source('iteration','item'),transform='read_file_text')
            value['steps'][0]['handoff'][0]['source']=source('step','object','a')
            value['steps'][1]['inputs']['context'].update(source=source('step','items','a'),encoding='json_text')
            result=self.prepare(conn,value)
            self.assertEqual(result['issues'],[],result)
            self.assertIn('iteration',[n['type'] for n in result['projection']['nodes']])
