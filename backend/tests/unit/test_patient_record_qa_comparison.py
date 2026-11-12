from tests.support import test_env  # noqa: F401
import json
import os
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from app.services import patient_record_models as models


class ComparisonRouteTests(unittest.TestCase):
    def test_unset_and_empty_keep_exact_qwen_route(self):
        from app.services import llm_registry_service as registry
        target = Mock(model_name='qwen3.8-27b', api_base='http://localhost/v1')
        for value in (None, ''):
            env = {} if value is None else {'PATIENT_RECORD_QA_COMPARISON_MODEL': value}
            with self.subTest(value=value), patch.dict(os.environ, env, clear=True), \
                 patch.object(models, 'ensure_patient_record_task_routes') as ensure, \
                 patch.object(registry, 'resolve_provider_for_exact_task_route', return_value=target) as exact:
                self.assertIs(models.resolve_model(object(), models.QA_TASKS[0]), target)
                ensure.assert_called_once()
                exact.assert_called_once()
                self.assertEqual(models.qa_model_choice(object()), {'model_name': 'qwen3.8-27b', 'comparison': False})

    def test_all_six_qa_tasks_use_enabled_exact_registry_name_without_route_writes(self):
        from app.services import llm_registry_service as registry
        row = {'model_id': 'deepseek-id', 'model_name': 'deepseek-v4-flash',
               'model_alias': 'deepseek-api', 'capabilities': '["chat"]',
               'api_base': 'https://example.org/v1'}
        target = Mock(model_name='deepseek-v4-flash', api_base=row['api_base'])
        with patch.dict(os.environ, {'PATIENT_RECORD_QA_COMPARISON_MODEL': 'deepseek-v4-flash'}), \
             patch.object(models, 'ensure_patient_record_task_routes') as ensure, \
             patch.object(models, 'fetch_all', return_value=[row]) as read, \
             patch.object(registry, '_resolved_from_row', return_value=target), \
             patch.object(registry, 'get_config_version', return_value=3), \
             patch.object(registry, 'upsert_task_route') as upsert:
            for task in models.QA_TASKS:
                self.assertIs(models.resolve_model(object(), task), target)
            self.assertEqual(read.call_count, 6)
            self.assertTrue(all('m.model_name=%s' in c.args[1] and "m.status='enabled'" in c.args[1]
                                and "p.status='enabled'" in c.args[1] for c in read.call_args_list))
            self.assertTrue(all(c.args[2] == ('deepseek-v4-flash',) for c in read.call_args_list))
            ensure.assert_not_called()
            upsert.assert_not_called()

    def test_non_qa_still_uses_qwen(self):
        from app.services import llm_registry_service as registry
        target = Mock(model_name='qwen3.8-27b', api_base='http://localhost/v1')
        with patch.dict(os.environ, {'PATIENT_RECORD_QA_COMPARISON_MODEL': 'deepseek-v4-flash'}), \
             patch.object(models, 'ensure_patient_record_task_routes') as ensure, \
             patch.object(registry, 'resolve_provider_for_exact_task_route', return_value=target), \
             patch.object(models, 'fetch_all') as comparison_read:
            for task in models.TASKS:
                if task not in models.QA_TASKS and task != models.SKILL_RUN_TASK:
                    self.assertIs(models.resolve_model(object(), task), target)
            self.assertEqual(ensure.call_count, len(models.TASKS) - 6 - 1)
            comparison_read.assert_not_called()

    def test_skill_run_ignores_comparison_and_does_not_provision_routes(self):
        from app.services import llm_registry_service as registry
        target = Mock(model_name='qwen3.8-27b', api_base='http://localhost/v1',
                      task_name=models.SKILL_RUN_TASK, capability='chat')
        with patch.dict(os.environ, {'PATIENT_RECORD_QA_COMPARISON_MODEL': 'deepseek-v4-flash'}), \
             patch.object(models, 'ensure_patient_record_task_routes') as ensure, \
             patch.object(registry, 'resolve_provider_for_exact_task_route', return_value=target), \
             patch.object(models, 'fetch_all', return_value=[{'model_id': 'qwen'}]) as route_read:
            self.assertIs(models.resolve_model(object(), models.SKILL_RUN_TASK), target)
            ensure.assert_not_called()
            self.assertEqual(route_read.call_args.args[2], (models.SKILL_RUN_TASK,))

    def test_invalid_values_fail_closed(self):
        for value in ('MiniMax-M2.7', 'minimax-anything', 'qwen3.6', 'deepseek-v4-flash ', 'other'):
            with self.subTest(value=value), patch.dict(os.environ, {'PATIENT_RECORD_QA_COMPARISON_MODEL': value}), \
                 patch.object(models, 'ensure_patient_record_task_routes') as ensure:
                with self.assertRaisesRegex(ValueError, 'PATIENT_RECORD_QA_COMPARISON_MODEL_INVALID'):
                    models.resolve_model(object(), models.QA_TASKS[0])
                ensure.assert_not_called()

    def test_missing_disabled_or_ambiguous_registry_target_fails(self):
        with patch.dict(os.environ, {'PATIENT_RECORD_QA_COMPARISON_MODEL': 'deepseek-v4-flash'}), \
             patch.object(models, 'fetch_all', return_value=[]):
            with self.assertRaisesRegex(ValueError, 'COMPARISON_MODEL_NOT_REGISTERED'):
                models.resolve_model(object(), models.QA_TASKS[0])
        row = {'model_name': 'deepseek-v4-flash', 'model_alias': 'deepseek',
               'api_base': 'http://localhost/v1', 'capabilities': '["chat"]'}
        with patch.dict(os.environ, {'PATIENT_RECORD_QA_COMPARISON_MODEL': 'deepseek-v4-flash'}), \
             patch.object(models, 'fetch_all', return_value=[row, row]):
            with self.assertRaisesRegex(ValueError, 'COMPARISON_MODEL_AMBIGUOUS'):
                models.resolve_model(object(), models.QA_TASKS[0])

    def test_forbidden_alias_and_endpoint_still_fail(self):
        from app.core.forbidden_models import ForbiddenModelError
        row = {'model_name': 'deepseek-v4-flash', 'model_alias': 'MiniMax-M2.7',
               'api_base': 'http://localhost/v1', 'capabilities': '["chat"]'}
        with patch.dict(os.environ, {'PATIENT_RECORD_QA_COMPARISON_MODEL': 'deepseek-v4-flash'}), \
             patch.object(models, 'fetch_all', return_value=[row]):
            with self.assertRaises(ForbiddenModelError):
                models.resolve_model(object(), models.QA_TASKS[0])
            row['model_alias'] = 'deepseek-api'
            row['api_base'] = 'https://api.minimax.io/v1'
            with self.assertRaises(ForbiddenModelError):
                models.resolve_model(object(), models.QA_TASKS[0])

    def test_meta_matches_selected_task(self):
        qwen = {'llm_mode': 'remote_exact', 'model_name': 'qwen3.8-27b'}
        deepseek = {'llm_mode': 'remote_exact', 'model_name': 'deepseek-v4-flash'}
        with patch.dict(os.environ, {'PATIENT_RECORD_QA_COMPARISON_MODEL': 'deepseek-v4-flash'}):
            models.validate_meta(deepseek, expected_model='deepseek-v4-flash', task=models.QA_TASKS[0])
            with self.assertRaisesRegex(ValueError, 'MODEL_MISMATCH'):
                models.validate_meta(qwen, expected_model='deepseek-v4-flash', task=models.QA_TASKS[0])
            models.validate_meta(qwen, expected_model='qwen3.8-27b', task=models.IDENTITY_TASK)
            with self.assertRaisesRegex(ValueError, 'MODEL_MISMATCH'):
                models.validate_meta(deepseek, expected_model='qwen3.8-27b', task=models.IDENTITY_TASK)

    def test_deepseek_shared_transport_does_not_add_thinking_flag(self):
        from app.llm.request_options import apply_llm_request_options
        payload = {'model': 'deepseek-v4-flash'}
        apply_llm_request_options(payload, model_name='deepseek-v4-flash',
                                  qwen36_thinking_mode='disabled', reasoning_split=True,
                                  legacy_enable_thinking=False)
        self.assertNotIn('enable_thinking', payload)
        self.assertNotIn('chat_template_kwargs', payload)


