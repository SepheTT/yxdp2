"""Published table HTTP entry -> queued worker -> real V2 start/prepare.

Uses isolated PostgreSQL and synthetic files; only dependencies/models/child
execution are mocked. The request, launch policy, input transport, scheduler,
table preparation and persistence run for real.
"""
from tests.support import test_env  # noqa: F401

import hashlib
import json
import os
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1.skill_runs import router
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.services import general_task_service as tasks
from app.services import general_workflow_v2_executors as executors
from app.services import user_table_review
from app.services.general_workflow_v2_service import workflow_v2_hashes
from app.services.ppi_review_workflow import fixed_definition
from app.services.table_review_entry_service import preview
from tests.unit import test_patient_record_api as pg_fixture
from tests.unit.test_ppi_review_s1s2 import MAPPING, workbook


class PublishedTableStartTests(TestCase):
    setUpClass = classmethod(pg_fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(pg_fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = pg_fixture.PatientRecordApiTests.connection

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            'FEATURE_GENERAL_ENGINE': 'true', 'FEATURE_GENERAL_WORKFLOW_V2': 'true',
            'LLM_MOCK_MODE': 'true',
        }))
        get_settings.cache_clear()
        self.addCleanup(get_settings.cache_clear)
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.user = uuid.uuid4().hex
        self.sid = uuid.uuid4().hex
        self.vid = uuid.uuid4().hex
        self.fid = uuid.uuid4().hex
        self.path = Path(self.tmp.name) / 'table.csv'
        self.path.write_text('组,值\nx,1\nx,2\ny,3\n', encoding='utf-8')
        self.mapping = dict(sheet='CSV', header_rows=[1], data_start_row=2,
                            column_mapping={'组': 'A', '值': 'B'}, group_key_field='组',
                            mapping_version='user-table-coordinates/v1')
        self.enterContext(patch.object(tasks, 'get_conn', self.connection))
        self.enterContext(patch('app.services.general_workflow_v2_runtime.get_conn', self.connection))

    def install(self, graph):
        with self.connection() as conn:
            conn.execute("""INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                VALUES(%s,%s,'test','member','test','test')""", (self.user, self.user))
            conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,
                applicable_review_type,execution_profile,skill_scope,status,owner_user_id,
                visibility_scope,created_at,updated_at)
                VALUES(%s,'table',%s,'general','general','general_flexible','general',
                'published',%s,'user','test','test')""", (self.sid, self.sid, self.user))
            conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,
                runtime_mode,runtime_status,is_published,compiled_dsl_json,created_at)
                VALUES(%s,%s,'v1','workflow','ready',1,%s,'test')""",
                         (self.vid, self.sid, json.dumps(graph)))
            conn.execute("""INSERT INTO files(file_id,original_name,stored_path,storage_key,
                file_sha256,file_size_bytes,source_channel,owner_user_id,visibility_scope,created_at)
                VALUES(%s,%s,%s,%s,%s,%s,'library',%s,'user','test')""",
                         (self.fid, self.path.name, str(self.path), self.fid + '/' + self.path.name,
                          hashlib.sha256(self.path.read_bytes()).hexdigest(),
                          self.path.stat().st_size, self.user))

    def client(self):
        app = FastAPI()
        app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            self.user, 'member', 'test', 'test', 'standard')

        def db_conn():
            with self.connection() as conn:
                yield conn

        app.dependency_overrides[get_db] = db_conn
        return TestClient(app)

    def launch(self, graph, *, generic=True):
        self.install(graph)
        with self.connection() as conn:
            prepared = preview(conn, file_id=self.fid, mapping=self.mapping,
                               user_id=self.user, generic=generic)
        self.assertTrue(prepared['ready'])
        with patch.object(tasks._EXECUTOR, 'submit') as submit, self.client() as client:
            response = client.post('/api/v1/skill-runs/table-review/start', json={
                'skill_id': self.sid, 'skill_version_id': self.vid, 'file_id': self.fid,
                'mapping': self.mapping, 'material_hash': prepared['material_hash'],
            })
        self.assertEqual(response.status_code, 200, response.text)
        self.run_id = response.json()['data']['run_id']
        self.assertEqual(submit.call_count, 1)
        worker, run_id, payload, version = submit.call_args.args
        self.assertEqual(run_id, self.run_id)
        self.assertEqual(version['skill_version_id'], self.vid)
        queued = self.row()
        self.assertEqual(queued['status'], 'queued')
        frozen_inputs = json.loads(queued['inputs_json'])
        self.assertEqual(frozen_inputs['input_files'], [self.fid])
        self.assertEqual(frozen_inputs['options']['table_material_hash'], prepared['material_hash'])
        return worker, payload, version

    def row(self):
        with self.connection() as conn:
            return conn.execute('SELECT * FROM general_runs WHERE run_id=%s',
                                (self.run_id,)).fetchone()

    def run_user_table(self, *, child=False):
        reviewer = {'skill_id': self.sid, 'skill_version_id': self.vid} if child else None
        graph = user_table_review.definition('核对每组', reviewer=reviewer)
        worker, payload, version = self.launch(graph)
        manifest = {'skills': {'judge': dict(skill_id=self.sid, skill_version_id=self.vid,
                                             runtime_mode='default')}} if child else {}
        actual_prepare = user_table_review.prepare

        def fake_child(conn, **kw):
            rid = kw['run_id_override']
            output = '总体结论：合理\n逐项理由：合成审核完成'
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,
                input_text,status,parent_run_id,output,created_at)
                VALUES(%s,%s,%s,%s,%s,'success',%s,%s,'test')""",
                         (rid, self.sid, self.vid, self.user, kw['input_text'],
                          self.run_id, output))
            conn.commit()
            return dict(run_id=rid, status='success', output=output)

        with patch('app.services.general_workflow_v2_service.prepare_workflow_v2_run',
                   return_value=(graph, manifest, workflow_v2_hashes(graph))), \
             patch('app.services.general_workflow_v2_service.resolve_workflow_v2_model',
                   return_value=(None, {'used': False, 'mode': 'mock'})), \
             patch('app.services.general_workflow_service._accessible_frozen_child',
                   return_value=dict(skill_id=self.sid, skill_version_id=self.vid, runtime_mode='default')), \
             patch.object(tasks, 'run_skill_sync', side_effect=fake_child) as child_run, \
             patch.object(tasks, '_call_llm_raw', return_value=json.dumps({
                 'result_json': json.dumps({'findings': [dict(verdict='合理', reason='合成核对', basis=[])]})
             })) as model, \
             patch.object(user_table_review, 'prepare', wraps=actual_prepare) as prepare:
            worker(self.run_id, payload, version)
        row = self.row()
        self.assertEqual(row['status'], 'success', row['error_text'])
        self.assertEqual(prepare.call_count, 1)
        inputs = prepare.call_args.args[1]
        self.assertEqual(inputs['file'], self.fid)
        self.assertEqual(json.loads(inputs['mapping']), self.mapping)
        snapshot = json.loads(row['inputs_json'])
        self.assertEqual(snapshot['options']['_workflow_inputs'], inputs)
        self.assertEqual(snapshot['_table_review']['item_count'], 2)
        self.assertEqual(row['run_purpose'], 'production_review')
        self.assertEqual(child_run.call_count, 2 if child else 0)
        self.assertEqual(model.call_count, 0 if child else 2)

    def test_published_call_skill_table_formal_start(self):
        self.run_user_table(child=True)

    def test_published_llm_table_formal_start(self):
        self.run_user_table()

    def test_user_table_rejects_extra_file_or_case_before_queueing(self):
        self.install(user_table_review.definition('核对每组'))
        with patch.object(tasks._EXECUTOR, 'submit') as submit, self.client() as client:
            for extra, error in (
                ({'input_files': [self.fid, 'another-file']}, 'TABLE_REVIEW_SINGLE_FILE_REQUIRED'),
                ({'case_id': 'case'}, 'case_id_not_allowed'),
            ):
                with self.subTest(extra=extra):
                    response = client.post('/api/v1/skill-runs', json={
                        'skill_id': self.sid, 'skill_version_id': self.vid,
                        'general_input': {'file': self.fid, 'mapping': json.dumps(self.mapping)},
                        'input_files': [self.fid], **extra,
                    })
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertIn(error, response.text)
            submit.assert_not_called()

    def test_fixed_ppi_formal_start_still_passes_start_and_prepares(self):
        self.path = Path(self.tmp.name) / 'table.xlsx'
        workbook(self.path, (1, 1))
        self.mapping = dict(sheet='synthetic', header_rows=[1], data_start_row=2,
                            column_mapping=MAPPING)
        graph = fixed_definition(['synthetic-guideline'])
        worker, payload, version = self.launch(graph, generic=False)
        actual_prepare = executors.exec_table_prepare
        prepared = []

        def stop_after_prepare(ctx, node, resolver):
            result = actual_prepare(ctx, node, resolver)
            prepared.append(result)
            raise executors.NodeFailure('synthetic_stop_after_prepare')

        with patch('app.services.general_workflow_v2_service.prepare_workflow_v2_run',
                   return_value=(graph, {}, workflow_v2_hashes(graph))), \
             patch('app.services.table_review_service.resolve_model',
                   return_value=(None, {'mode': 'mock'})), \
             patch('app.services.table_review_service.source_snapshot', return_value=[]), \
             patch.dict(executors.NODE_EXECUTORS, {'table_prepare': stop_after_prepare}), \
             patch.object(tasks, '_call_llm_raw', side_effect=AssertionError('stop before model')):
            worker(self.run_id, payload, version)
        self.assertEqual(len(prepared), 1, self.row()['error_text'])
        snapshot = json.loads(self.row()['inputs_json'])
        self.assertEqual(snapshot['options']['_workflow_inputs']['file'], self.fid)
        self.assertEqual(snapshot['_table_review']['item_count'], 2)
        self.assertIn('synthetic_stop_after_prepare', self.row()['error_text'])
