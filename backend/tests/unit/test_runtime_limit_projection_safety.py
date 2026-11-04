"""Discardable telemetry cannot acquire submission or presentation authority."""
from tests.support import test_env  # noqa: F401
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import time
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app.services import runtime_limit_visibility as limits


class ProjectionFailureTests(unittest.TestCase):
    def test_guard_logs_only_code_and_exception_type(self):
        with patch.object(limits, 'build_visibility', side_effect=ValueError('PRIVATE_MATERIAL')), \
                self.assertLogs(limits.logger, level='WARNING') as captured:
            value = limits.safe_build_visibility(status='success')
        self.assertEqual(value, dict(runtime_limits_error=dict(
            code='runtime_limits_projection_failed', exception_type='ValueError')))
        self.assertNotIn('PRIVATE_MATERIAL', '\n'.join(captured.output))
        self.assertTrue(all(record.exc_info is None for record in captured.records))

    def test_list_summary_fallback_keeps_state_without_returning_pending_prose(self):
        original = dict(state='complete', pending=[dict(reason='PRIVATE_MATERIAL')], manual=[])
        with patch('app.services.check_result_completion.list_summary', side_effect=RuntimeError()):
            value = limits.safe_list_summary(original)
        self.assertEqual(value['state'], 'complete')
        self.assertEqual(value['pending'], [])
        self.assertEqual(original['pending'], [dict(reason='PRIVATE_MATERIAL')])
        self.assertNotIn('PRIVATE_MATERIAL', json.dumps(value))

    def test_unseen_saved_completion_shape_cannot_break_the_fallback_itself(self):
        row = dict(status='success', trace=dict(runtime_limits=dict(result_completion=dict(state=['old-shape']))))
        with patch('app.services.check_result_completion.for_saved_run', side_effect=ValueError()):
            self.assertIsNone(limits.safe_for_saved_run(row))
        self.assertEqual(row['status'], 'success')
        self.assertIn('runtime_limits_error', row)

    def test_saved_root_completion_is_not_hidden_by_an_inner_agent_view(self):
        saved = dict(state='incomplete', label='已保存的未完成状态')
        payload = dict(runtime_limits=dict(result_completion=saved))
        for raw_trace in (payload, json.dumps(payload)):
            with self.subTest(raw_type=type(raw_trace).__name__), \
                    patch.object(limits, 'build_visibility', side_effect=RuntimeError('PRIVATE_MATERIAL')):
                row = dict(status='success', trace=dict(steps=[dict(tool='kept')]), trace_json=raw_trace)
                completion = limits.safe_for_saved_run(row)
            self.assertEqual(completion['state'], saved['state'])
            self.assertEqual(completion['label'], saved['label'])
            self.assertEqual(row['runtime_limits_error']['exception_type'], 'RuntimeError')
            self.assertNotIn('PRIVATE_MATERIAL', json.dumps(completion))

    def test_general_task_detail_carries_saved_completion_through_projection_failure(self):
        from app.services.general_task_service import get_general_task
        from app.services.skill_run_router_service import _normalize_general_run_detail
        report = dict(schema_version='synthetic', text='合成已保存正文')
        for state in ('complete', 'incomplete', 'coverage_unknown'):
            for agent in (None, dict(steps=[dict(tool='kept')])):
                with self.subTest(state=state, agent=bool(agent)):
                    saved = dict(state=state, label='已保存状态')
                    row = dict(run_id='r', skill_id='s', status='success', created_at='2026-11-04',
                        output_object_json=json.dumps(report), trace_json=json.dumps(dict(
                            agent_trace=agent, runtime_limits=dict(result_completion=saved))))
                    before = deepcopy(row)
                    with patch('app.services.general_task_service.fetch_one', return_value=row), \
                            patch('app.services.general_task_service.list_general_run_events', return_value=[]), \
                            patch.object(limits, 'build_visibility', side_effect=RuntimeError('PRIVATE_MATERIAL')):
                        detail = get_general_task(MagicMock(), 'r')
                        normalized = _normalize_general_run_detail(detail, None)
                        completion = limits.safe_for_saved_run(detail, error_target=normalized)
                    self.assertEqual(detail['result_completion'], saved)
                    self.assertEqual(normalized['result_completion'], saved)
                    self.assertIn('runtime_limits_error', normalized)
                    self.assertEqual(completion['state'], state)
                    self.assertEqual(detail['output_object'], report)
                    self.assertEqual(detail['trace'], agent)
                    self.assertNotIn('trace_json', detail)
                    self.assertNotIn('PRIVATE_MATERIAL', json.dumps(detail))
                    self.assertEqual(row, before)

    def test_general_task_detail_survives_saved_metadata_reader_failure(self):
        from app.services.general_task_service import get_general_task
        from app.services.skill_run_router_service import _normalize_general_run_detail
        row = dict(run_id='r', skill_id='s', status='success', created_at='2026-11-04', output='保存的正文')
        with patch('app.services.general_task_service.fetch_one', return_value=row), \
                patch('app.services.general_task_service.list_general_run_events', return_value=[]), \
                patch.object(limits, '_existing_completion', side_effect=RuntimeError('PRIVATE_MATERIAL')):
            detail = get_general_task(MagicMock(), 'r')
        self.assertEqual(detail['output'], row['output'])
        self.assertEqual(detail['status'], 'success')
        self.assertNotIn('result_completion', detail)
        self.assertEqual(detail['runtime_limits_error']['exception_type'], 'RuntimeError')
        self.assertEqual(_normalize_general_run_detail(detail, None)['runtime_limits_error'],
            detail['runtime_limits_error'])
        self.assertNotIn('PRIVATE_MATERIAL', json.dumps(detail))

    def test_metadata_failure_remains_an_error_marker_never_an_unknown_limit_hit(self):
        with patch.object(limits, 'prefix_hit', side_effect=RuntimeError()):
            entries = limits.safe_prefix_hit(key='synthetic', original=2, delivered=1, maximum=1)
        value = limits.build_visibility(status='success', trace=dict(limit_hits=entries))
        self.assertEqual(value['hits'], [])
        self.assertEqual(value['runtime_limits_error']['exception_type'], 'RuntimeError')

    def test_budget_still_stops_for_the_original_cap_when_its_hit_builder_fails(self):
        from types import SimpleNamespace
        from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded
        budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=1))
        with patch.object(limits, 'hit', side_effect=RuntimeError()):
            with self.assertRaises(ToolLoopBudgetExceeded) as stopped:
                budget.admit(dict(messages=[dict(role='user', content='synthetic'*100)]))
        self.assertEqual(stopped.exception.reason, 'input_cap')
        self.assertIn('runtime_limits_error', budget.limit_hits[0])

    def test_skill_record_table_workflow_terminal_payload_survives_projection_failure(self):
        from app.services.trace_view_service import build_general_run_trace_payload
        for runtime in ('deep_agent', 'patient_record', 'structured_table', 'workflow_v2'):
            with self.subTest(runtime=runtime), patch.object(limits, 'build_visibility', side_effect=RuntimeError('private')):
                result = dict(output='合成已保存正文', output_object=dict(schema_version='synthetic'))
                before = deepcopy(result)
                trace = build_general_run_trace_payload(runtime_mode=runtime, result=result, status='success',
                    run_id='r', agent_trace=dict(steps=[dict(tool='kept')]), workflow_trace=dict(nodes=[]))
                self.assertEqual(result, before)
                self.assertEqual(trace['agent_trace']['steps'], [dict(tool='kept')])
                self.assertEqual(trace['workflow_trace'], dict(nodes=[]))
                self.assertNotIn('runtime_limits', trace)
                self.assertEqual(trace['runtime_limits_error']['exception_type'], 'RuntimeError')

    def test_output_save_boundary_survives_its_telemetry_failure(self):
        from app.services.general_task_service import _persisted_result_output
        for sealed in (False, True):
            result = dict(status='success', output='x'*32001,
                trace=dict(result_submission=dict(result_hash='saved')) if sealed else {})
            with self.subTest(sealed=sealed), patch.object(limits, 'persisted_output_delivery', side_effect=RuntimeError()):
                self.assertEqual(len(_persisted_result_output(result)), 32001 if sealed else 32000)
            self.assertEqual(result['status'], 'success')
            self.assertIn('runtime_limits_error', result)

    def test_batch_row_keeps_original_completion_and_display(self):
        from app.services import skill_result_view_service as views
        original = dict(display='已完成', result_completion=dict(state='complete'), view=dict(fields=['kept']))
        with patch.object(views, '_row_without_limits', return_value=deepcopy(original)), \
                patch.object(limits, 'build_visibility', side_effect=RuntimeError()):
            row = views._row({}, dict(run_id='r', status='success'), [], label='合成对象')
        self.assertEqual(row['display'], original['display'])
        self.assertEqual(row['result_completion'], original['result_completion'])
        self.assertEqual(row['view'], original['view'])
        self.assertIn('runtime_limits_error', row)

    def test_optional_completion_guard_does_not_swallow_the_primary_decision_seal_gate(self):
        from app.services import skill_result_view_service as views
        item = dict(status='success', encounter_id='e', version_id='v')
        child = dict(run_id='r', status='success', output_object_json=json.dumps(dict(
            decision=dict(completed=True), encounter_ref=dict(encounter_id='e', version_id='v'))))
        with patch.object(views, '_raw_row', return_value={}), \
                patch('app.services.common_result_exit_service.verify_submission', side_effect=ValueError('seal_failed')):
            with self.assertRaisesRegex(ValueError, 'seal_failed'):
                views._row_without_limits(item, child, [], label='合成对象')

    def test_record_batch_derive_failure_does_not_replace_its_original_status(self):
        from app.services import batch_check_service as batches
        original = dict(status='success', report_url='/synthetic', summary_notes=['kept'])
        with patch.object(batches, '_project_item', return_value=deepcopy(original)), \
                patch('app.services.check_result_completion.derive', side_effect=RuntimeError()):
            result = batches.project_item(dict(status='success'), dict(status='success'), {})
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['summary_notes'], ['kept'])
        self.assertIn('runtime_limits_error', result)

    def test_table_projection_rolls_back_partial_decoration_when_later_item_fails(self):
        projection = dict(status='success', items=[dict(status='success', result={},
            result_completion=dict(state='incomplete', label='原有状态')) for _ in range(2)])
        original = deepcopy(projection)
        with patch('app.services.check_result_completion.derive', side_effect=[
                dict(state='complete', manual_count=0), RuntimeError()]):
            result = limits.safe_table_projection(projection)
        self.assertEqual(projection, original)
        self.assertEqual(result['items'], original['items'])
        self.assertIn('runtime_limits_error', result)

    def test_author_arrangement_finishes_when_material_limit_annotation_throws(self):
        from app.services import author_result_service as author
        from backend.tests.unit.test_author_result_service import version, reply, check_items, item, ROW_BASIS
        result = dict(status='success', output_object=check_items(item('合成项', 'issue', '合成问题',
            [{**ROW_BASIS, 'value':'合成材料'*401}])))
        original = deepcopy(result['output_object'])
        with patch.object(author, '_material_limit_hits', side_effect=RuntimeError()):
            arranged = author.organize(version(), result, call_model=lambda *a: reply(dict(
                点评结论='不适宜处方', 存在问题='合成问题', 问题类别=['剂量'], 干预建议='', _sources={'存在问题':['P1']})))
        self.assertEqual(arranged['state'], 'done')
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object'], original)
        self.assertIn('runtime_limits_error', result)

    def test_ordinary_chat_projection_failure_still_publishes_answer_and_commits(self):
        from app.services import agent_runtime_chat_adapter as chat
        conn = MagicMock()
        turn = dict(turn_id='t', state='running', runtime_run_id='r', runtime_session_id='rs',
            chat_session_id='s', client_message_id='c', dispatch_context_json={})
        with patch.object(chat, 'get_conn', side_effect=lambda: nullcontext(conn)), \
                patch.object(chat, 'fetch_one', return_value=turn), patch.object(chat, 'execute'), \
                patch.object(chat, '_all_committed_messages', return_value=(1, [])), \
                patch.object(chat, '_qualified_default_agent_projection', return_value=(
                    dict(qualified_final_text='合成回答', seq=1), {}, None)), \
                patch.object(chat, '_reconcile_failed_host_run'), patch.object(chat, '_insert_message') as insert, \
                patch.object(limits, 'build_visibility', side_effect=RuntimeError()):
            result = chat.project_terminal_turn(turn_id='t', lookup=dict(terminal_outcome='succeeded'), node=MagicMock())
        self.assertEqual((result['status'], result['final_text']), ('success', '合成回答'))
        self.assertEqual(insert.call_count, 2)
        self.assertEqual(insert.call_args.kwargs['content'], '合成回答')
        conn.commit.assert_called_once()
        self.assertIn('runtime_limits_error', result['safe_result'])

    def test_answerability_public_answer_is_returned_when_visibility_throws(self):
        from app.services.document_grounded_chat_service import _attach_answerability_runtime_telemetry_to_public_answer
        answer = dict(answer_text='合成回答', answer_status='answered')
        with patch.object(limits, 'build_visibility', side_effect=RuntimeError()):
            result = _attach_answerability_runtime_telemetry_to_public_answer(answer,
                runtime_context=dict(mode='formal', limit_hits=[limits.hit('read_window_cap')]))
        self.assertEqual(result['answer_text'], answer['answer_text'])
        self.assertEqual(result['answer_status'], answer['answer_status'])
        self.assertIn('runtime_limits_error', result)

    def test_statistics_preserve_existing_completion_when_visibility_throws(self):
        from app.services.execution_budget_audit_service import normalized_limit_statistics
        row = dict(run_id='r', status='success', result_completion=dict(state='incomplete'))
        with patch.object(limits, 'build_visibility', side_effect=RuntimeError()):
            result = normalized_limit_statistics([row])
        self.assertEqual(row['result_completion']['state'], 'incomplete')
        self.assertNotIn('hit_run_count', result)
        self.assertIn('runtime_limits_error', result)

    def test_unknown_statistics_shape_omits_failed_counts_instead_of_claiming_zero_hits(self):
        from app.services import execution_budget_audit_service as audit
        with patch.object(audit, '_normalized_limit_statistics', side_effect=TypeError('PRIVATE_MATERIAL')):
            result = audit.normalized_limit_statistics([])
        self.assertEqual(result, dict(runtime_limits_error=dict(
            code='runtime_limits_statistics_failed', exception_type='TypeError')))

    def test_file_delivery_observer_failure_does_not_block_model_send_observers(self):
        from types import SimpleNamespace
        from app.services.tool_loop_budget import ToolLoopBudget
        budget, steps, observed = ToolLoopBudget(SimpleNamespace()), [], []
        budget.file_delivery_observer = lambda messages: limits.safe_observe_file_delivery(messages, steps, {})
        budget.input_observer = observed.append
        with patch.object(limits, 'observe_file_delivery', side_effect=RuntimeError()):
            budget.input_sent([dict(role='tool', content='{}')])
        self.assertEqual(len(observed), 1)
        self.assertIn('runtime_limits_error', steps[0])

    def test_owned_chat_tool_receipt_is_still_written_when_limit_projection_throws(self):
        from app.services import agent_default_tool_executor_service as executor
        now = datetime.now(timezone.utc)
        claimed = dict(invocation_id='inv', run_id='run', attempt_id='attempt', binding_attempt_id='attempt',
            host_attempt_id='attempt', state='running', lease_owner_id='worker', replay_policy='safe',
            tool_name='read_file', created_at=now, deadline_at=now+timedelta(seconds=60))
        with patch.object(executor, 'get_conn', side_effect=lambda: nullcontext(MagicMock())), \
                patch.object(executor, 'claim_agent_runtime_tool_job', return_value=claimed), \
                patch.object(executor, '_load_job', return_value=claimed), \
                patch.object(executor, 'get_tool_receipt', return_value=None), \
                patch.object(executor.source_lifecycle, 'protected', return_value=False), \
                patch.object(executor, 'fetch_one'), patch.object(executor, 'execute'), \
                patch.object(executor, '_suspend_job_and_block_host'), \
                patch.object(executor, 'write_tool_receipt', return_value=dict(receipt_id='receipt')) as write, \
                patch.object(limits, 'build_visibility', side_effect=RuntimeError()):
            executor.execute_agent_runtime_tool_job_sync('inv', worker_id='worker', now=now,
                dispatcher=lambda _: (dict(ok=True, content='合成工具结果'), None))
        write.assert_called_once()
        self.assertTrue(write.call_args.kwargs['result']['ok'])
        self.assertEqual(write.call_args.kwargs['result']['content'], '合成工具结果')
        self.assertIn('runtime_limits_error', write.call_args.kwargs['result'])


