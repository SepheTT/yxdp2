"""Synthetic boundary cases; retain the repository's PG/network test isolation."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.runtime_limit_visibility import build_visibility, hit, observe_file_delivery
from app.services.check_result_completion import for_saved_run, list_summary
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.sandbox_backend_adapter import SandboxSession, command_output_payload, read_file_window
from app.services.general_workflow_v2_executors import _extract_one_document
from app.services.record_per_object_fanout import dispatch_object_waves
from app.services.workflow_item_dispatch import ItemTask
from app.services.trace_view_service import build_general_run_trace_payload
from app.services.runtime_limits import derive_budget, record_text_budget


class MemorySession(SandboxSession):
    def __init__(self, stdout='', stderr='', *, offload=True):
        self._last_raw_stdout, self._last_raw_stderr = stdout, stderr
        self.files, self.offload = {}, offload

    def _do_offload(self, content, path):
        if self.offload:
            self.files[path] = content
        return self.offload

    def read_text_file(self, path, max_chars=12000, offset=0):
        self._last_text_file_read = dict(path=path,offset=offset,max_chars=max_chars,total_chars=len(self.files[path]))
        return True, self.files[path][offset:offset + max_chars]


class VisibilityTests(unittest.TestCase):
    def test_saved_incomplete_hit_overrides_complete_summary_with_or_without_version(self):
        report = dict(encounter_ref=dict(encounter_id='synthetic',version_id='v'),facts=[],issues=[],
            ledger=[],ledger_status='not_applicable',gaps=[],analysis_completion='completed',
            material_coverage=dict(ledger_mode='not_applicable',question_scoped=True,
                expected_count=12,delivered_count=0,pending_count=12,stop_reason='findings_complete'))
        for delivered in (0,12):
            current = {**report,'material_coverage':{**report['material_coverage'],
                'delivered_count':delivered,'pending_count':12-delivered}}
            baseline = 'coverage_unknown' if delivered == 0 else 'complete'
            for envelope in ({},dict(visibility_version=1)):
                for entry, expected in ((hit('time_cap',effect='incomplete'),'incomplete'),
                        (hit('time_cap',effect='incomplete',enforced=False),baseline),
                        (hit('time_cap',effect='continued'),baseline),
                        (hit('time_cap',effect='incomplete',phase='organize'),baseline)):
                    trace = dict(runtime_limits={**envelope,
                        'result_completion':dict(state='complete'),'hits':[entry]})
                    with self.subTest(delivered=delivered,envelope=envelope,entry=entry):
                        before = deepcopy((current,trace))
                        c = for_saved_run(dict(status='success',output_object=current,trace=trace))
                        self.assertEqual(c['state'],expected)
                        if expected == 'incomplete':
                            self.assertFalse(c['can_claim_clear'])
                            self.assertEqual(c['runtime_limits']['hits'][0]['effect'],'incomplete')
                        self.assertEqual((current,trace),before)

    def test_required_subset_does_not_rewrite_enumerated_counts_or_hide_model_gaps(self):
        from app.services.check_result_completion import QUESTION_SCOPE_NOTE, derive, required_material_coverage
        report = dict(encounter_ref=dict(encounter_id='synthetic',version_id='v'),facts=[],issues=[],
            ledger_status='not_applicable',ledger=[],gaps=[],material_coverage=dict(
                expected_count=12,delivered_count=2,pending_count=10,question_scoped=True,
                ledger_mode='not_applicable',required_expected_count=2,required_delivered_count=2,
                required_pending_count=0,required_expected_complete=True))
        before = deepcopy(report)
        self.assertEqual(derive(report,status='success')['state'],'complete')
        self.assertEqual(build_visibility(report=report,status='success')['message'],'')
        self.assertEqual(report,before)
        report['gaps'] = [dict(code='coverage_incomplete',detail_origin='model',detail='合成未检查范围')]
        # The model's own "still missing" is not hidden: it waits for a person, it does not make the run unfinished.
        c = derive(report,status='success')
        self.assertEqual((c['state'],c['pending']),('complete',[]))
        self.assertEqual([(m['label'],m['reason']) for m in c['manual']],[('还缺','合成未检查范围（需要补充材料后核对）')])
        self.assertEqual(build_visibility(report=report,status='success')['message'],'')
        report['gaps'] = []
        report['material_coverage']['required_delivered_count'] = 1
        report['material_coverage']['required_pending_count'] = 1
        self.assertEqual(derive(report,status='success')['state'],'coverage_unknown')
        self.assertEqual(build_visibility(report=report,status='success')['message'], QUESTION_SCOPE_NOTE)
        coverage = required_material_coverage(report)
        self.assertEqual((coverage['expected_count'], coverage['delivered_count']), (2, 1))
        report['material_coverage']['required_expected_count'] = 'unknown'
        self.assertEqual(derive(report,status='success')['state'],'coverage_unknown')
        report['ledger_status'] = 'partial'
        report['material_coverage'].update(ledger_mode='medication_entries',question_scoped=False)
        self.assertEqual(derive(report,status='success')['state'],'incomplete')

    def test_three_historical_runs_match_saved_detail_and_list_projection(self):
        cases=json.loads((Path(__file__).parents[1]/'fixtures/runtime_limit_history.json').read_text())
        for case in cases:
            with self.subTest(run_id=case['run_id']):
                original=deepcopy(case)
                c=for_saved_run(case)
                self.assertEqual(c['state'],'incomplete')
                visibility=c['runtime_limits']
                self.assertEqual(visibility['message'],case['expected_message'])
                self.assertEqual(list_summary(c)['limit_message'],case['expected_message'])
                if case['run_id'].startswith('0459'):
                    self.assertEqual(visibility['hits'],[])  # a coverage gap is not a fabricated limit
                else:
                    entry,=visibility['hits']
                    self.assertEqual((entry['code'],entry['effective_value'],entry['source']),('model_attempt_cap',60,'unknown'))
                self.assertEqual(case,original)

    def test_question_model_gap_and_zero_delivery_override_findings_complete(self):
        report = dict(encounter_ref='synthetic', ledger=[], ledger_status='not_applicable',
            analysis_completion='completed', gaps=[dict(code='coverage_incomplete',detail_origin='model',
                detail='合成要求的后两项尚未检查',citation_eligible=False)], material_coverage=dict(
                expected_count=12,delivered_count=0,pending_count=12,expected_complete=True,
                ledger_mode='not_applicable',question_scoped=True,stop_reason='findings_complete'))
        before=deepcopy(report)
        visibility=build_visibility(report=report,status='success')
        c=visibility['result_completion']
        self.assertEqual(c['state'],'incomplete')
        self.assertTrue(any('后两项' in p['reason'] for p in c['pending']))
        self.assertTrue(any('按问题读取' in p['reason'] for p in c['pending']))
        self.assertFalse(c['can_claim_clear'])
        self.assertEqual(report,before)

    def test_actual_60_is_read_from_budget_receipt_not_current_default(self):
        report=dict(encounter_ref='synthetic',ledger_status='not_applicable',gaps=[],
            material_coverage=dict(ledger_mode='not_applicable',expected_count=12,delivered_count=4))
        trace=dict(steps=[dict(step='record_loop_budget',max_attempts=60,
            limit_sources=dict(max_attempts=dict(source='platform_default'))),
            dict(tool='tool_loop_finalize',reason='model_attempt_cap')])
        visibility=build_visibility(report=report,status='success',trace=trace,frozen=dict(max_attempts=999))
        entry,=visibility['hits']
        self.assertEqual((entry['effective_value'],entry['source']),(60,'platform_default'))
        for text in ('60次','平台规则','8条材料','缩小范围'):
            self.assertIn(text,visibility['message'])

    def test_recovered_length_alias_does_not_create_a_second_incomplete_hit(self):
        report=dict(schema_version='check_items/v1',table_ref='synthetic',items=[dict(object_id='o',check_id='c')],
            completion=dict(expected_pairs=1,status='complete',host_missing_pairs=0))
        trace=dict(steps=[dict(tool='table_output_truncated'),dict(limit_hits=[hit('output_cap',effect='continued')])])
        visibility=build_visibility(report=report,status='success',trace=trace)
        self.assertEqual(len(visibility['hits']),1)
        self.assertEqual(visibility['result_completion']['state'],'complete')

    def test_organizer_limit_does_not_downgrade_completed_execution(self):
        report=dict(schema_version='check_items/v1',table_ref='synthetic',items=[dict(object_id='o',check_id='c')],
            completion=dict(expected_pairs=1,status='complete',host_missing_pairs=0))
        visibility=build_visibility(report=report,status='success',trace=dict(limit_hits=[
            hit('output_cap',phase='organize',effect='incomplete')]))
        self.assertEqual(visibility['result_completion']['state'],'complete')
        self.assertEqual(visibility['organization_completion'],'incomplete')
        self.assertIn('整理',visibility['message'])

    def test_statistics_deduplicate_run_owner_and_root_task(self):
        from app.services.execution_budget_audit_service import normalized_limit_statistics
        entry=hit('time_cap',owner=dict(run_id='child'),effect='incomplete')
        rows=[dict(run_id=rid,parent_run_id=parent,status='success',runtime_mode='deep_agent',
            trace_json=json.dumps(dict(limit_hits=[entry,deepcopy(entry)]))) for rid,parent in [('root',None),('child','root')]]
        stats=normalized_limit_statistics(rows)
        self.assertEqual(stats['hit_run_count'],1)
        self.assertEqual(stats['root_task_hit_count'],1)
        self.assertEqual(stats['groups'][0]['run_count'],1)

    def test_source_qa_explicit_cap_uses_frozen_value_and_unknown_timeout_stays_unknown(self):
        from app.services.runtime_limit_visibility import source_qa_visibility
        from app.services.source_qa_contract import freeze
        frozen=freeze(question='合成问题',actor='u',session_id='s',context={},history=[],scope={})
        state=dict(calls=frozen['max_calls'])
        limited=source_qa_visibility(frozen,state,dict(status='failed',error='source_qa_call_limit'),turn_id='t')
        entry,=limited['hits']
        self.assertEqual((entry['effective_value'],entry['used'],entry['source']),(frozen['max_calls'],frozen['max_calls'],'frozen'))
        unknown=source_qa_visibility(frozen,state,dict(status='failed',error='TimeoutError'),turn_id='t')
        self.assertEqual(unknown['hits'],[])

    def test_unsealed_output_save_boundary_is_visible_but_sealed_outputs_remain_full(self):
        from app.services.general_task_service import _persisted_result_output
        output='字'*32000+'尾'
        result=dict(output=output)
        trace=build_general_run_trace_payload(runtime_mode='deep_agent', result=result, status='success')
        self.assertEqual(len(_persisted_result_output(result)), 32000)
        entry,=trace['runtime_limits']['hits']
        self.assertEqual((entry['phase'],entry['unfinished'][0]['remaining']), ('persist',1))
        self.assertEqual(trace['runtime_limits']['result_completion']['state'], 'incomplete')
        for override in (dict(patient_record_report_active=True),dict(trace=dict(result_submission={'sealed':True}))):
            sealed=dict(result,**override)
            self.assertEqual(_persisted_result_output(sealed),output)
            trace=build_general_run_trace_payload(runtime_mode='deep_agent', result=sealed, status='success')
            self.assertEqual(trace['runtime_limits']['hits'],[])
        self.assertEqual(result,dict(output=output))

    def test_qa_model_complete_alone_cannot_certify_host_coverage(self):
        from app.services.runtime_limit_visibility import source_qa_visibility
        visibility=source_qa_visibility({}, {}, dict(status='success',completeness='complete'), turn_id='t')
        self.assertEqual(visibility['result_completion']['state'], 'coverage_unknown')
        self.assertFalse(visibility['result_completion']['can_claim_clear'])

    def test_workflow_string_preserves_length_metadata_through_copy(self):
        from app.services.general_workflow_v2_executors import ObservedLlmText
        value=ObservedLlmText('合成残缺输出',response=dict(choices=[dict(finish_reason='length')],
            usage=dict(completion_tokens=100)),requested_output=1024)
        copied=deepcopy(value)
        self.assertEqual(str(copied),'合成残缺输出')
        self.assertEqual(copied.limit_hits[0]['used'],100)
        self.assertIsNone(copied.limit_hits[0]['effective_value'])
        visibility=build_visibility(status='success',trace=dict(workflow_trace=dict(nodes=[
            dict(node_id='n',status='success',limit_hits=copied.limit_hits)])))
        self.assertEqual(visibility['result_completion']['state'],'incomplete')

    def test_independent_lifecycle_statistics_keep_report_failure_separate_from_parent(self):
        from datetime import datetime,timezone
        from app.services.execution_budget_audit_service import additional_limit_rows,normalized_limit_statistics
        chat=build_visibility(status='failed',trace=dict(limit_hits=[hit('model_attempt_cap',effect='incomplete')]))
        qa=build_visibility(status='failed')
        report=build_visibility(status='success',trace=dict(limit_hits=[hit('time_cap',phase='organize',effect='incomplete')]))
        with patch('app.services.execution_budget_audit_service.fetch_all',side_effect=[[
                dict(run_id='chat',runtime_mode='ordinary_chat',status='failed',visibility=chat),
                dict(run_id='qa',runtime_mode='source_qa',status='failed',visibility=qa)],
                [dict(parent_run_id='parent',started_at='synthetic',status='failed',visibility=report)]]):
            rows=additional_limit_rows(None,since=datetime.now(timezone.utc))
        stats=normalized_limit_statistics(rows)
        self.assertEqual(stats['hit_run_count'],2)
        self.assertEqual(stats['incomplete_run_count'],3)  # includes no-hit QA failures
        self.assertEqual(stats['root_task_hit_count'],2)
        self.assertEqual({g['path'] for g in stats['groups']},{'ordinary_chat','batch_report'})
        self.assertFalse(any(r['run_id']=='parent' for r in rows))

    def test_qa_history_and_read_but_not_model_visible_scope_are_not_silent(self):
        from app.services.runtime_limit_visibility import source_qa_visibility
        from app.services.source_qa_contract import freeze
        frozen=freeze(question='合成问题',actor='u',session_id='s',context={},history=[],scope={})
        # Synthetic saved metadata; normal QA freezing is owned by the other session.
        frozen['history_delivery']=dict(omitted_messages=3,selected_original_chars=2001,selected_delivered_chars=2000,
                max_messages=4,max_chars=2000)
        visibility=source_qa_visibility(frozen,dict(traces=[dict(model_sources_omitted=['S2'],model_reading_scope_omitted='capacity')]),
            dict(status='success',completeness='answered'),turn_id='t')
        self.assertEqual({e['limit_key'] for e in visibility['hits']},{'source_qa.history','source_qa.model_visible'})
        self.assertEqual(visibility['result_completion']['state'],'coverage_unknown')
        self.assertIn('历史消息有省略',visibility['message'])
        self.assertNotIn('S2',str(visibility['result_completion']))

    def test_same_fact_in_steps_and_terminal_projection_is_one_hit(self):
        entry = hit('cumulative_input_cap', effective_value=1080000, used=900000,
            attempted=100000, reserved=100000, measurement='estimated', source='frozen',
            origin='platform_default')
        trace = dict(limit_hits=[entry], steps=[dict(limit_hits=[deepcopy(entry)])])
        first = build_visibility(status='success', trace=trace)
        second = build_visibility(status='success', trace={**trace, 'runtime_limits': first})
        self.assertEqual(len(second['hits']), 1)
        self.assertEqual(second['hits'][0]['reserved'], 100000)
        self.assertEqual(second['result_completion']['state'], 'incomplete')

    def test_history_does_not_invent_current_limits_or_usage(self):
        visibility = build_visibility(status='success', trace=dict(steps=[dict(tool='tool_loop_finalize', reason='input_cap')]))
        self.assertIsNone(visibility['hits'][0]['effective_value'])
        self.assertIsNone(visibility['hits'][0]['used'])
        self.assertEqual(visibility['hits'][0]['source'], 'unknown')

    def test_full_table_after_budget_stop_is_complete_with_manual_delivered(self):
        report = dict(schema_version='check_items/v1', table_ref='synthetic',
            completion=dict(expected_pairs=1, host_missing_pairs=0, status='complete', stop_reason='time_cap'),
            items=[dict(object_id='o', check_id='c', conclusion_code='manual_required', reason='缺资料')])
        visibility = build_visibility(report=report, status='success')
        self.assertEqual(visibility['result_completion']['state'], 'complete')
        self.assertEqual(visibility['result_completion']['manual_count'], 1)
        self.assertEqual(visibility['hits'][0]['effect'], 'complete_before_stop')

    def test_missing_pair_is_preserved_without_mutating_report(self):
        report = dict(schema_version='check_items/v1', completion=dict(expected_pairs=1),
            items=[dict(object_id='o', check_id='c', origin='host_missing', conclusion_code='not_checked')])
        before = deepcopy(report)
        visibility = build_visibility(report=report, status='success', trace=dict(limit_hits=[hit('input_cap')]))
        self.assertEqual(visibility['hits'][0]['unfinished'][0]['scope_ref']['pairs'], [dict(object_id='o', check_id='c')])
        self.assertEqual(report, before)

    def test_shadow_and_nonlimit_stops_do_not_create_hits(self):
        trace = dict(limit_hits=[hit('time_cap', enforced=False)], steps=[
            dict(tool='tool_loop_finalize', reason='provider_error'), dict(error='TimeoutError')])
        self.assertEqual(build_visibility(status='failed', trace=trace)['hits'], [])

    def test_different_child_owners_are_not_merged(self):
        entries = [hit('time_cap', owner=dict(run_id=child)) for child in ('a', 'b')]
        self.assertEqual(len(build_visibility(trace=dict(limit_hits=entries))['hits']), 2)

    def test_optional_read_window_stays_unknown_and_completed_recovery_stays_complete(self):
        for effect in ('unknown', 'continued'):
            visibility = build_visibility(status='success', trace=dict(limit_hits=[hit('read_window_cap', effect=effect)]))
            self.assertEqual(visibility['result_completion']['state'], 'coverage_unknown')
            self.assertEqual(visibility['hits'][0]['effect'], effect)

    def test_offload_readback_only_clears_stream_gaps_after_actual_model_delivery(self):
        for count in (4001, 16001):
            with self.subTest(stdout_chars=count):
                session = MemorySession(stdout='x'*count, stderr='e'*2001)
                payload = command_output_payload(session, session._last_raw_stdout,
                    session._last_raw_stderr, step=1)
                steps, observed = [dict(limit_hits=payload['limit_hits'])], {}
                budget = ToolLoopBudget(SimpleNamespace())
                budget.file_delivery_observer = lambda messages: observe_file_delivery(messages, steps, observed)
                first = dict(role='tool', tool_call_id='command', content=json.dumps(
                    dict(ok=True, command='synthetic', **payload)))
                budget.input_sent([first])
                tails = []
                for stream in ('stdout', 'stderr'):
                    path, offset = payload[stream+'_offload_path'], len(payload[stream])
                    while True:
                        ok, text, window = read_file_window(session, path, offset=offset)
                        self.assertTrue(ok)
                        tails.append(dict(role='tool', tool_call_id=f'{stream}:{offset}',
                            content=json.dumps(dict(ok=True, path=path, offset=offset, content=text, **window))))
                        if window['eof']:
                            break
                        offset = window['next_offset']
                # Host readback proves readability, not that a model saw it.
                self.assertTrue(all(e['effect'] == 'unknown' for e in payload['limit_hits']))
                budget.input_sent([first, *tails])
                self.assertTrue(all(e['effect'] == 'continued' for e in payload['limit_hits']))
                self.assertTrue(all(e['unfinished'][0]['remaining'] == 0 for e in payload['limit_hits']))
                visibility = build_visibility(status='success', trace=dict(steps=steps))
                self.assertEqual(visibility['result_completion']['state'], 'coverage_unknown')
                self.assertIn('省略部分已补齐', visibility['message'])

    def test_plain_and_decision_results_with_limits_surface_in_details(self):
        for report in ({}, dict(decision=dict(completed=True))):
            c = for_saved_run(dict(status='success', output_object=report,
                trace=dict(limit_hits=[hit('output_truncated', effective_value=4096)])))
            self.assertEqual(c['state'], 'incomplete')
            self.assertEqual(c['runtime_limits']['hits'][0]['code'], 'output_cap')
            summary = list_summary(c)
            self.assertNotIn('runtime_limits', summary)
            self.assertEqual(summary['limit_codes'], ['output_cap'])

    def test_terminal_projection_preserves_sealed_body_and_cancel_wins(self):
        result = dict(output='合成结果', output_object=dict(schema_version='synthetic'), trace=dict(
            result_submission=dict(result_hash='existing'), limit_hits=[hit('time_cap')]))
        before = json.dumps(result, ensure_ascii=False, sort_keys=True)
        payload = build_general_run_trace_payload(runtime_mode='deep_agent', result=result,
            status='cancelled', run_id='synthetic', agent_trace=result['trace'])
        self.assertEqual(before, json.dumps(result, ensure_ascii=False, sort_keys=True))
        self.assertEqual(payload['runtime_limits']['result_completion']['state'], 'incomplete')
        self.assertEqual(payload['agent_trace']['result_submission']['result_hash'], 'existing')

    def test_cumulative_reserve_is_visible_before_cap_is_fully_used(self):
        loop = ToolLoopBudget(SimpleNamespace())
        loop.max_input = 100
        loop.max_total_input, loop.total_input = 200, 100
        with patch('app.services.tool_loop_budget.estimate_tokens', return_value=60), \
             patch.object(loop, 'admission_tokens', return_value=50):
            self.assertEqual(loop.stop_reason([], [], {}), 'cumulative_input_cap')
        entry = loop.limit_hits[0]
        self.assertEqual((entry['effective_value'], entry['used'], entry['attempted'], entry['reserved']), (200, 100, 60, 100))

    def test_non_enforcing_probe_does_not_record_hit(self):
        loop = ToolLoopBudget(SimpleNamespace())
        loop.max_attempts, loop.attempts = 5, 4
        original_stop = loop.stop_reason
        # Existing admission interceptors accept the original four arguments.
        def stop(messages, tools, kwargs):
            return original_stop(messages, tools, kwargs)
        with patch.object(loop, 'stop_reason', side_effect=stop), loop.probe_limits():
            self.assertEqual(loop.stop_reason([], [], {}), 'model_attempt_cap')
        self.assertEqual(loop.limit_hits, [])
        self.assertEqual(loop.stop_reason([], [], {}), 'model_attempt_cap')
        self.assertEqual(loop.limit_hits[0]['code'], 'model_attempt_cap')

    def test_probe_failure_restores_enforced_hit_recording(self):
        loop = ToolLoopBudget(SimpleNamespace())
        with self.assertRaises(RuntimeError), loop.probe_limits(), loop.probe_limits():
            raise RuntimeError('synthetic')
        loop.max_attempts, loop.attempts = 5, 4
        self.assertEqual(loop.stop_reason([], [], {}), 'model_attempt_cap')
        self.assertEqual(len(loop.limit_hits), 1)

    def test_non_enforcing_probe_does_not_disable_hard_admission(self):
        from app.services.tool_loop_budget import ToolLoopBudgetExceeded
        loop = ToolLoopBudget(SimpleNamespace())
        loop.max_attempts, loop.attempts = 5, 5
        with loop.probe_limits(), self.assertRaises(ToolLoopBudgetExceeded) as stopped:
            loop.admit(loop.payload([],[],{}))
        self.assertEqual(stopped.exception.reason,'model_attempt_cap')

    def test_record_formula_and_1080000_cap_remain_in_this_batch(self):
        frozen = derive_budget(dict(S=60000, O=16384, capacity_source='unknown'), route='record', checks=[])
        self.assertEqual(record_text_budget(frozen, dict(record_text_chars=1000000))['C'], 1080000)
        self.assertEqual(record_text_budget(frozen, dict(record_text_chars=1))['C'], frozen['C'])


class DeliveryTests(unittest.TestCase):
    def test_workflow_file_gate_reports_all_51_as_not_started(self):
        from contextlib import nullcontext
        from app.services.general_workflow_v2_executors import exec_document_extract,RuntimeValue,NodeFailure
        ids=[str(i) for i in range(51)]
        ctx=SimpleNamespace(conn_factory=lambda:nullcontext(None))
        resolver=SimpleNamespace(resolve=lambda *a,**k:RuntimeValue(ids))
        with self.assertRaises(NodeFailure) as error:
            exec_document_extract(ctx,dict(id='extract',config=dict(input_mode='list')),resolver)
        entry,=error.exception.limit_hits
        self.assertEqual((entry['effective_value'],entry['used'],entry['attempted']),(50,0,51))
        self.assertEqual(entry['unfinished'][0]['scope_ref']['file_ids'],ids)

    def test_stdout_exact_and_one_over_both_delivery_and_adapter_caps(self):
        for size in (4000, 4001, 16001):
            with self.subTest(size=size):
                full = '字' * (size - 1) + '尾'
                session = MemorySession(stdout=full)
                payload = command_output_payload(session, full[:16000], '', step=7)
                self.assertEqual(payload['stdout'], full[:4000])
                self.assertEqual(payload['stdout_truncated'], size > 4000)
                self.assertEqual(payload['stdout_original_chars'], size)
                if size > 4000:
                    self.assertEqual(session.files[payload['stdout_offload_path']], full)
                    self.assertEqual(payload['limit_hits'][0]['unfinished'][0]['remaining'], size-4000)
                else:
                    self.assertEqual(payload['limit_hits'], [])

    def test_stderr_2001_offloads_exact_tail_and_failed_offload_still_flags(self):
        for offload in (True, False):
            session = MemorySession(stderr='错' * 2000 + '尾', offload=offload)
            payload = command_output_payload(session, '', session._last_raw_stderr, step=1)
            self.assertTrue(payload['stderr_truncated'])
            scope = payload['limit_hits'][0]['unfinished'][0]
            self.assertEqual(scope['remaining'], 1)
            self.assertEqual(scope['tail_readable'], offload)
            if offload:
                self.assertTrue(session.files[payload['stderr_offload_path']].endswith('尾'))
            else:
                self.assertNotIn('stderr_offload_path', payload)

    def test_read_file_exact_window_is_eof_and_one_over_has_offset(self):
        for size in (12000, 12001):
            session = MemorySession()
            session.files['/work/a'] = '字' * (size-1) + '尾'
            ok, content, window = read_file_window(session, '/work/a')
            self.assertTrue(ok)
            self.assertEqual(len(content), 12000)
            self.assertEqual(window['has_more'], size > 12000)
            if window['has_more']:
                _, tail, end = read_file_window(session, '/work/a', offset=window['next_offset'])
                self.assertEqual(content + tail, session.files['/work/a'])
                self.assertTrue(end['eof'])

    def test_legacy_file_adapter_keeps_requested_read_size_without_guessing_eof(self):
        from tests.unit.test_deep_agent_runtime import _FakeToolRuntimeSession
        session = _FakeToolRuntimeSession({'/work/a':'合成原文窗口结尾'})
        ok, content, window = read_file_window(session,'/work/a',max_chars=4,offset=3)
        self.assertTrue(ok)
        self.assertEqual(session.read_calls,[('/work/a',4,3)])
        self.assertEqual(len(content),4)
        self.assertIsNone(window['has_more'])
        self.assertIsNone(window['eof'])
        self.assertEqual(window['next_offset'],7)

    def test_native_file_adapter_provides_exact_character_metadata_without_extra_read(self):
        from app.services.sandbox_backend_adapter import NsjailSandboxSession
        with TemporaryDirectory() as directory, patch('app.core.config.get_settings',return_value=
                SimpleNamespace(nsjail_bin='synthetic',nsjail_cfg='synthetic',nsjail_rootfs='synthetic')):
            session = NsjailSandboxSession(input_dir=directory)
            for size in (12000,12001):
                with self.subTest(size=size):
                    (Path(directory)/'a').write_text('字'*(size-1)+'尾',encoding='utf-8')
                    with patch.object(session,'read_text_file',wraps=session.read_text_file) as read:
                        ok,content,window = read_file_window(session,'/input/a')
                    read.assert_called_once_with('/input/a',max_chars=12000,offset=0)
                    self.assertTrue(ok)
                    self.assertEqual(len(content),12000)
                    self.assertEqual(window['has_more'],size>12000)
                    self.assertEqual(window['eof'],size==12000)

    def test_docker_file_adapter_preserves_read_size_and_parses_length_receipt(self):
        from app.services.sandbox_backend_adapter import DockerSandboxSession
        with patch('app.services.sandbox_backend_adapter._to_host_path',side_effect=lambda path:path):
            session = DockerSandboxSession(image='synthetic',input_dir='/input')
        with patch.object(session,'execute_command',return_value=(0,'合成原文','YXDP2_FILE_CHARS=10\n')) as execute:
            ok,content,window = read_file_window(session,'/work/a',max_chars=4,offset=3)
        self.assertTrue(ok)
        self.assertEqual(content,'合成原文')
        self.assertTrue(window['has_more'])
        self.assertFalse(window['eof'])
        self.assertIn('limit = 4\n',execute.call_args.args[0])
        self.assertIn('offset = 3\n',execute.call_args.args[0])

    def test_workflow_all_four_document_sources_retain_16001_denominator(self):
        text = '字' * 16000 + '尾'
        for source in ('canonical', 'inline', 'local', 'degraded'):
            with self.subTest(source=source), TemporaryDirectory() as directory:
                path = Path(directory) / 'synthetic.txt'
                path.write_text(text)
                ctx = SimpleNamespace(runtime_file_ids=['f'], runtime_files=[dict(file_id='f', original_name='synthetic.txt')])
                safe = dict(state='full', content=None)
                if source == 'degraded':
                    safe = dict(state='degraded', content=text[:16000], original_chars=16001, warnings=[], excluded_page_numbers=[2])
                rows = [dict(doc_id='d', total_pages=1)] if source == 'canonical' else [None, dict(inline_context=text if source=='inline' else '')]
                with patch('app.services.general_workflow_v2_executors.fetch_one', side_effect=rows), \
                     patch('app.services.general_workflow_v2_executors.fetch_all', return_value=[dict(chunk_text=text)]), \
                     patch('app.services.document_table_page_safety_service.read_degraded_safe_text', return_value=safe), \
                     patch('app.core.storage.require_local_path', return_value=path):
                    delivered, metadata = _extract_one_document(ctx, None, 'f')
                self.assertEqual(delivered, text[:16000])
                self.assertEqual(metadata['original_chars'], 16001)
                self.assertEqual(metadata['limit_hits'][0]['unfinished'][0]['remaining'], 1)

    def test_51_dispatches_over_two_waves_with_only_three_admitted(self):
        ids, started, active = list(map(str, range(51))), [], set()
        maximum = 0
        def start(item, pool):
            nonlocal maximum
            started.append(item)
            active.add(item)
            maximum = max(maximum, len(active))
            return ItemTask(item, item)
        def observe(task, stopping):
            active.remove(task.key)
            return True
        dispatch_object_waves(ids, concurrency=3, start=start, observe=observe,
            check=lambda: None, cancel=lambda *args: None, poll_seconds=0)
        self.assertEqual(started, ids)
        self.assertEqual(maximum, 3)
        self.assertEqual(len(ids), 51)

    def test_expiry_between_waves_does_not_start_object_51(self):
        started = []
        def start(item, pool):
            started.append(item)
            return ItemTask(item, item)
        def check():
            if len(started) == 50:
                raise TimeoutError('parent_deadline')
        with self.assertRaises(TimeoutError):
            dispatch_object_waves(list(range(51)), concurrency=3, start=start,
                observe=lambda *args: True, check=check, cancel=lambda *args: None,
                poll_seconds=0, grace_seconds=0)
        self.assertEqual(started, list(range(50)))
