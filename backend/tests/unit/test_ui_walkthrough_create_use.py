"""Synthetic regressions for material uploads and installed workflow eligibility."""
from tests.support import test_env  # noqa: F401
import json
from copy import deepcopy
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch
import unittest
from app.services import skill_runtime_policy as policy, general_task_service as tasks
from app.services import deep_agent_tool_runtime_service as runtime
from app.services.launch_contract_service import infer_launch_contract, normalize_launch_contract_payload
from tests.unit.test_tool_runtime_host_case_context import _dispatch_ctx, _run_ctx
from tests.unit.test_capability_library_service import skill
from app.services import capability_library_service as library

class MaterialUploadsTests(unittest.TestCase):
    def test_material_chat_contract_accepts_optional_files_and_preserves_explicit_contract(self):
        s = skill('m', scope='user', owner='u1')
        v = dict(runtime_mode='deep_agent', runtime_adapter='deep_agent',
                 authoring_meta_json=json.dumps({'form_source': {'processing': 'material'}}))
        contract = infer_launch_contract(skill=s, version=v)
        self.assertEqual(contract['mode'], 'chat')
        self.assertFalse(contract['requires_upload'])
        self.assertEqual(normalize_launch_contract_payload(contract)['accepts_file_types'], contract['accepts_file_types'])
        self.assertTrue({'pdf', 'docx', 'txt'} <= set(contract['accepts_file_types']))
        old = infer_launch_contract(skill=s, version={'runtime_mode': 'default'})
        self.assertEqual(old['accepts_file_types'], [])

    def test_inline_result_reads_only_this_runs_uploaded_synthetic_file(self):
        with TemporaryDirectory() as root:
            path = Path(root)/'synthetic.txt'; path.write_text('【合成病例】验证标记：synthetic-attachment-739')
            ctx = _dispatch_ctx({'output_schema': {'result_contract': {'kind': 'text'}}})
            ctx.runtime_files = [dict(file_id='synthetic', original_name='synthetic.txt', stored_path=str(path))]
            tools = runtime._build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=ctx, sandbox_available=False)
            self.assertIn('read_uploaded_file', tools.executors)
            self.assertNotIn('execute_command', tools.executors)
            with patch.object(tasks, 'fetch_one', return_value=None):
                result = tools.executors['read_uploaded_file']({'file_id': 'synthetic'}).payload
                self.assertIn('synthetic-attachment-739', result['content'])
                denied = tools.executors['read_uploaded_file']({'file_id': 'someone-else'}).payload
                self.assertIn('error', denied)
            prompt = runtime._build_tool_runtime_prompt(base_prompt='整理输入', bound_files=[], runtime_files=ctx.runtime_files,
                version_meta=ctx.version_meta, agent_policy={}, tool_schemas=tools.schemas)
            self.assertIn('read_uploaded_file', prompt)
            self.assertIn('用户已上传文件', prompt)
            empty = runtime._build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=_dispatch_ctx(ctx.version_meta), sandbox_available=False)
            self.assertNotIn('read_uploaded_file', empty.executors)

