"""Published content -> saved draft -> real preview/host loop; isolated PG/mock."""
from tests.support import test_env  # noqa: F401

import json
import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1 import skills, skill_test
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.services import general_task_service as tasks, skill_run_service as streams
from tests.unit import test_record_skill_input as record_tests


class SavedRecordTrialJSON(unittest.TestCase):
    setUpClass = classmethod(record_tests.RecordSkillInputPG.setUpClass.__func__)
    tearDownClass = classmethod(record_tests.RecordSkillInputPG.tearDownClass.__func__)
    connection = record_tests.RecordSkillInputPG.connection
    client = record_tests.RecordSkillInputPG.client
    upload = record_tests.RecordSkillInputPG.upload
    encounter = record_tests.RecordSkillInputPG.encounter
    readable = record_tests.RecordSkillInputPG.readable
    install_original = record_tests.RecordSkillInputPG.install_original

    def setUp(self):
        record_tests.RecordSkillInputPG.setUp(self)
        self.enterContext(patch.dict(os.environ, {'FEATURE_SKILL_STUDIO': 'true', 'FEATURE_GENERAL_ENGINE': 'true', 'DEEP_AGENT_TOOL_RUNTIME_ENABLED': 'true', 'DEEP_AGENT_ENABLED': 'true'}))
        get_settings.cache_clear()
        self.addCleanup(get_settings.cache_clear)
        self.content = json.loads((Path(__file__).parents[1] / 'fixtures/s3_record_trial/published_content.json').read_text())
        root = self.enterContext(tempfile.TemporaryDirectory())
        Path(root, 'SKILL.md').write_text('离线合成病历核对：原文不足时明确需人工。')
        with self.connection() as conn:
            self.install_original(conn)
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))
            conn.execute('UPDATE skill_versions SET bundle_root_path=%s, input_schema_json=%s, '
                         'skill_config_json=%s WHERE skill_version_id=%s',
                         (root, json.dumps(self.content['input_schema']), json.dumps(self.content['skill_config']), self.svid))
        for module in (tasks, streams):
            self.enterContext(patch.object(module, 'get_conn', self.connection))
        self.enterContext(patch('app.llm.registry_runtime.post_chat_completion_to_target',
                               side_effect=AssertionError('real model forbidden')))
        app = FastAPI()
        for router in (skills.router, skill_test.router):
            app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.owner, 'admin', 'fixture', 'fixture', 'standard')
        def db():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = db
        self.http = self.enterContext(TestClient(app))

    def new_version(self):
        response = self.http.post(f'/api/v1/skills/{self.sid}/versions', json={
            **self.content, 'version_label': 'trial', 'logic_notes': '核对病历原文；缺口明确需人工。'})
        self.assertEqual(response.status_code, 200, response.text)
        version_id = response.json()['data']['version_id']
        with self.connection() as conn:
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,)).fetchone()
            old = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.svid,)).fetchone()
        self.assertEqual(version['execution_protocol'], 'tool_runtime_v1')
        self.assertEqual(json.loads(version['skill_config_json'])['record_reading_contract'], 'skill_loop_v1')
        self.assertNotIn('record_reading_contract', json.loads(old['skill_config_json']))
        return version_id

    def preview(self, version_id):
        return self.http.post(f'/api/v1/skill-editor/{self.sid}/versions/{version_id}/preview-stream',
            json={'inputs': {'encounter': {'encounter_id': self.eid, 'version_id': self.vid}}})

    def test_saved_draft_preview_reaches_first_tool_loop_for_both_json_shapes(self):
        for decoded in (False, True):
            with self.subTest(decoded=decoded):
                version_id = self.new_version()
                seen = []
                def mock_model(messages, tools, **kwargs):
                    seen.append(deepcopy(messages))
                    self.assertTrue(get_settings().llm_mock_mode)
                    self.assertTrue(any(t['function']['name'] == 'prepare_record_materials' for t in tools))
                    self.assertIn('prepared_materials', json.loads(messages[2]['content']))
                    report = dict(encounter_ref={'encounter_id': self.eid, 'version_id': self.vid},
                                  facts=[], issues=[], notes=[], ledger=[], gaps=[])
                    return {'content': json.dumps(report), 'tool_calls': []}
                original_fetch = skill_test.fetch_one
                def fetch(*args, **kwargs):
                    row = original_fetch(*args, **kwargs)
                    if decoded and row and row.get('skill_version_id') == version_id:
                        row = dict(row, skill_config_json=json.loads(row['skill_config_json']))
                    return row
                with patch.object(skill_test, 'fetch_one', side_effect=fetch), \
                     patch.object(tasks, '_call_llm_with_tools', side_effect=mock_model), \
                     patch('app.services.material_blocks.runtime.run_record_agent', side_effect=AssertionError('legacy path')):
                    response = self.preview(version_id)
                self.assertEqual(response.status_code, 200, response.text)
                run_id = response.headers['X-Run-Id']
                with self.connection() as conn:
                    row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                self.assertEqual(row['status'], 'success', row['error_text'])
                self.assertEqual(len(seen), 3)
                self.assertIn('[宿主病历读取提醒]', seen[1][-1]['content'])
                self.assertEqual(sum('[宿主病历读取提醒]' in str(message.get('content', ''))
                    for message in seen[1]), 1)
                self.assertEqual(row['run_purpose'], 'studio_eval')
                self.assertIn('material_model_delivery', row['agent_trace_json'])
                report = json.loads(row['output_object_json'])
                self.assertEqual(report['material_coverage']['original_read_count'], 0)
                self.assertEqual(row['completion_state'], 'incomplete')
                self.assertIn('未读取病历原文', row['output'])

    def test_runtime_exception_logs_error_traceback_and_run_id(self):
        version_id = self.new_version()
        with patch('app.services.material_blocks.skill_input.RecordSkillInput', side_effect=RuntimeError('prefetch-test-failure')), \
             patch.object(tasks, '_call_llm_with_tools') as model, \
             self.assertLogs(streams.logger, level='ERROR') as logs:
            response = self.preview(version_id)
        run_id = response.headers['X-Run-Id']
        model.assert_not_called()
        self.assertTrue(any(record.getMessage() == f'Streamed deep_agent execution failed for run_id={run_id}'
                            and record.exc_info for record in logs.records))
        self.assertIn('Traceback (most recent call last)', '\n'.join(logs.output))
        self.assertIn('prefetch-test-failure', '\n'.join(logs.output))
        with self.connection() as conn:
            row = conn.execute('SELECT status,error_stage FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
        self.assertEqual((row['status'], row['error_stage']), ('failed', 'execution'))


class JSONBoundaryTests(unittest.TestCase):
    def test_stored_and_decoded_containers_and_existing_fallbacks(self):
        from app.core.database import loads_json
        for value in ({'encounter': {'version_id': 'synthetic'}}, [{'key': 'encounter'}], {}, []):
            with self.subTest(value=value):
                self.assertIs(loads_json(value, None), value)
                self.assertEqual(loads_json(json.dumps(value), None), value)
        fallback = object()
        for value in (None, '', '{invalid'):
            self.assertIs(loads_json(value, fallback), fallback)
        for value in ('null', 'true', '123'):
            self.assertEqual(loads_json(value, fallback), json.loads(value))
        self.assertEqual(loads_json(b'{"key": 1}', None), {'key': 1})
        with self.assertRaises(TypeError):
            loads_json(object(), fallback)
