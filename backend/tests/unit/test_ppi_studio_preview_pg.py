"""Real saved-version SSE -> proof -> publish -> formal start, isolated PG/mock."""
from tests.support import test_env  # noqa: F401

import json
import os
import tempfile
import time
import unittest
import uuid
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1 import skills, skill_runs, skill_test
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.services import general_task_service as tasks, general_workflow_v2_service as v2
from app.services import general_workflow_v2_runtime as runtime, skill_run_service as streams
from app.services import table_review_service as table
from app.services.ppi_review_workflow import fixed_definition
from app.services.general_workflow_v2_executors import NodeFailure
from tests.unit import test_patient_record_api as fixture
from tests.unit.test_ppi_review_s1s2 import workbook, MAPPING


class PpiStudioPreviewPG(unittest.TestCase):
    setUpClass = classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = fixture.PatientRecordApiTests.connection

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            'LLM_MOCK_MODE': 'true', 'FEATURE_GENERAL_ENGINE': 'true',
            'FEATURE_GENERAL_WORKFLOW_V2': 'true', 'FEATURE_SKILL_STUDIO': 'true'}))
        get_settings.cache_clear()
        self.addCleanup(get_settings.cache_clear)
        self.owner, self.sid, self.vid, self.file, self.doc = [uuid.uuid4().hex for _ in range(5)]
        storage = Path(get_settings().storage_root)
        storage.mkdir(parents=True, exist_ok=True)
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir=storage))
        self.path = Path(tmp) / 'synthetic.xlsx'
        workbook(self.path, (1, 2))
        self.mapping = dict(sheet='synthetic', header_rows=[1], data_start_row=2, column_mapping=MAPPING)
        self.inputs = {'file': self.file, 'mapping': json.dumps(self.mapping)}
        self.definition = fixed_definition([self.doc])
        with self.connection() as conn:
            conn.execute("""INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                VALUES(%s,%s,'test-only','member','fixture','fixture')""", (self.owner, self.owner))
            conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,
                applicable_review_type,execution_profile,skill_scope,status,owner_user_id,
                visibility_scope,created_at,updated_at,publish_restricted)
                VALUES(%s,'synthetic PPI',%s,'general','general','general_flexible','general',
                'draft',%s,'user','fixture','fixture',false)""", (self.sid, self.sid, self.owner))
            for fid, name, path in [(self.file, 'synthetic.xlsx', str(self.path)),
                                    ('guide-' + self.doc, 'synthetic-guideline.pdf', None)]:
                conn.execute("""INSERT INTO files(file_id,original_name,stored_path,storage_key,file_sha256,
                    file_size_bytes,owner_user_id,created_at)
                    VALUES(%s,%s,%s,%s,'synthetic',1,%s,'fixture')""", (fid, name, path,
                        str(self.path.relative_to(storage)) if path else 'synthetic-guide-' + fid, self.owner))
            conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','fixture')", (self.doc,))
            conn.execute("""INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,
                upload_status,parse_status,index_status,is_searchable,active_parse_run_id,version_label,created_at)
                VALUES(%s,'合成指南','guideline',%s,'success','success','success',true,'synthetic-parse','v1','fixture')""",
                (self.doc, 'guide-' + self.doc))
            conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,runtime_mode,
                execution_protocol,runtime_status,is_published,validation_result,compiled_dsl_json,
                input_schema_json,created_at) VALUES(%s,%s,'v1','workflow','tool_runtime_v1','ready',0,
                'pass',%s,%s,'fixture')""", (self.vid, self.sid, json.dumps(self.definition),
                    json.dumps({'fields': self.definition['nodes'][0]['config']['fields']})))
            # Real compiler establishes reference bindings, but deliberately
            # keep the saved draft unfrozen to reproduce the S6 hash mismatch.
            status, messages, _ = v2.compile_workflow_v2_for_version(conn,
                parent_skill={'skill_id': self.sid}, workflow_definition=self.definition,
                user_id=self.owner, is_admin=False, freeze_dependencies=True)
            self.assertEqual(status, 'pass', messages)

        # Only I/O boundaries are mocked. Routes, launch, compiler, scheduler,
        # freezing/revalidation, ledger, result validation and proof are real.
        for module in (tasks, streams, runtime):
            self.enterContext(patch.object(module, 'get_conn', side_effect=self.connection))
        self.enterContext(patch.object(tasks, '_build_skill_runtime_tools',
            return_value=([], {'search_skill_kb': lambda *a, **k: '{"results": []}'}, [])))
        self.model = self.enterContext(patch.object(tasks, '_call_llm_raw', side_effect=self.mock_answer))
        self.enterContext(patch('app.llm.registry_runtime.post_chat_completion_to_target',
            side_effect=AssertionError('real model forbidden')))
        app = FastAPI()
        for router in (skill_test.router, skills.router, skill_runs.router):
            app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            self.owner, 'member', 'fixture', 'fixture', 'standard')
        def db():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = db
        self.client = self.enterContext(TestClient(app, raise_server_exceptions=False))

    def mock_answer(self, system, prompt, **kwargs):
        self.assertTrue(get_settings().llm_mock_mode)
        self.assertEqual(kwargs['max_tokens'], 16384)
        material = json.loads(prompt.split('处方：', 1)[1].split('\n指南：', 1)[0])
        # Missing guideline evidence must yield manual review, never a clinical
        # positive. The real table result validator fills all missing checks.
        return json.dumps({'item_key': material['item_key'], 'checks_json': '[]'})

    def preview(self):
        response = self.client.post(f'/api/v1/skill-editor/{self.sid}/versions/{self.vid}/preview-stream',
            json={'inputs': self.inputs, 'input_files': [self.file]})
        self.assertEqual(response.status_code, 200, response.text)
        run_id = response.headers['X-Run-Id']
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
        self.assertEqual(row['status'], 'success', row['error_text'])
        self.assertEqual(row['run_purpose'], 'studio_eval')
        return row

    def frozen(self, conn):
        return v2.prepare_workflow_v2_run(conn, parent_skill_id=self.sid,
            workflow_definition=self.definition, user_id=self.owner, is_admin=False,
            skill_version_id=self.vid, version_is_published=False)[0]

    def publish(self):
        return self.client.post(f'/api/v1/skills/{self.sid}/publish', json={'version_id': self.vid})

    def test_preview_proof_publish_and_formal_table_start(self):
        before = self.publish()
        self.assertEqual(before.status_code, 422, before.text)
        self.assertIn('workflow_v2_proof_required', before.text)
        row = self.preview()
        with self.connection() as conn:
            definition = self.frozen(conn)
            marker = json.loads(row['inputs_json'])['_table_review']
            self.assertNotEqual(v2.workflow_v2_hashes(self.definition), marker['hashes'])
            self.assertEqual(v2.workflow_v2_hashes(definition), marker['hashes'])
            proof = json.loads(row['skill_version_snapshot_json'])['workflow_v2_proof']
            self.assertEqual(proof['resolved_model_snapshot'], marker['model_snapshot'])
            self.assertEqual(proof['test_scope'], 'full_workflow')
            matched = v2.match_workflow_v2_proof_runs(conn, skill_id=self.sid, version_id=self.vid,
                workflow_definition=definition, owner_user_id=self.owner)
            self.assertEqual(matched['matched_runs'], [row['run_id']])
            v2.assert_workflow_v2_publish_proof(conn, skill_id=self.sid, version_id=self.vid,
                workflow_definition=definition, owner_user_id=self.owner)
        published = self.publish()
        self.assertEqual(published.status_code, 200, published.text)
        response = self.client.post('/api/v1/skill-runs/table-review/start', json={
            'skill_id': self.sid, 'skill_version_id': self.vid, 'file_id': self.file,
            'mapping': self.mapping, 'material_hash': marker['material_hash']})
        self.assertEqual(response.status_code, 200, response.text)
        run_id = response.json()['data']['run_id']
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            with self.connection() as conn:
                formal = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            if formal['status'] not in ('queued', 'running'):
                break
            time.sleep(.05)
        self.assertEqual(formal['status'], 'success', formal['error_text'])
        self.assertEqual(formal['run_purpose'], 'production_review')
        self.assertEqual(json.loads(formal['inputs_json'])['_table_review']['hashes'], marker['hashes'])
        self.assertEqual(self.model.call_count, 4)
        for run in (row, formal):
            with self.connection() as conn:
                items = conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY item_index',
                    (run['run_id'],)).fetchall()
            self.assertEqual(len(items), 2)
            self.assertEqual({i['status'] for i in items}, {'success'})
            self.assertEqual({json.loads(i['result_json'])['result']['verdict'] for i in items}, {'需人工'})

    def test_definition_change_still_raises_freeze_drift(self):
        row = self.preview()
        marker = json.loads(row['inputs_json'])['_table_review']
        # Changing document scope preserves the table profile but changes the
        # execution definition. It must not be hidden by dependency rebuilding.
        changed = deepcopy(self.definition)
        body = changed['nodes'][2]['config']['body']
        body['nodes'][1]['config']['scope_refs'][0]['id'] = 'changed-document'
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s',
                (json.dumps(changed), self.vid))
            with self.assertRaises(NodeFailure) as exc:
                table.revalidate(conn, row, marker)
        self.assertEqual(exc.exception.code, 'workflow_table_freeze_drift')

    def test_unqualified_route_publish_is_422_business_error(self):
        for message in ('PPI精确27B路由缺失或不可用；请先确认路由', '27B当前配置缺少通过的能力健康记录'):
            with self.subTest(message=message), patch.object(table, 'resolve_model',
                side_effect=NodeFailure('workflow_table_model_unqualified', message)):
                response = self.publish()
            self.assertEqual(response.status_code, 422, response.text)
            self.assertIn('workflow_table_model_unqualified', response.text)
            self.assertIn(message, response.json()['detail'])
            self.assertIn('完整测试', response.json()['detail'])

    def test_proof_rejects_wrong_version_status_scope_owner_and_model(self):
        row = self.preview()
        with self.connection() as conn:
            definition = self.frozen(conn)
            snapshot = json.loads(row['skill_version_snapshot_json'])
            other_version, other_owner = uuid.uuid4().hex, uuid.uuid4().hex
            conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,created_at)
                VALUES(%s,%s,'v2','fixture')""", (other_version, self.sid))
            conn.execute("""INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                VALUES(%s,%s,'test-only','member','fixture','fixture')""", (other_owner, other_owner))
            cases = [('skill_version_id', other_version), ('status', 'failed'),
                     ('status', 'cancelled'), ('status', 'running'),
                     ('run_purpose', 'production_review'), ('user_id', other_owner),
                     ('skill_version_snapshot_json', json.dumps({**snapshot, 'workflow_v2_proof': {
                         **snapshot['workflow_v2_proof'], 'test_scope': 'target_node'}})),
                     ('skill_version_snapshot_json', json.dumps({**snapshot, 'workflow_v2_proof': {
                         **snapshot['workflow_v2_proof'], 'resolved_model_snapshot': {'mode': 'changed'}}}))]
            for field, value in cases:
                with self.subTest(field=field, value=value):
                    conn.execute(f'UPDATE general_runs SET {field}=%s WHERE run_id=%s', (value, row['run_id']))
                    with self.assertRaisesRegex(ValueError, 'workflow_v2_proof_required'):
                        v2.assert_workflow_v2_publish_proof(conn, skill_id=self.sid, version_id=self.vid,
                            workflow_definition=definition, owner_user_id=self.owner)
                    conn.execute(f'UPDATE general_runs SET {field}=%s WHERE run_id=%s', (row[field], row['run_id']))


if __name__ == '__main__':
    unittest.main()