class InstalledWorkflowTests(unittest.TestCase):
    def fixture(self):
        s = skill('batch', scope='system', owner='admin', skill_kind='workflow')
        from app.services.user_table_review import definition
        graph = definition('合成逐对象审核', reviewer={'skill_id':'judge', 'skill_version_id':'judge-v1','input_key':'input'})
        graph['frozen_dependencies'] = {'skills':{'judge':{'skill_id':'judge','skill_version_id':'judge-v1','runtime_mode':'default','external_write_capable':False}},'knowledge_scopes':{},'model_routes':{},'external_operations':{}}
        v = dict(skill_id='batch', skill_version_id='published-batch', is_published=1,
                 runtime_mode='workflow', bundle_status='staging', source_type='content_release',
                 bundle_root_path=None, package_id=None, snapshot_digest='synthetic-digest',
                 compiled_dsl_json=json.dumps(graph),
                 authoring_meta_json=json.dumps({'content_release': {'schema_version': 'content_release_general_install/v1',
                     'deployment_id': 'synthetic-install', 'asset_key': 'synthetic-batch'}}))
        return s, v

    def batch(self, s, v):
        return policy.batch_resolve_runtime_policies(None, ['batch'], user_id='admin', is_admin=True,
            prefetched_skills={'batch': s}, fetch_all_fn=lambda conn,q,p: [v] if 'FROM skill_versions' in q else [])['batch']

    def test_exact_staging_workflow_becomes_launchable_only_after_content_owner_validation(self):
        s,v = self.fixture()
        item = dict(family='general_workflow_v2', target_refs_json=json.dumps({'skill_version_id': v['skill_version_id']}))
        with patch.object(policy, '_fetch_one', return_value=item), patch('app.services.content_deployment_service._check_general_batch_target') as verify:
            result = self.batch(s,v)
            self.assertTrue(result['can_run']); verify.assert_called_once()
            self.assertTrue(verify.call_args.kwargs['published'])
            with patch('app.services.published_version_display.published_version_numbers', return_value={}), patch.object(library, '_candidate_rows', return_value=[s]), patch.object(library, '_latest_unpublished_version_map', return_value={}), patch.object(library, '_listing_map', return_value={}), patch.object(library, 'batch_resolve_runtime_policies', return_value={'batch':result}), patch('app.services.platform_batch_wrapper.fetch_all', return_value=[]):
                # Synthetic author workflow has no platform reverse registration.
                card = library.list_capability_library(None, subject={'user_id':'admin','role':'admin'})['items'][0]
                self.assertEqual(card['resolved_version_id'], 'published-batch')
                self.assertTrue(card['availability']['can_launch'])
                self.assertNotEqual(card['capability_action']['action'], 'unavailable')
        with patch.object(policy, '_fetch_one', return_value=item), patch('app.services.content_deployment_service._check_general_batch_target', side_effect=ValueError('fingerprint drift')):
            self.assertEqual(self.batch(s,v)['reason'], 'no_published_version')

    def test_draft_missing_snapshot_bundle_or_wrong_family_remain_blocked(self):
        s,v = self.fixture()
        for field,value in [('is_published',0), ('snapshot_digest',None), ('package_id','bundle'),
                            ('runtime_mode','deep_agent'), ('source_type','manual')]:
            with self.subTest(field=field), patch.object(policy, '_verify_legacy_content_workflow') as verify:
                self.assertFalse(self.batch(s,{**v,field:value})['can_run']); verify.assert_not_called()
        with patch.object(policy, '_fetch_one', return_value={'family':'general_skill'}):
            self.assertFalse(self.batch(s,v)['can_run'])

class WalkthroughFrontendTests(unittest.TestCase):
    def test_shared_submit_key(self):
        import subprocess
        root = Path(__file__).resolve().parents[3]/'frontend'
        for name in ('src/lib/chat-submit-key.test.ts',):
            result = subprocess.run([str(root/'node_modules/.bin/tsx'), name], cwd=root, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

class InstalledWorkflowPostgresTests(unittest.TestCase):
    def test_real_sql_does_not_discard_verified_unbundled_published_workflow(self):
        import os, psycopg
        from psycopg.rows import dict_row
        from uuid import uuid4
        with psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row) as conn:
            schema = 'uiwalk_' + uuid4().hex
            conn.execute('CREATE SCHEMA ' + schema); conn.execute('SET search_path TO '+schema)
            conn.execute('CREATE TABLE skills(skill_id text,status text,visibility_scope text,owner_user_id text,execution_profile text)')
            conn.execute('CREATE TABLE skill_versions(skill_id text,skill_version_id text,is_published int,bundle_status text,source_type text,runtime_mode text,bundle_root_path text,package_id text,snapshot_digest text,authoring_meta_json text,compiled_dsl_json text,created_at text)')
            conn.execute('CREATE TABLE skill_installs(install_id text,installed_skill_id text,user_id text,installed_version_id text,pin_version bool,listing_id text,installed_at text,status text)')
            fixture = InstalledWorkflowTests(); s,v = fixture.fixture()
            conn.execute("INSERT INTO skills VALUES('batch','published','system','admin','general_flexible')")
            columns = list(v)+['created_at']; values = list(v.values())+['2026-10-12']
            conn.execute('INSERT INTO skill_versions('+','.join(columns)+') VALUES('+','.join(['%s']*len(values))+')', values)
            with patch.object(policy, '_verify_legacy_content_workflow', return_value=True):
                single = policy.resolve_runtime_policy(conn, 'batch', user_id='admin', is_admin=True, require_general=False)
                batch = policy.batch_resolve_runtime_policies(conn, ['batch'], user_id='admin', is_admin=True)['batch']
            self.assertTrue(single['can_run']); self.assertEqual(single['version_id'], batch['version_id'])
            with patch.object(policy, '_verify_legacy_content_workflow', return_value=False):
                self.assertFalse(policy.resolve_runtime_policy(conn,'batch',user_id='admin',is_admin=True,require_general=False)['can_run'])
            conn.rollback()  # all synthetic DDL/data removed
