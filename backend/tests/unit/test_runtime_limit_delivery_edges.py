"""Delivery edge receipts: no live configuration, source material or model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.services.runtime_limit_visibility import (
    build_visibility, candidate_window_hits, observe_file_delivery, prefix_hit,
    source_qa_visibility, whole_document_hits,
)


class DeliveryEdgeTests(unittest.TestCase):
    def test_normalized_limit_codes_never_fall_through_to_the_generic_stop_label(self):
        from app.services.runtime_limit_visibility import LIMITS, ALIASES
        from app.services.runtime_limits import stop_label
        for code in [*LIMITS, *ALIASES]:
            self.assertNotIn('本次未能形成完整结果', stop_label(code))
        self.assertIn('本次未能形成完整结果', stop_label('unknown_business_reason'))

    def test_chat_tool_hit_is_saved_with_owned_receipt_and_stale_attempt_cannot_publish_it(self):
        from app.services import agent_default_tool_executor_service as executor
        now = datetime.now(timezone.utc)
        claimed = dict(invocation_id='inv', run_id='run', attempt_id='attempt', binding_attempt_id='attempt',
            host_attempt_id='attempt', state='running', lease_owner_id='worker', replay_policy='safe',
            tool_name='read_file', created_at=now, deadline_at=now+timedelta(seconds=60))
        entry, = prefix_hit(key='read_file.max_chars', original=None, delivered=12000, maximum=12000,
            scope=dict(path='/work/file'))
        for stale in (False, True):
            with self.subTest(stale=stale), \
                    patch.object(executor, 'get_conn', side_effect=lambda: nullcontext(MagicMock())), \
                    patch.object(executor, 'claim_agent_runtime_tool_job', return_value=deepcopy(claimed)), \
                    patch.object(executor, '_load_job', return_value={**claimed, 'host_attempt_id':'other' if stale else 'attempt'}), \
                    patch.object(executor, 'get_tool_receipt', return_value=None), \
                    patch.object(executor.source_lifecycle, 'protected', return_value=False), \
                    patch.object(executor, 'fetch_one'), patch.object(executor, 'execute') as saved, \
                    patch.object(executor, '_suspend_job_and_block_host'), \
                    patch.object(executor, 'write_tool_receipt', return_value=dict(receipt_id='receipt')) as write:
                executor.execute_agent_runtime_tool_job_sync('inv', worker_id='worker', now=now,
                    dispatcher=lambda _: (dict(ok=True, limit_hits=[entry]), None))
                if stale:
                    saved.assert_not_called()
                    write.assert_not_called()
                else:
                    saved.assert_called_once()
                    self.assertEqual(saved.call_args.args[2][1], 'run')
                    stored = write.call_args.kwargs['result']['limit_hits'][0]
                    self.assertEqual(stored['owner'], dict(run_id='run', tool_invocation_id='inv'))
                    self.assertEqual(stored['effective_value'], 12000)
        self.assertEqual(entry['owner'], {})

    def test_existing_whole_document_history_trim_is_projected_without_guessing_initial_history_totals(self):
        entry, = whole_document_hits({}, dict(whole_document=[dict(history_trimmed=True,
            history_bytes=200, actual_history_bytes=2, rejection_reason=None)]), turn_id='t')
        self.assertEqual((entry['code'], entry['unit'], entry['unfinished'][0]['remaining']),
            ('context_history_cap', 'utf8_bytes', 198))
        self.assertEqual(whole_document_hits({}, dict(whole_document=[dict(history_trimmed=True)]), turn_id='t'), [])

    def test_rejected_whole_document_probe_with_unchanged_actual_history_never_reports_history_trim(self):
        trace = dict(whole_document=[dict(document_id='d', attempted=True, history_trimmed=True,
            history_bytes=200, actual_history_bytes=200, rejection_reason='model_input_exceeded',
            model_input_bytes=301, model_input_byte_limit=300, actual_model_input_bytes=150,
            unit_count=12, delivered_unit_count=3, fallback_path='target_sections_existing_query_read')])
        value = source_qa_visibility({}, dict(traces=[trace]), dict(status='success', completeness='answered'), turn_id='t')
        self.assertEqual([entry['code'] for entry in value['hits']], ['input_cap'])
        self.assertTrue(all(entry['limit_key'] != 'source_qa.history' for entry in value['hits']))

    def test_reference_target_admission_keeps_the_full_recognized_denominator(self):
        from app.services import label_qa_source_service as labels
        names = ['合成目标甲', '合成目标乙', '合成目标丙', '合成目标丁']
        package = SimpleNamespace(vocabulary=lambda: {name:{name} for name in names})
        entries = []
        with patch.object(labels, 'extract_entities', return_value=[]):
            result = labels.recognize_names('、'.join(names), package, limit_hits=entries)
        self.assertEqual(result, names[:3])
        self.assertEqual((entries[0]['attempted'], entries[0]['effective_value']), (4, 3))
        self.assertEqual(entries[0]['effect'], 'incomplete')
        self.assertNotIn(names[-1], json.dumps(entries, ensure_ascii=False))

    def test_whole_document_model_input_byte_rejection_uses_probe_and_actual_separately(self):
        decision = dict(document_id='doc', attempted=True, rejection_reason='model_input_exceeded',
            fallback_path='target_sections_existing_query_read', model_input_bytes=300001,
            model_input_byte_limit=300000, model_input_tokens=70000, model_input_token_limit=85000,
            actual_model_input_bytes=14000, unit_count=12, delivered_unit_count=0, inventory_complete=True)
        state = dict(traces=[dict(whole_document=[decision])])
        original = deepcopy(state)
        value = source_qa_visibility({}, state, dict(status='success', completeness='answered'), turn_id='turn')
        entry, = value['hits']
        self.assertEqual((entry['code'], entry['unit'], entry['effective_value']), ('input_cap', 'utf8_bytes', 300000))
        self.assertEqual((entry['used'], entry['attempted']), (14000, 300001))
        self.assertFalse(entry['unfinished'][0]['known'])
        self.assertEqual(entry['effect'], 'incomplete')
        self.assertEqual(entry['unfinished'][0]['scope_ref']['delivered_unit_count'], 0)
        self.assertIn('退回相关章节', value['message'])
        self.assertIn('目标资料正文仍未交付', value['message'])
        # The reader's final zero delivery is a gap, despite nonzero input bytes.
        self.assertEqual(value['result_completion']['state'], 'incomplete')
        self.assertFalse(value['result_completion']['can_claim_clear'])
        # Reprojecting a saved summary preserves the observed zero delivery.
        saved = build_visibility(status='success', trace=dict(runtime_limits=value),
            completion=value['result_completion'])
        self.assertEqual(saved['result_completion']['state'], 'incomplete')
        self.assertEqual(state, original)

    def test_whole_document_fallback_delivery_without_question_scope_proof_stays_unknown(self):
        for delivered in (3, 12):
            with self.subTest(delivered=delivered):
                decision = dict(document_id='d', attempted=True, rejection_reason='model_input_exceeded',
                    model_input_bytes=300001, model_input_byte_limit=300000, actual_model_input_bytes=14000,
                    unit_count=12, delivered_unit_count=delivered, inventory_complete=True,
                    fallback_path='target_sections_existing_query_read')
                value = source_qa_visibility({}, dict(traces=[dict(whole_document=[decision])]),
                    dict(status='success', completeness='answered'), turn_id='t')
                self.assertEqual(value['hits'][0]['effect'], 'unknown')
                self.assertEqual(value['result_completion']['state'], 'coverage_unknown')
                self.assertFalse(value['result_completion']['can_claim_clear'])

    def test_whole_document_fallback_does_not_hide_an_explicit_incomplete_answer_or_terminal_cap(self):
        state = dict(input_bytes=300001, traces=[dict(whole_document=[dict(document_id='d',
            attempted=True, rejection_reason='model_input_exceeded', model_input_bytes=300001,
            model_input_byte_limit=300000, actual_model_input_bytes=14000,
            fallback_path='target_sections_existing_query_read')])])
        for result in (dict(status='success', completeness='partial'),
                dict(status='success', completeness='insufficient'),
                dict(status='failed', error='source_qa_input_capacity_exceeded')):
            with self.subTest(result=result):
                value = source_qa_visibility({}, state, result, turn_id='t', input_ceiling=300000)
                self.assertEqual(value['result_completion']['state'], 'incomplete')
                self.assertFalse(value['result_completion']['can_claim_clear'])
                if result['status'] == 'failed':
                    stopped = next(e for e in value['hits'] if e['limit_key'] == 'source_qa.max_input_bytes')
                    self.assertEqual(stopped['effect'], 'incomplete')
        required = dict(material_coverage=dict(expected_count=12, delivered_count=0, question_scoped=True))
        value = build_visibility(report=required, status='success', trace=dict(
            limit_hits=whole_document_hits({}, state['traces'][0], turn_id='t')))
        # A question's unread inventory alone does not establish unmet work.
        self.assertEqual(value['result_completion']['state'], 'coverage_unknown')
        self.assertFalse(value['result_completion']['can_claim_clear'])

    def test_whole_document_token_rejection_is_estimated_not_actual_usage(self):
        entries = whole_document_hits({}, dict(whole_document=[dict(document_id='d', attempted=True,
            rejection_reason='model_input_exceeded', model_input_bytes=200, model_input_byte_limit=300,
            model_input_tokens=101, model_input_token_limit=100, actual_model_input_tokens=30)]), turn_id='t')
        entry, = entries
        self.assertEqual((entry['unit'], entry['effective_value'], entry['measurement']), ('tokens', 100, 'estimated'))

    def test_whole_document_read_rejections_do_not_invent_an_unsaved_effective_share(self):
        for reason in ('source_bytes_exceeded', 'expanded_read_bytes_exceeded', 'unit_count_exceeded'):
            with self.subTest(reason=reason):
                entry, = whole_document_hits(dict(whole_document_max_bytes=500000), dict(whole_document=[dict(
                    document_id='d', attempted=True, rejection_reason=reason, unit_count=601,
                    source_bytes=500001, expanded_bytes=500002, delivered_bytes=0)]), turn_id='t')
                self.assertEqual(entry['code'], 'read_total_cap')
                self.assertIsNone(entry['effective_value'])
                self.assertEqual(entry['source'], 'unknown')
                self.assertIn(reason, entry['raw_codes'])

    def test_whole_document_non_capacity_and_unattempted_decisions_are_not_hits(self):
        for attempted, reason in ((False, 'not_attempted:explicit_pages'), (False, 'not_attempted:scope_too_wide'),
                (True, 'empty_document'), (True, 'unsupported_unit_type'), (True, None)):
            self.assertEqual(whole_document_hits({}, dict(whole_document=[dict(attempted=attempted,
                rejection_reason=reason)]), turn_id='t'), [])

    def test_non_budget_unattempted_reasons_never_fall_back_to_an_unknown_hit(self):
        for suffix in ('scope_too_wide', 'already_read', 'no_admitted_candidate', 'explicit_pages'):
            with self.subTest(reason=suffix):
                trace = dict(whole_document=[dict(attempted=False, rejection_reason='not_attempted:'+suffix)])
                self.assertEqual(whole_document_hits({}, trace, turn_id='t'), [])
                value = source_qa_visibility({}, dict(traces=[trace]),
                    dict(status='success', completeness='answered'), turn_id='t')
                self.assertEqual(value['hits'], [])
                self.assertEqual(value['message'], '')
        budget = dict(whole_document=[dict(attempted=False, rejection_reason='not_attempted:reading_budget_exhausted')])
        value = source_qa_visibility({}, dict(traces=[budget]),
            dict(status='success', completeness='answered'), turn_id='t')
        self.assertEqual([entry['code'] for entry in value['hits']], ['read_total_cap'])
        self.assertEqual(value['hits'][0]['source'], 'unknown')

    def test_unstarted_target_with_an_explicit_exhausted_reading_budget_is_a_hit(self):
        trace = dict(budget=dict(max_actions=3, action_count=3, max_total_bytes=100, consumed_bytes=20),
            whole_document=[dict(document_id='d', attempted=False,
                rejection_reason='not_attempted:reading_budget_exhausted')])
        entry, = whole_document_hits({}, trace, turn_id='t')
        self.assertEqual((entry['code'], entry['effective_value'], entry['used'], entry['unit']),
            ('read_total_cap', 3, 3, 'calls'))
        self.assertEqual(entry['unfinished'][0]['kind'], 'not_started')
        self.assertNotIn('已退回相关章节', build_visibility(status='success', trace=dict(limit_hits=[entry]))['message'])

    def test_attachment_windows_and_full_budget_omission_keep_file_identity(self):
        from app.api.v1.chat import _materialize_snapshots
        files = {'a': dict(original_name='synthetic.txt', inline_context='x'*8001, is_searchable=False)}
        first, = _materialize_snapshots(['a'], files, 'upload')
        entry, = first['limit_hits']
        self.assertEqual((entry['effective_value'], entry['unfinished'][0]['remaining']), (8000, 1))
        self.assertEqual(entry['phase'], 'persist')  # Not proof of model-input truncation.
        self.assertEqual(entry['unfinished'][0]['scope_ref']['file_id'], 'a')
        files['a']['inline_context'] = 'x'*8000
        self.assertNotIn('limit_hits', _materialize_snapshots(['a'], files, 'upload')[0])
        partial, = _materialize_snapshots(['a'], files, 'upload', chars_used=15999)
        self.assertEqual(partial['limit_hits'][0]['unfinished'][0]['remaining'], 7999)
        omitted, = _materialize_snapshots(['a'], files, 'upload', chars_used=16000)
        self.assertFalse(omitted['limit_hits'][0]['unfinished'][0]['known'])

    def test_answerability_metadata_describes_prefixes_without_source_text_or_whole_library_denominator(self):
        from app.services.document_dual_layer_rag_service import build_answerability_model_snapshot, ANSWERABILITY_PRIMARY_TEXT_LIMIT as cap
        candidates = [dict(candidate_id='candidate', evidence_tier='source_document', text='x'*(cap+1))]
        _, bounded = build_answerability_model_snapshot(question='合成问题', candidates=candidates)
        entries = candidate_window_hits(candidates, bounded, candidate_limit=10, text_limit=cap)
        entry, = entries
        self.assertEqual(entry['code'], 'retrieval_window_cap')
        self.assertEqual(entry['unfinished'][0]['remaining'], 1)
        self.assertNotIn('x'*20, json.dumps(entries))
        self.assertEqual(candidate_window_hits(bounded, bounded, candidate_limit=10, text_limit=cap), [])

    def test_answerability_window_survives_public_projection_including_compatibility_mode(self):
        from app.services.document_grounded_chat_service import (
            _attach_answerability_runtime_telemetry_to_public_answer, _v2_public_answer, V2_CONTRACT_VERSION)
        entry, = prefix_hit(key='answerability.text', original=1201, delivered=1200, maximum=1200,
            code='retrieval_window_cap', phase='assess', scope=dict(candidate_id='c'))
        answer = dict(contract_version=V2_CONTRACT_VERSION, answer_text='合成已保存答案', answer_status='partial',
            knowledge_citations=[], raw_block_matches=[])
        for mode in ('formal', 'legacy'):
            projected = _attach_answerability_runtime_telemetry_to_public_answer(answer,
                runtime_context=dict(mode=mode, limit_hits=[entry]))
            public = _v2_public_answer(projected)
            self.assertEqual(public['answer_text'], answer['answer_text'])
            self.assertEqual(public['runtime_limits']['hits'][0]['effective_value'], 1200)
            self.assertIn('候选窗口', public['runtime_limits']['message'])

    def test_consistency_review_records_the_real_six_quote_and_1200_character_windows(self):
        from app.services.patient_record_result_contract import review_conclusions
        from app.services.consistency_review_service import checked
        report = dict(output_object=dict(facts=[], issues=[dict(issue_id='issue', problem='合成问题',
            basis_refs=[dict(excerpt='x'*1201)]*7, fact_ids=[])]))
        original = deepcopy(report)
        conclusions = review_conclusions(report)
        self.assertEqual(len(conclusions[0]['quotes']), 6)
        self.assertEqual(len(conclusions[0]['quotes'][0]), 1200)
        findings, step = checked(lambda _: dict(content='{"items":[{"key":"issue","rule_conclusion":"列为问题"}]}'),
            rules='合成规则', conclusions=conclusions, allowed=('列为问题', '需人工'))
        self.assertEqual(findings, {})
        self.assertEqual(step['scope'], 'sampled_cited_quotes')
        self.assertEqual(len(step['limit_hits']), 7)
        self.assertIn('复核只查看了部分引用', build_visibility(status='success', trace=dict(steps=[step]))['message'])
        self.assertEqual(report, original)

    def test_context_citations_and_current_evidence_overflow_remain_unknown(self):
        from app.services import chat_content_work_context_service as context
        answer = dict(message_id='m', content='合成答案', artifact_json=dict(
            knowledge_grounding=dict(sources=[dict(source_ref='s')]*101)))
        with patch.object(context, 'fetch_one', return_value=answer), patch.object(context, 'fetch_all', return_value=[]):
            projected = context.build_content_work_context(None, session_id='session', original_request='请求')
        self.assertEqual(len(projected['previous_answer']['source_citations']), 100)
        self.assertEqual(projected['limit_hits'][0]['unfinished'][0]['remaining'], 1)
        hits = []
        with patch.object(context, '_current_evidence_rows', return_value=(dict(composable_qfo_contract=dict(
                actor_user_id='u', chat_session_id='s')), [{}]*9)):
            self.assertEqual(context.list_current_evidence_results(None, parent_run_id='r', session_id='s', user_id='u', limit_hits=hits), [])
        self.assertEqual((hits[0]['effective_value'], hits[0]['attempted']), (8, 9))

    def test_artifact_inventory_lookahead_is_not_a_total_count(self):
        from app.services import chat_content_work_context_service as context
        with patch.object(context, 'fetch_one', return_value=None), patch.object(context, 'fetch_all', side_effect=[
                [dict(artifact_id=str(i)) for i in range(11)], []]):
            projected = context.build_content_work_context(None, session_id='s', original_request='请求')
        self.assertFalse(projected['artifact_candidates_complete'])
        entry, = projected['limit_hits']
        self.assertEqual(entry['effective_value'], 10)
        self.assertIsNone(entry['attempted'])
        self.assertFalse(entry['unfinished'][0]['known'])
        self.assertEqual(entry['unfinished'][0]['scope_ref']['at_least_omitted'], 1)

    def test_structure_sampling_records_middle_and_unsampled_units_without_claiming_body_coverage(self):
        from app.services.patient_record_structure import sampling_hits, excerpt
        units = [dict(unit_id=str(i), full_text='x'*1201, page_no=1, unit_type='paragraph') for i in range(17)]
        indices = list(range(12)) + list(range(13, 17))
        entries = sampling_hits(units, indices, kind='classification')
        self.assertEqual(entries[0]['unfinished'][0]['remaining'], 1)
        gap = entries[1]['unfinished'][0]
        self.assertEqual(gap['range'], dict(start=900, end=901))
        self.assertTrue(excerpt(units[0], 0)['text_abbreviated'])
        self.assertTrue(all(entry['effect'] == 'unknown' for entry in entries))

    def test_returned_file_window_cannot_clear_a_gap_until_model_input_receives_all_ranges(self):
        entry, = prefix_hit(key='read_file.max_chars', original=None, delivered=12000, maximum=12000,
            scope=dict(path='/work/file'))
        steps, state = [dict(limit_hits=[entry])], {}
        first = dict(role='tool', tool_call_id='a', content=json.dumps(dict(ok=True, path='/work/file',
            offset=0, content='x'*12000, has_more=True, eof=False)))
        last = dict(role='tool', tool_call_id='b', content=json.dumps(dict(ok=True, path='/work/file',
            offset=12000, content='x'*4001, has_more=False, eof=True)))
        self.assertEqual(entry['effect'], 'unknown')
        observe_file_delivery([last], steps, state)
        self.assertEqual(entry['effect'], 'unknown')
        observe_file_delivery([first, last], steps, state)
        self.assertEqual(entry['effect'], 'continued')
        self.assertEqual(entry['unfinished'][0]['remaining'], 0)
        other, = prefix_hit(key='read_file.max_chars', original=None, delivered=12000, maximum=12000,
            scope=dict(path='/work/other'))
        observe_file_delivery([first, last], [dict(limit_hits=[other])], state)
        self.assertEqual(other['effect'], 'unknown')


if __name__ == '__main__':
    unittest.main()


class UnreadSourceNoticeTests(unittest.TestCase):
    def test_model_and_user_receive_the_same_named_unread_scope(self):
        from app.services import source_qa_contract as contract, source_qa_service as qa
        f = contract.freeze(question='有什么禁忌？', actor='u', session_id='s', history=[], scope={},
            context={'documents': [dict(source_document_id='a', document_title='资料甲.pdf'),
                                   dict(source_document_id='b', document_title='资料乙.pdf')]})
        traces = [dict(whole_document=[dict(document_id='a', attempted=True, rejection_reason='source_bytes_exceeded',
            unit_count=20, delivered_unit_count=2, fallback_path='target_sections_existing_query_read'),
            dict(document_id='b', attempted=False, rejection_reason='not_attempted:reading_budget_exhausted')],
            budget=dict(action_count=3, max_actions=3))]
        messages, _ = qa.generation_messages(f, {}, traces, None, False)
        payload = json.loads(messages[1]['content'])
        named = next(item['unread_documents'] for item in payload['reading_scope'] if 'unread_documents' in item)
        self.assertEqual(['资料甲.pdf', '资料乙.pdf'], [d['document_title'] for d in named])
        self.assertIn('只能说“本次未读到”', messages[0]['content'])
        visible = source_qa_visibility(f, dict(traces=traces), dict(status='success', completeness='partial'), turn_id='t')
        self.assertIn('本次没能读完《资料甲.pdf》、《资料乙.pdf》', visible['message'])
        self.assertNotIn('本次读取额度已用完', visible['message'])
        self.assertIn('不能说“资料里没写”', visible['message'])

    def test_a_later_complete_read_resolves_the_previous_target_gap_for_model(self):
        from app.services.runtime_limit_visibility import source_qa_unread_documents
        traces = [dict(whole_document=[dict(document_id='a', attempted=False,
            rejection_reason='not_attempted:reading_budget_exhausted')]),
            dict(whole_document=[dict(document_id='a', fallback_path='whole_document', rejection_reason=None)])]
        self.assertEqual([], source_qa_unread_documents({}, traces))
