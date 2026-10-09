"""PR1 exact published pin versus latest, with real isolated schema and live discovery."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from unittest.mock import patch
from dataclasses import replace
import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.services import general_workflow_v2_service as svc
from app.services import general_workflow_v2_studio_projection as projection
from tests.support.pg_temp_schema import set_up_temp_pg_schema,tear_down_temp_pg_schema


class ExactContractPG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls,prefix='call_contract')

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def connection(self):
        import os
        return psycopg.connect(os.environ['PG_DSN'],row_factory=dict_row)

    def setUp(self):
        self.flags=patch('app.services.runtime_capability_catalog_service.get_settings',return_value=replace(
            get_settings(),feature_general_engine=True,feature_general_workflow_v2=True))
        self.flags.start();self.addCleanup(self.flags.stop)
        self.enabled=patch.object(svc,'require_workflow_v2_enabled');self.enabled.start();self.addCleanup(self.enabled.stop)
        with self.connection() as conn:
            conn.execute("""INSERT INTO users(user_id,username,password_hash,display_name,role,is_active,created_at,updated_at)
                VALUES('pr1-user','pr1-user','offline-unused','合成调用者','member',true,'fixture','fixture')
                ON CONFLICT (user_id) DO NOTHING""")
            conn.execute('DELETE FROM skill_versions WHERE skill_id=%s',('pr1-child',))
            conn.execute('DELETE FROM skills WHERE skill_id=%s',('pr1-child',))
            conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,execution_profile,status,
                visibility_scope,owner_user_id,created_at,updated_at) VALUES('pr1-child','合成审核能力',
                'pr1-child','general','general','general_flexible','published','shared','pr1-owner','fixture','fixture')""")
            for version,key,created in [('pr1-old','old_context','2026-01-01'),('pr1-new','new_context','2026-02-01')]:
                conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,
                    is_published,runtime_mode,runtime_status,input_schema_json,output_schema_json,created_at)
                    VALUES(%s,'pr1-child',%s,1,'deep_agent','ready',%s,%s,%s)""",(version,version,
                    json.dumps({'fields':[{'key':key,'label':'审核材料','type':'textarea','required':True}]}),
                    json.dumps({'result_contract':{'kind':'json','required_keys':[key]}}),created))

    def read(self,conn,version='pr1-old'):
        return projection.read_workflow_v2_call_contract(conn,skill_id='pr1-child',version_id=version,
            user_id='pr1-user',is_admin=False)

    def test_old_pin_and_latest_contract_never_mix(self):
        with self.connection() as conn:
            latest=svc.DbDependencyResolver(conn,user_id='pr1-user',is_admin=False).resolve_skill(node_id='x',skill_id='pr1-child')
            self.assertEqual(latest['skill_version_id'],'pr1-new')
            result=self.read(conn)
            self.assertTrue(result['callable'],result)
            self.assertEqual(result['version_id'],'pr1-old')
            self.assertEqual(result['version_label'],'pr1-old')
            self.assertEqual(result['input_fields'][0]['key'],'old_context')
            self.assertEqual(result['input_fields'][0]['raw_type'],'textarea')
            self.assertEqual(result['result_contract']['required_keys'],['old_context'])
            newer=self.read(conn,'pr1-new')
            self.assertNotEqual(result['contract_hash'],newer['contract_hash'])
            catalog=svc.build_workflow_v2_skill_catalog(conn,user_id='pr1-user',is_admin=False)
            self.assertTrue(all(c['version_id']=='pr1-new' for c in catalog if c['skill_id']=='pr1-child'))

    def test_withdrawn_exact_version_and_current_acl_changes_refuse(self):
        with self.connection() as conn:
            self.assertTrue(self.read(conn)['callable'])
            conn.execute("UPDATE skill_versions SET is_published=0 WHERE skill_version_id='pr1-old'")
            result=self.read(conn);self.assertFalse(result['callable']);self.assertNotIn('input_fields',result)
            conn.execute("UPDATE skill_versions SET is_published=1 WHERE skill_version_id='pr1-old'")
            conn.execute("UPDATE skills SET visibility_scope='private' WHERE skill_id='pr1-child'")
            result=self.read(conn);self.assertFalse(result['callable']);self.assertNotIn('version_label',result)

    def test_unready_exact_pin_is_not_replaced_by_ready_latest(self):
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET runtime_status='pending' WHERE skill_version_id='pr1-old'")
            result=self.read(conn);self.assertFalse(result['callable']);self.assertNotIn('input_fields',result)
            self.assertTrue(self.read(conn,'pr1-new')['callable'])