class SourceQaSubmissionPG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.support.pg_temp_schema import set_up_temp_pg_schema
        set_up_temp_pg_schema(cls, prefix='limit_projection')

    @classmethod
    def tearDownClass(cls):
        from tests.support.pg_temp_schema import tear_down_temp_pg_schema
        tear_down_temp_pg_schema(cls)

    def test_visibility_or_completion_failure_still_commits_source_qa_answer_including_v1(self):
        from app.core.database import get_conn, execute, fetch_one, fetch_all, utc_now_iso
        from app.services import source_qa_service as qa
        from app.services import check_result_completion as completion
        from app.services.source_qa_contract import freeze, digest, validate_frozen, LEGACY_VERSION
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                session, runtime_session, turn, user_message, token = [str(uuid4()) for _ in range(5)]
                frozen = freeze(question='合成问题', actor='synthetic', session_id=session, context={}, history=[], scope={})
                if legacy:
                    frozen = {k:v for k,v in frozen.items() if not k.endswith('_policy')
                        and not k.startswith('whole_document_') and k not in {'hash', 'ranking_execution', 'scoring_execution'}}
                    frozen['version'] = LEGACY_VERSION
                    frozen['hash'] = digest(frozen)
                validate_frozen(frozen)
                context = dict(source_qa=frozen, runtime_run_id=str(uuid4()), source_qa_execution=dict(
                    token=token, deadline_epoch=time.time()+360, sources={}, traces=[dict(package_source={})]))
                with get_conn() as conn:
                    execute(conn, "INSERT INTO chat_sessions(session_id,user_id,runtime_kind,created_at,updated_at) VALUES(%s,'synthetic','pi_v1',%s,%s)",
                        (session, utc_now_iso(), utc_now_iso()))
                    execute(conn, """INSERT INTO agent_session_bindings(session_id,request_id,subject_user_id,
                        department_id,resource_kind,resource_id,runtime_profile,state)
                        VALUES(%s,%s,'synthetic','synthetic','chat_session',%s,'default_agent_v1','active')""",
                        (runtime_session, str(uuid4()), session))
                    execute(conn, "INSERT INTO chat_messages(message_id,session_id,seq,role,content,created_at) VALUES(%s,%s,0,'user','合成问题',%s)",
                        (user_message, session, utc_now_iso()))
                    execute(conn, """INSERT INTO chat_agent_turns(turn_id,chat_session_id,client_message_id,message_hash,
                        user_message_id,runtime_session_id,state,dispatch_context_json) VALUES(%s,%s,%s,%s,%s,%s,'running',%s::jsonb)""",
                        (turn, session, str(uuid4()), 'a'*64, user_message, runtime_session, json.dumps(context)))
                    conn.commit()
                target, name = (completion, 'derive') if legacy else (limits, 'source_qa_visibility')
                with patch.object(target, name, side_effect=ValueError('PRIVATE_MATERIAL')):
                    qa.finish(turn, token, dict(body='合成回答', completeness='insufficient', source_ids=[]))
                with get_conn() as conn:
                    saved = fetch_one(conn, 'SELECT state,error_code,dispatch_context_json FROM chat_agent_turns WHERE turn_id=%s', (turn,))
                    messages = fetch_all(conn, "SELECT message_type,content,tool_result_json FROM chat_messages WHERE session_id=%s AND role='assistant' ORDER BY seq", (session,))
                self.assertEqual((saved['state'], saved['error_code']), ('terminal', None))
                self.assertEqual(len(messages), 2)
                self.assertTrue(messages[-1]['content'].endswith('合成回答'))
                result = saved['dispatch_context_json']['source_qa_execution']['result']
                self.assertEqual(result['status'], 'success')
                self.assertEqual(result['runtime_limits_error']['exception_type'], 'ValueError')
                self.assertEqual(set(result['runtime_limits_error']), {'code', 'exception_type'})
                self.assertNotIn('PRIVATE_MATERIAL', json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    unittest.main()
