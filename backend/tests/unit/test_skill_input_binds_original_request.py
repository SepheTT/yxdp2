from contextlib import nullcontext
import hashlib
import unittest
from unittest.mock import patch

from app.services.chat_content_work_context_service import ContentWorkContextError, resolve_content_source
from app.services.tool_runtime.orchestration_tools import _SkillResolution, build_orchestration_tool_catalog
from backend.tests.unit.test_tool_runtime_orchestration_tools import _dispatch_ctx, _run_ctx, V3_TEXT_LAUNCH_CONTRACT

ORIGINAL = ' \n' + '合成病程及完整医嘱；' * 1600 + '\n点评PPI\n '

class FrozenRequestInputTests(unittest.TestCase):
    def resolve(self, original=ORIGINAL, model='点评PPI', **kwargs):
        return resolve_content_source(object(), context={'original_request': original}, content_source={'kind': 'request'}, input_text=model, session_id='s', user_id='u', role='member', launch_contract=None, **kwargs)

    def test_short_model_summary_is_replaced_without_whitespace_loss(self):
        result = self.resolve()
        self.assertEqual(result['input_text'], ORIGINAL)
        audit = result['persisted_context']
        self.assertEqual(audit['input_source'], 'host_frozen_request')
        self.assertEqual(audit['input_text_chars'], len(ORIGINAL))
        self.assertEqual(audit['input_text_sha256'], hashlib.sha256(ORIGINAL.encode()).hexdigest())
        self.assertTrue(audit['model_input_text_mismatch'])
        self.assertEqual(result['runtime_file_ids_mode'], 'existing')

    def test_exact_model_input_is_still_host_bound(self):
        self.assertFalse(self.resolve(model=ORIGINAL)['persisted_context']['model_input_text_mismatch'])

    def test_limit_checks_original_and_never_truncates(self):
        self.assertEqual(self.resolve(original='病' * 24000)['input_text'], '病' * 24000)
        with self.assertRaises(ContentWorkContextError) as raised:
            self.resolve(original='病' * 24001)
        self.assertEqual(raised.exception.code, 'content_source_too_large')
        self.assertIn('24000', str(raised.exception))

    def test_missing_snapshot_never_falls_back_to_model(self):
        for original in (None, '', '  '):
            with self.subTest(original=original), self.assertRaises(ContentWorkContextError) as raised:
                self.resolve(original=original)
            self.assertEqual(raised.exception.code, 'content_source_missing')

    def dispatch(self, audit, model='点评PPI', files=None):
        row = {'skill_id': 'ppi', 'skill_name': '合成能力', 'version': {'skill_version_id': 'v1', 'runtime_mode': 'default', 'launch_contract_json': V3_TEXT_LAUNCH_CONTRACT}}
        ctx = _dispatch_ctx(host_conn=object())
        if files:
            audit = {**audit, 'runtime_file_ids': files}
        with patch('app.services.tool_runtime.orchestration_tools._resolve_skill_by_id_result', return_value=_SkillResolution(row=row)), patch('app.services.tool_runtime.orchestration_tools.get_conn', return_value=nullcontext(object())), patch('app.services.tool_runtime.orchestration_tools.fetch_one', return_value={'status': 'success'}), patch('app.services.general_task_service.run_skill_sync', return_value={'run_id': 'child', 'output': 'ok', 'artifacts': [], 'warnings': []}) as run, patch('app.services.chat_inline_artifact_service.build_skill_tool_result', return_value={'output': 'ok'}):
            result = build_orchestration_tool_catalog()['run_skill'].build_executor(_run_ctx(audit_source_context=audit), ctx)({'skill_id': 'ppi', 'input_text': model, 'content_source': {'kind': 'request'}})
        return result, run, ctx

    def test_normal_dispatch_binds_server_execution_request_and_preserves_files(self):
        result, run, _ = self.dispatch({'execution_request': ORIGINAL}, files=['file-1'])
        self.assertTrue(result.payload['ok'])
        self.assertEqual(run.call_args.kwargs['input_text'], ORIGINAL)
        self.assertEqual(run.call_args.kwargs['runtime_file_ids'], ['file-1'])
        self.assertEqual(run.call_args.kwargs['options_override']['content_work_context']['input_source'], 'host_frozen_request')

    def test_selection_continuation_binds_restored_request_instead_of_confirmation(self):
        result, run, _ = self.dispatch({'execution_request': ORIGINAL, 'current_user_message': '选择能力', 'selection_source_turn_id': 'origin-turn', 'selected_content_source': {'kind': 'request'}, 'content_work_context': {'original_request': ORIGINAL, 'origin_turn_id': 'origin-turn'}})
        self.assertTrue(result.payload['ok'])
        self.assertEqual(run.call_args.kwargs['input_text'], ORIGINAL)

    def test_selection_acceptance_restores_snapshot_before_dispatch(self):
        import json
        from app.services import agent_runtime_chat_adapter as adapter
        persisted = {}
        def fetch(_conn, query, params):
            if 'FROM chat_sessions' in query:
                return {'runtime_kind': 'pi_v1', 'runtime_lifecycle_state': 'open', 'message_count': 2}
            if 'INSERT INTO chat_agent_turns' in query:
                persisted.update(json.loads(params[4]))
                return {'turn_id': params[0]}
            return None
        with patch.object(adapter, 'fetch_one', side_effect=fetch), patch.object(adapter, 'replay_accepted_turn', return_value=None), patch.object(adapter, '_resolve_selection_origin', return_value={'origin_context': {'execution_request': ORIGINAL, 'content_work_context': {'original_request': ORIGINAL}}, 'content_source': {'kind': 'request'}}), patch.object(adapter, '_insert_message', return_value={'seq': 3, 'created_at': '2026-10-11T00:00:00Z'}), patch.object(adapter, 'execute'):
            adapter.accept_turn(object(), chat_session_id='s', runtime_session_id='r', client_message_id='selection-test', content='使用能力', dispatch_context={'execution_request': '使用能力', 'current_user_message': '使用能力', 'content_work_context': {'original_request': '使用能力'}}, selection_source_turn_id='origin-turn', selection_skill_id='ppi', selection_skill_version_id='v1')
        self.assertEqual(persisted['execution_request'], ORIGINAL)
        result, run, _ = self.dispatch(persisted)
        self.assertTrue(result.payload['ok'])
        self.assertEqual(run.call_args.kwargs['input_text'], ORIGINAL)

    def test_dispatch_over_limit_does_not_reserve_or_start_child(self):
        result, run, ctx = self.dispatch({'execution_request': '病' * 24001})
        self.assertEqual(result.payload['code'], 'content_source_too_large')
        run.assert_not_called()
        self.assertEqual(ctx.orchestration_state.child_runs_started, 0)

    def test_previous_answer_does_not_use_original_as_instruction(self):
        result = resolve_content_source(object(), context={'schema_version': 1, 'original_request': ORIGINAL, 'previous_answer': {'message_id': 'm', 'source_text': '素材', 'source_citations': []}}, content_source={'kind': 'previous_answer'}, input_text='整理回答', session_id='s', user_id='u', role='member', launch_contract=None)
        self.assertIn('整理回答', result['input_text'])
        self.assertIn('素材', result['input_text'])
        self.assertNotIn(ORIGINAL, result['input_text'])
        self.assertEqual(result['runtime_file_ids_mode'], 'empty')