class ComparisonRecordTests(unittest.TestCase):
    def test_changed_switch_fails_before_connection_or_model_call(self):
        from app.services import patient_record_qa_model as qa_model
        with patch.dict(os.environ, {'PATIENT_RECORD_QA_COMPARISON_MODEL': 'deepseek-v4-flash'}), \
             patch('app.core.database.get_conn', side_effect=AssertionError('no database')):
            with self.assertRaisesRegex(RuntimeError, 'COMPARISON_CHANGED'):
                qa_model.call_once(models.QA_TASKS[0], {}, Mock(), 'version', {},
                                   max_tokens=100, timeout=1, expected_model='qwen3.8-27b')

    def test_accept_persists_model_in_context_state_and_initial_result(self):
        from app.services import patient_record_qa_store as store
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import SendMessageRequest
        conn = Mock()
        @contextmanager
        def connection():
            yield conn
        context = {'qa_run_id': 'run', 'version_id': 'version', 'revision': 1}
        version = {'version_id': 'version', 'source_kind': 'pdf', 'upload_sequence': 2, 'created_at': 'today'}
        request = SendMessageRequest(content='问题', client_message_id='client', patient_record_binding_revision=1)
        with patch.dict(os.environ, {'PATIENT_RECORD_QA_COMPARISON_MODEL': 'deepseek-v4-flash'}), \
             patch.object(store, 'get_conn', connection), patch.object(store.chat, 'session_owner'), \
             patch.object(store.chat, 'binding', return_value=({}, version)), patch.object(store.chat, 'start_context', return_value=(context, version, {})), \
             patch.object(store, 'fetch_one', return_value=None), patch.object(store, 'fetch_all', return_value=[]), \
             patch.object(store, 'execute') as write, \
             patch.object(store, 'qa_model_choice', return_value={'model_name':'deepseek-v4-flash','comparison':True}), \
             patch('app.services.chat_service.append_message', side_effect=[{'message_id': 'user'}, {'message_id': 'answer'}]) as append, \
             patch('app.services.patient_record_processing.processing_policy', return_value={}):
            _, created, accepted = store.accept('session', CurrentUser('u', 'member', 'U', 'test'), request)
        self.assertTrue(created)
        self.assertEqual(accepted[0]['model_name'], 'deepseek-v4-flash')
        self.assertTrue(accepted[1]['comparison'])
        writes = [(c.args[1], c.args[2]) for c in write.call_args_list]
        self.assertEqual(len(writes), 2)
        self.assertIn('context_json', writes[0][0])
        self.assertEqual(json.loads(writes[0][1][0])['model_name'], 'deepseek-v4-flash')
        self.assertTrue(json.loads(writes[1][1][0])['comparison'])
        self.assertTrue(append.call_args_list[1].kwargs['tool_result_json'].find('deepseek-v4-flash') >= 0)
        self.assertTrue(all('llm_task_routing' not in sql for sql, _ in writes))

    def test_recording_snapshot_contains_model_selection(self):
        import tempfile
        from app.services.patient_record_qa_replay import Recording
        with tempfile.TemporaryDirectory() as folder:
            recording = Recording(folder, {'qa_run_id': 'run', 'model_name': 'deepseek-v4-flash', 'comparison': True},
                                  {'question': '问题', 'focus': [], 'recent': [], 'model_name': 'deepseek-v4-flash', 'comparison': True})
            row = json.loads(recording.path.read_text().splitlines()[0])
        self.assertEqual(row['model_name'], 'deepseek-v4-flash')
        self.assertTrue(row['comparison'])


if __name__ == '__main__':
    unittest.main()
