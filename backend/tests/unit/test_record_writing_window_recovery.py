"""Offline reproduction using synthetic original ranges and the real writing exit."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from app.services.material_blocks import record_writing as writing
from app.services.skill_result_view_service import author_view
from app.services.tool_loop_budget import ToolLoopBudgetExceeded
from tests.unit.test_record_writing import add_table_gap, engine, original, record_resolver


INVALID_JSON = '{"sections":{"context":["SECRET_SYNTHETIC。 [S1]"]}  ]}'


def window_engine(texts):
    e = engine([original(text, f'u{i}', f'r{i}') for i, text in enumerate(texts)])
    e.semantic_review = e.optional_missing_check = False
    e.generation_mode, e.section_requirements = 'sections', e.requirements()
    e.draft_batches = [e.subset(e.batches[0], [ref]) for ref in e.batches[0]['mapping']]
    return e


HIDDEN_CASES = ('hidden', 'hidden_punct', 'hidden_shape', 'vacuum')


def synthetic_window_result(case='partial'):
    """Same inputs in baseline and candidate. No DB, external transport or real model."""
    texts = ['用药记录。', '收费记录。', '检查记录。', '补充原文。']
    e = window_engine(texts)
    if case == 'table_gap':
        add_table_gap(e)
        e.draft_batches = [e.subset(e.batches[0], [ref]) for ref in e.batches[0]['mapping']]

    def model(messages, tools, **kwargs):
        e.budget.input_sent(messages)
        body = json.loads(messages[1]['content'])
        if case == 'table_gap':
            assert body['source_table_gaps'] == [dict(code='table_original_unavailable', page_no=89, unit_id='table')]
            assert '尚未核实' in messages[0]['content']
        ref = body['materials'][0]['ref']
        if 'drafts' in body:
            if case == 'hard_then_capacity' and body['sections'][0]['key'] == 'ticketing':
                raise ToolLoopBudgetExceeded('time_cap')
            claim = '外窗出处。[S4]' if case == 'blocked' else body['drafts'][0]
            key = body['sections'][0]['key']
            if case in HIDDEN_CASES and key == 'handoff':
                claim = '。[S999]' if case == 'hidden_punct' else '交接事项另有安排。[S999]'
            if case == 'hidden_shape':
                if key == 'ticketing':
                    return dict(content='没有标题的正文。[' + ref + ']', finish_reason='stop')
                claim = '外窗出处。[S4]'
            if case == 'heading_only':
                heading = ['用药记录', '收费明细', '检验项目'][int(ref[1:]) - 1]
                claim = f'**{heading}** [{ref}]'
            content = '## ' + body['sections'][0]['title'] + '\n' + claim
        elif ref == 'S4':
            if case in ('table_gap', 'complete') or case in HIDDEN_CASES:
                return dict(content='{"sections":{}}', finish_reason='stop')
            if case == 'cancelled':
                raise ToolLoopBudgetExceeded('cancelled')
            if case in ('unknown', 'hard_then_capacity'):
                raise ValueError('writing_source_changed')
            if case == 'capacity':
                raise ToolLoopBudgetExceeded('time_cap')
            content = INVALID_JSON
        elif case == 'vacuum' and ref == 'S3':
            return dict(content='{"sections":{}}', finish_reason='stop')
        else:
            index = int(ref[1:]) - 1
            key = e.shape.sections[index].key
            content = writing.encoded(dict(sections={key: [texts[index] + '[' + ref + ']']}))
        return dict(content=content, finish_reason='stop')

    def original_report(conn, run_id, draft, registry, **kwargs):
        return dict(output_object=deepcopy(draft), output='',
            audit=dict(rejections=['hard_rejection'] if case == 'rejected' else []), warnings=[])

    e.call_model, e.prepare = model, lambda: e.draft_batches
    with record_resolver(e), patch('app.services.material_blocks.transaction.validate_report', side_effect=original_report):
        if case == 'rejected':
            # Reject at terminal validation, after the host has audited the partial body.
            try:
                e.generate()
            except ToolLoopBudgetExceeded as exc:
                e.stop_reason = exc.reason
            result = writing.RecordWriting.save(e)
        else:
            e.save = lambda: writing.RecordWriting.save(e)
            result = e.run()
    return e, result


UNCITED = '本窗未见相关记录。'


def truncated_split_run(answers, *, deny_correction=None, parent_error='length'):
    """One full window that is cut at the output limit, then split into two halves.

    answers maps a half's ref to its answers in order; each answer is 'cited',
    'uncited', 'empty' or 'invalid'. No DB, external transport or real model.
    """
    texts = ['用药记录。', '检验记录。']
    e = window_engine(texts)
    e.draft_batches = [e.batches[0]]
    calls, seen = [], {}

    def model(messages, tools, **kwargs):
        e.budget.input_sent(messages)
        calls.append(deepcopy(messages))
        body = json.loads(messages[1]['content'])
        refs = tuple(row['ref'] for row in body['materials'])
        if 'drafts' in body:
            content = '## ' + body['sections'][0]['title'] + '\n' + body['drafts'][0]
            return dict(content=content, finish_reason='stop')
        if writing.DRAFT_SUPPLEMENT in messages[0]['content']:
            # The never-drafted tail section stays empty in these truncation cases.
            return dict(content='{"sections":{}}', finish_reason='stop')
        if len(refs) > 1:
            if parent_error == 'input_cap':
                raise ToolLoopBudgetExceeded('input_cap')
            return dict(content='', finish_reason='length')
        ref = refs[0]
        index = int(ref[1:]) - 1
        key = e.shape.sections[index].key
        answer = answers[ref][seen.get(ref, 0)]
        seen[ref] = seen.get(ref, 0) + 1
        content = dict(
            cited=writing.encoded(dict(sections={key: [texts[index] + '[' + ref + ']']})),
            uncited=writing.encoded(dict(sections={key: [UNCITED]})),
            empty='{"sections":{}}', invalid=INVALID_JSON)[answer]
        return dict(content=content, finish_reason='stop')

    if deny_correction:
        limit = e.draft_limit

        def draft_limit(size):
            if any(a.get('uncited_after_truncation') for w in e.draft_windows for a in w['attempts']):
                return deny_correction
            return limit(size)

        e.draft_limit = draft_limit

    def original_report(conn, run_id, draft, registry, **kwargs):
        return dict(output_object=deepcopy(draft), output='', audit=dict(rejections=[]), warnings=[])

    e.call_model, e.prepare = model, lambda: e.draft_batches
    e.save = lambda: writing.RecordWriting.save(e)
    with record_resolver(e), patch('app.services.material_blocks.transaction.validate_report',
            side_effect=original_report):
        result = e.run()
    return e, result, calls


def draft_phases(calls):
    """First-round draft requests; a later tail-section supplement round is not a split phase."""
    return [tuple(row['ref'] for row in json.loads(m[1]['content'])['materials'])
        for m in calls if 'drafts' not in json.loads(m[1]['content'])
        and writing.DRAFT_SUPPLEMENT not in m[0]['content']]


class RecordWritingWindowRecoveryTests(unittest.TestCase):
    def test_json_object_is_a_syntax_hint_and_keeps_a_single_string(self):
        e = window_engine(['用药记录。'])

        def model(messages, tools, **kwargs):
            self.assertFalse(tools)
            self.assertEqual(kwargs.get('response_format'), {'type': 'json_object'})
            e.budget.input_sent(messages)
            return dict(content='{"sections":{"context":"用药记录。[S1]"}}', finish_reason='stop')

        e.call_model = model
        e.generate_draft(e.draft_batches[0], None)
        window, = e.draft_windows
        self.assertEqual(len(window['attempts']), 1)
        self.assertEqual(window['drafts'], dict(context=[dict(text='用药记录。[S1]', refs=['S1'])]))
        self.assertEqual(window['diagnostics'], [dict(section_key='context', code='draft_single_paragraph_normalized')])
        self.assertEqual(window['status'], 'processed')

    def test_invalid_shape_gets_only_the_original_correction_and_disables_mode(self):
        e = window_engine(['用药记录。', '检查记录。'])
        seen = []

        def model(messages, tools, **kwargs):
            seen.append((deepcopy(messages), kwargs.get('response_format')))
            e.budget.input_sent(messages)
            content = ('{"sections":{"context":8}}' if len(seen) < 3 else '{"sections":{"handoff":["检查记录。[S2]"]}}')
            return dict(content=content, finish_reason='stop')

        e.call_model = model
        with self.assertRaisesRegex(writing.DraftShapeError, writing.DRAFT_SHAPE_ERROR):
            e.generate_draft(e.draft_batches[0], None)
        self.assertEqual(len(seen), 2)
        self.assertEqual(e.coverage.compact_summary()['processed_chars'], 0)
        e.generate_draft(e.draft_batches[1], None)
        self.assertEqual([fmt for _, fmt in seen], [{'type': 'json_object'}, None, None])
        self.assertEqual(seen[0][0][1], seen[1][0][1])
        self.assertIn(writing.DRAFT_FORMAT_CORRECTION, seen[1][0][0]['content'])
        failed, later = e.draft_windows
        self.assertEqual([a['shape_error'] for a in failed['attempts']], ['paragraph_shape', 'paragraph_shape'])
        self.assertNotIn('drafts', failed)
        self.assertEqual(later['status'], 'processed')

    def test_json_object_length_disables_mode_before_the_original_split(self):
        e, _, calls = truncated_split_run({'S1': ['cited'], 'S2': ['cited']})
        self.assertEqual(draft_phases(calls), [('S1', 'S2'), ('S1',), ('S2',)])
        parent, left, right, *supplement = e.draft_windows
        self.assertEqual(parent['attempts'][0]['response_format'], 'json_object')
        self.assertEqual((parent['status'], parent['error']), ('failed', 'output_truncated'))
        for child in (left, right, *supplement):
            self.assertNotIn('response_format', child['attempts'][0])
            self.assertEqual(child['status'], 'processed')

    def test_draft_estimate_and_admission_include_the_same_format_in_both_policies(self):
        from app.core.config import get_settings
        from app.services.material_blocks.run_budget import CAL3_ESTIMATE, LEGACY_ESTIMATE

        for policy in (LEGACY_ESTIMATE, CAL3_ESTIMATE):
            with self.subTest(policy=policy):
                e = window_engine(['收费记录。'])
                e.budget.settings = get_settings()
                e.budget.estimate_policy = policy
                e.budget.frozen_limits = dict(model_name='qwen3.6-35b-a3b')
                batch = e.draft_batches[0]
                messages = e.draft_messages(batch)
                plain = e.request_size(messages)
                constrained = e.draft_request_size(batch)
                self.assertGreater(constrained, plain)

                def model(messages, tools, **kwargs):
                    self.assertEqual(kwargs.get('response_format'), {'type': 'json_object'})
                    e.budget.input_sent(messages)
                    return dict(content='{"sections":{}}', finish_reason='stop')

                e.call_model = model
                with patch.object(e.budget, 'admit', wraps=e.budget.admit) as admit:
                    e.generate_draft(batch, None)
                payload, = admit.call_args.args
                self.assertEqual(payload['response_format'], {'type': 'json_object'})
                self.assertEqual(e.budget.estimate_tokens(payload), constrained)

    def test_optional_format_does_not_consume_composition_reserve(self):
        e = window_engine(['收费记录。'])
        batch, = e.draft_batches
        plain = e.request_size(e.draft_messages(batch))
        constrained = e.draft_request_size(batch)
        self.assertGreater(constrained, plain)
        e.budget.use_host_direct_close_input_reserve()
        e.budget.max_total_input = plain + e.composition_reserve()

        def model(messages, tools, **kwargs):
            self.assertNotIn('response_format', kwargs)
            e.budget.input_sent(messages)
            return dict(content='{"sections":{}}', finish_reason='stop')

        e.call_model = model
        e.generate_windowed()
        window, = e.draft_windows
        self.assertEqual(len(window['attempts']), 1)
        self.assertEqual(window['status'], 'processed')
        self.assertIsNone(e.draft_response_format)

    def test_invalid_json_or_unambiguous_shape_recovers_in_one_same_window_request(self):
        for ref_kind in ('用药记录。', '收费记录。', '检查记录。'):
            with self.subTest(ref_kind=ref_kind):
                e = window_engine([ref_kind])
                seen = []

                def model(messages, tools, **kwargs):
                    seen.append(deepcopy(messages))
                    e.budget.input_sent(messages)
                    valid = writing.encoded(dict(sections=dict(context=ref_kind + '[S1]')))
                    return dict(content=INVALID_JSON if len(seen) == 1 else valid, finish_reason='stop')

                e.call_model = model
                e.generate_draft(e.draft_batches[0], None)
                self.assertEqual(len(seen), 2)
                self.assertEqual(seen[0][1], seen[1][1])
                self.assertNotEqual(seen[0][0], seen[1][0])
                self.assertNotIn('SECRET_SYNTHETIC', writing.encoded(seen[1]))
                row = e.draft_windows[0]
                self.assertEqual(row['status'], 'processed')
                self.assertEqual(row['attempts'][0]['shape_error'], 'json_syntax')
                self.assertTrue(row['attempts'][1]['sent'])
                self.assertEqual([c['refs'] for c in row['drafts']['context']], [['S1']])
                self.assertEqual(e.coverage.summary()['processed_chars'], len(ref_kind))

    def test_only_explicit_shape_errors_get_one_correction(self):
        for response, expected in (
                ({'content': '{"sections":{"unrecognized":[]}}'}, 'unknown_section'),
                ({'content': '{"sections":{"context":["  "]}}'}, 'paragraph_shape'),
                ({'content': '{"sections":{},"extra":{}}'}, 'outer_shape'),
                ({'content': '{"sections":{},"sections":{}}'}, 'duplicate_key'),
                ({'content': 'not draft text', 'tool_calls': [{'id': 'unoffered', 'type': 'function',
                    'function': {'name': 'unoffered', 'arguments': '{}'}}]}, 'tool_calls')):
            with self.subTest(expected=expected):
                e = window_engine(['合成原文。'])

                def model(messages, tools, **kwargs):
                    e.budget.input_sent(messages)
                    return dict(response, finish_reason='stop')

                e.call_model = model
                with self.assertRaisesRegex(ValueError, 'writing_draft_invalid'):
                    e.generate_draft(e.draft_batches[0], None)
                self.assertEqual([a['shape_error'] for a in e.draft_windows[0]['attempts']], [expected] * 2)
                self.assertEqual(e.coverage.summary()['processed_chars'], 0)

    def test_empty_valid_sections_still_process_without_a_retry(self):
        e = window_engine(['本窗没有要整理的内容。'])

        def model(messages, tools, **kwargs):
            e.budget.input_sent(messages)
            return dict(content='{"sections":{}}', finish_reason='stop')

        e.call_model = model
        e.generate_draft(e.draft_batches[0], None)
        self.assertEqual(len(e.draft_windows[0]['attempts']), 1)
        self.assertEqual(e.draft_windows[0]['status'], 'processed')
        self.assertEqual(e.draft_windows[0]['drafts'], {})
        self.assertEqual(e.coverage.summary()['processed_chars'], e.manifest['total_chars'])

    def test_all_empty_draft_windows_require_full_delivery_and_no_stop(self):
        from app.services.check_result_completion import derive

        for stop in (None, 'writing_batch_not_actually_sent', 'time_cap', 'table_gap'):
            with self.subTest(stop=stop):
                e = window_engine(['第一段原文。', '第二段原文。'])
                if stop == 'table_gap':
                    add_table_gap(e)
                    e.draft_batches = [e.subset(e.batches[0], [ref]) for ref in e.batches[0]['mapping']]
                calls = []

                def model(messages, tools, **kwargs):
                    calls.append(messages)
                    if len(calls) == 2 and stop == 'time_cap':
                        raise ToolLoopBudgetExceeded(stop)
                    if len(calls) == 1 or stop != 'writing_batch_not_actually_sent':
                        e.budget.input_sent(messages)
                    return dict(content='{"sections":{}}', finish_reason='stop')

                e.call_model, e.prepare = model, lambda: e.draft_batches
                e.save = lambda: writing.RecordWriting.save(e)
                with patch('app.services.material_blocks.transaction.validate_report',
                        side_effect=lambda conn, run_id, draft, registry, **kwargs:
                            dict(output_object=deepcopy(draft), output='', audit=dict(rejections=[]))):
                    result = e.run()
                report = result['output_object']
                saved = report['record_writing']
                completion = derive(report, status=result['status'], trace=result['trace'], version=e.version)
                self.assertEqual(len(calls), 2)
                self.assertEqual([window['retry_of'] for window in saved['draft_windows']], [None, None])
                self.assertEqual(saved['prose'], '')
                if stop is None:
                    self.assertEqual(result['status'], 'success')
                    self.assertEqual(completion['state'], 'complete')
                    self.assertTrue(all(s['status'] == 'not_found' for s in saved['sections']))
                    self.assertIn('覆盖全文 12 字', completion['scope_note'])
                    broken = deepcopy(report)
                    broken['record_writing']['draft_windows'][1]['sent'] = False
                    e.seal_checkpoint(broken['record_writing'])
                    self.assertEqual(derive(broken, version=e.version)['state'], 'incomplete')
                else:
                    self.assertEqual(result['status'], 'failed')
                    self.assertEqual(completion['state'], 'incomplete')
                    if stop == 'table_gap':
                        self.assertIn('第 89 页', completion['scope_note'])
                    else:
                        self.assertEqual(result['error'], stop)
                        self.assertFalse(completion['record_writing']['reading']['completed'])
                        self.assertIn('病历较长，本次只读完了', completion['pending'][0]['reason'])
                        self.assertIn('未读 6 字', completion['record_writing']['reading_detail'])
                    view = author_view(result['author_result'])
                    self.assertNotIn(writing.DRAFT_NOT_FOUND_MESSAGE, str(view['sections']))

    def test_output_capacity_still_splits_once_and_children_can_correct_format_once(self):
        e = window_engine(['用药记录。', '检验记录。'])
        e.draft_batches = [e.batches[0]]
        phases = []

        def model(messages, tools, **kwargs):
            e.budget.input_sent(messages)
            body = json.loads(messages[1]['content'])
            group = tuple(row['ref'] for row in body['materials'])
            phases.append(group)
            if len(group) > 1:
                return dict(content='', finish_reason='length')
            corrected = writing.DRAFT_FORMAT_CORRECTION in messages[0]['content']
            return dict(content='{"sections":{}}' if corrected else INVALID_JSON, finish_reason='stop')

        e.call_model = model
        e.generate_windowed()
        self.assertEqual(phases, [('S1', 'S2'), ('S1',), ('S1',), ('S2',), ('S2',)])
        self.assertEqual([w['retry_of'] for w in e.draft_windows], [None, 1, 1])
        self.assertEqual([w['status'] for w in e.draft_windows], ['failed', 'processed', 'processed'])
        self.assertEqual(e.coverage.summary()['processed_chars'], e.manifest['total_chars'])

    def test_second_response_cannot_credit_the_first_requests_delivery(self):
        e = window_engine(['合成原文。'])
        seen = []

        def model(messages, tools, **kwargs):
            seen.append(messages)
            if len(seen) == 1:
                e.budget.input_sent(messages)
            return dict(content=INVALID_JSON if len(seen) == 1 else
                '{"sections":{"context":["合成原文。[S1]"]}}', finish_reason='stop')

        e.call_model = model
        with self.assertRaisesRegex(ValueError, 'writing_batch_not_actually_sent'):
            e.generate_draft(e.draft_batches[0], None)
        self.assertEqual([a['sent'] for a in e.draft_windows[0]['attempts']], [True, False])
        self.assertEqual(e.coverage.summary()['processed_chars'], 0)

    def test_corrected_request_checks_its_actual_size_against_the_draft_reserve(self):
        e = window_engine(['合成原文。'])
        seen = []

        def model(messages, tools, **kwargs):
            seen.append(messages)
            e.budget.input_sent(messages)
            return dict(content=INVALID_JSON, finish_reason='stop')

        seen_sizes = []

        def deny_correction(size):
            seen_sizes.append(size)
            return 'cumulative_input_cap'

        e.call_model, e.draft_limit = model, deny_correction
        with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'cumulative_input_cap'):
            e.generate_draft(e.draft_batches[0], None)
        self.assertEqual(len(seen), 1)
        self.assertGreater(seen_sizes[0], e.request_size(seen[0]))
        self.assertEqual(e.coverage.summary()['processed_chars'], 0)

    def test_partial_delivery_preserves_real_body_and_unprocessed_coverage(self):
        e, result = synthetic_window_result()
        report = result['output_object']
        self.assertEqual(result['status'], 'success')
        self.assertNotIn('error', result)
        self.assertEqual(report['analysis_completion'], 'incomplete')
        w = report['record_writing']
        self.assertFalse(w['completed'])
        self.assertEqual(w['stop_reason'], 'writing_draft_invalid')
        self.assertEqual([a['shape_error'] for a in w['draft_windows'][-1]['attempts']], ['json_syntax'] * 2)
        self.assertNotIn('SECRET_SYNTHETIC', writing.encoded(w['draft_windows']))
        self.assertEqual(len(w['draft_windows']), 4)
        view = author_view(result['author_result'])
        self.assertEqual(view['state_label'], '部分完成')
        self.assertEqual(view['result_completion']['state'], 'incomplete')
        self.assertIn('病历较长，本次只读完了', '\n'.join(view['notes']))
        self.assertIn('已送达但尚未整理 5 字', view['result_completion']['record_writing']['reading_detail'])
        from app.services.skill_result_view_service import completion_view, with_run_warnings
        chained = completion_view(view, report, completion=view['result_completion'])
        technical = with_run_warnings(chained, [], admin=True)['attention_technical']
        self.assertTrue(any('已送达但尚未整理 5 字' in line for line in technical))
        self.assertIn(writing.SEMANTIC_REVIEW_NOTICE, technical)
        self.assertFalse(any('已送达但尚未整理' in item['text'] for item in with_run_warnings(chained, [])['attention']))
        self.assertEqual([s['text'].split('。')[0] for s in view['sections']], ['用药记录', '收费记录', '检查记录'])

    def test_located_table_gap_survives_all_window_requests_and_saved_projection(self):
        e, result = synthetic_window_result('table_gap')
        self.assertEqual(result['status'], 'success')
        saved = result['output_object']['record_writing']
        self.assertIsNone(saved['stop_reason'])
        self.assertEqual(saved['reading']['processed_chars'], e.manifest['total_chars'])
        self.assertFalse(saved['reading']['source_read_complete'])
        self.assertEqual(saved['reading']['source_table_gaps'],
            [dict(code='table_original_unavailable', page_no=89, unit_id='table')])
        view = author_view(result['author_result'])
        self.assertEqual(view['state_label'], '部分完成')
        self.assertEqual(view['result_completion']['scope_note'],
            '本次根据可读取的病历内容整理。第 89 页有一张表未能读取，请核对原页，或重新上传清晰版本。')
        self.assertEqual(view['result_completion']['record_writing']['sections']['completed'], 3)

    def test_table_gap_batch_exports_and_conversation_use_same_saved_scope(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from tests.unit.test_nl_batch_report import projected_word
        from app.services.chat_inline_artifact_service import build_skill_tool_result
        from app.services.skill_result_view_service import author_rows_xlsx, project_batch_row
        from app.services.skill_run_card_presentation import present_card

        rows = []
        for case, label in [('table_gap', '甲'), ('complete', '乙')]:
            _, result = synthetic_window_result(case)
            view = author_view(result['author_result'])
            completion = view['result_completion']
            rows.append(project_batch_row(dict(state=view['state'], label=label, execution_status='success',
                result_completion=completion, view=view), writing_batch=True))
            if case == 'table_gap':
                notice = completion['scope_note']
                card = present_card(None, {'link_id': 'link'}, dict(run_id='run', status='success',
                    result_completion=completion, result_view_source='author',
                    analysis_result={'output_object': result['output_object']}), current_user=None)
                self.assertEqual((card['progress_label'], card['coverage_note']), ('部分完成', notice))
                self.assertEqual((card['result_kind'], card['counts']), ('other', None))
                tool_result = build_skill_tool_result('试跑', dict(result, run_id='run'))
                self.assertTrue(tool_result['output'].startswith(notice))
                self.assertIn('此项尚未核实', tool_result['material_scope'])
        body = projected_word(rows)
        self.assertIn('共 2 份，完成 1 份，部分完成 1 份', body)
        self.assertIn('甲\n部分完成\n' + notice, body)
        self.assertNotIn('未发现问题', body)
        sheet = load_workbook(BytesIO(author_rows_xlsx(result['author_result']['shape'], rows, reader=False))).active
        self.assertTrue(any(notice in str(cell.value) for cell in sheet[2]))
        self.assertEqual((sheet[2][1].value, sheet[2][-1].value), ('部分完成', '部分完成'))

    def test_completion_keeps_partly_written_status_under_capacity_visibility(self):
        from app.services.runtime_limit_visibility import build_visibility

        e, result = synthetic_window_result('capacity')
        self.assertEqual(result['status'], 'success')
        c = build_visibility(report=result['output_object'], status=result['status'],
            trace=result['trace'], version=e.version)['result_completion']
        self.assertEqual((c['state'], c['label']), ('incomplete', '部分完成'))
        self.assertTrue(c['record_writing']['partial_delivery'])

    def test_batch_counts_partial_and_keeps_detail_reference_and_uncovered_scope(self):
        from app.services.batch_check_service import project_item
        from app.services.skill_result_view_service import project_batch_row

        e, result = synthetic_window_result()
        report = result['output_object']
        item = dict(item_index=0, encounter_id='e', version_id='v', child_run_id='run', status='success')
        child = dict(run_id='run', status='success', skill_version_snapshot_json=writing.encoded(e.version))
        projected = project_item(item, child, report)
        self.assertEqual((projected['status'], projected['execution_status']), ('partial', 'success'))
        self.assertEqual(projected['report_url'], '/skill-runs/run')
        self.assertTrue(any('病历较长，本次只读完了' in scope for scope in projected['unfinished_scope']))
        row = project_batch_row(dict(state='not_checked', execution_status='success',
            result_completion=projected['result_completion'], view=author_view(result['author_result'])), writing_batch=True)
        self.assertEqual((row['bucket'], row['display']), ('partial', '部分完成'))

    def test_partial_does_not_mask_cancellation_evidence_rejection_or_blocked_only(self):
        for case, status in [('cancelled', 'cancelled'), ('unknown', 'failed'), ('rejected', 'failed'), ('blocked', 'failed')]:
            with self.subTest(case=case):
                _, result = synthetic_window_result(case)
                self.assertEqual(result['status'], status)
                self.assertNotEqual(author_view(result['author_result'])['state_label'], '部分完成')

    def test_hidden_section_with_body_completes_when_the_report_has_deliverable_body(self):
        e, result = synthetic_window_result('hidden')
        w = result['output_object']['record_writing']
        handoff = next(s for s in w['sections'] if s['key'] == 'handoff')
        hidden = [s for s in e.segments if s['kind'] == 'claim' and s['section_key'] == 'handoff']
        self.assertTrue(hidden and all(s['status'] == 'blocked' for s in hidden))
        self.assertEqual((handoff['completed'], handoff['status']), (True, 'completed'))
        self.assertEqual(result['status'], 'success')
        self.assertTrue(w['completed'])
        completion = author_view(result['author_result'])['result_completion']
        self.assertEqual(completion['state'], 'complete')
        self.assertEqual(completion['label'], f"已完成，{completion['manual_count']} 处细节待核")
        self.assertEqual([(m['label'], m['reason']) for m in completion['manual']],
            [('场地交接', '标注的出处在本病历中不存在，已先隐去，请核对')])

    def test_hidden_section_of_only_punctuation_and_a_ref_stays_unwritten(self):
        e, result = synthetic_window_result('hidden_punct')
        w = result['output_object']['record_writing']
        handoff = next(s for s in w['sections'] if s['key'] == 'handoff')
        self.assertEqual((handoff['completed'], handoff['status']), (False, 'partial'))
        self.assertFalse(w['completed'])
        self.assertNotEqual(result['status'], 'success')

    def test_hidden_body_cannot_turn_a_failed_section_into_partial_delivery_without_deliverable_body(self):
        e, result = synthetic_window_result('hidden_shape')
        w = result['output_object']['record_writing']
        self.assertTrue(any(p.get('error') == writing.SECTION_SHAPE_ERROR for p in w['generation_parts']))
        claims = [s for s in e.segments if s['kind'] == 'claim']
        self.assertTrue(claims and all(s['status'] == 'blocked' for s in claims))
        self.assertFalse(any(s['completed'] for s in w['sections']))
        self.assertFalse(w['completed'])
        self.assertEqual(result['status'], 'failed')
        self.assertNotEqual(author_view(result['author_result'])['state_label'], '部分完成')

    def test_a_section_without_any_sentence_stays_pending(self):
        e, result = synthetic_window_result('vacuum')
        w = result['output_object']['record_writing']
        handoff = next(s for s in w['sections'] if s['key'] == 'handoff')
        self.assertEqual((handoff['completed'], handoff['status']), (False, 'pending'))
        self.assertTrue(all(s['completed'] for s in w['sections'] if s['key'] != 'handoff'))
        self.assertFalse(w['completed'])
        self.assertNotEqual(result['status'], 'success')

    def test_direct_section_writing_keeps_completing_an_all_hidden_section(self):
        from tests.unit.test_record_writing import engine, original

        e = engine([original('合成原文。')])
        e.generation_mode, e.section_requirements = 'sections', e.requirements()
        e.semantic_review = e.optional_missing_check = False
        wire = ['## 活动背景\n可核对的原文。[S1]', '## 票务安排\n。[S999]', '## 场地交接\n另有安排。[S999]']
        calls = []

        def model(messages, tools, **kwargs):
            calls.append(messages)
            e.budget.input_sent(messages)
            return dict(content=wire[len(calls) - 1], finish_reason='stop')

        e.call_model = model
        e.generate()
        with record_resolver(e):
            e.audit_prose()
        self.assertFalse(e.draft_batches)
        self.assertTrue(all(s['status'] == 'blocked' for s in e.segments
            if s['kind'] == 'claim' and s['section_key'] != 'context'))
        # Unchanged non-windowed rule: any hidden sentence with support text completes its section.
        self.assertEqual([s['completed'] for s in e.sections], [True, True, True])

    def test_hard_draft_failure_is_not_overwritten_by_a_later_chapter_timeout(self):
        e, result = synthetic_window_result('hard_then_capacity')
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error'], 'writing_source_changed')
        self.assertEqual(e.draft_windows[-1]['error'], 'writing_source_changed')
        self.assertFalse(e.generation_parts)
        self.assertNotEqual(author_view(result['author_result'])['state_label'], '部分完成')

    def test_only_cited_subheadings_are_not_readable_partial_delivery(self):
        e, result = synthetic_window_result('heading_only')
        self.assertTrue(e.prose)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error'], 'writing_draft_invalid')
        self.assertNotEqual(author_view(result['author_result'])['state_label'], '部分完成')


    def test_uncited_half_after_output_truncation_is_asked_once_and_only_the_answer_counts(self):
        e, result, calls = truncated_split_run({'S1': ['uncited', 'cited'], 'S2': ['cited']})
        self.assertEqual(draft_phases(calls), [('S1', 'S2'), ('S1',), ('S1',), ('S2',)])
        retry = calls[2][0]['content']
        self.assertIn(writing.DRAFT_CITATION_CORRECTION, retry)
        self.assertNotIn(writing.DRAFT_FORMAT_CORRECTION, retry)
        left = e.draft_windows[1]
        self.assertEqual(left['retry_of'], 1)
        self.assertEqual(len(left['attempts']), 2)
        self.assertTrue(left['attempts'][0]['uncited_after_truncation'])
        self.assertNotIn('uncited_after_truncation', left['attempts'][1])
        self.assertEqual(left['status'], 'processed')
        self.assertEqual([row['refs'] for rows in left['drafts'].values() for row in rows], [['S1']])
        self.assertNotIn(UNCITED, writing.encoded(e.draft_windows))
        for section in e.shape.sections:
            self.assertNotIn(UNCITED, writing.encoded(e.section_batches(section)))
        self.assertEqual(e.coverage.summary()['processed_chars'], e.manifest['total_chars'])
        saved = result['output_object']['record_writing']
        self.assertIsNone(saved['stop_reason'])
        self.assertEqual(saved['reading']['processed_chars'], e.manifest['total_chars'])

    def test_uncited_half_after_retry_is_left_unprocessed_as_output_truncated(self):
        for first in ('uncited', 'invalid'):
            with self.subTest(first=first):
                e, result, calls = truncated_split_run({'S1': [first, 'uncited'], 'S2': ['cited']})
                # No third request after a format retry or a citation retry.
                self.assertEqual(draft_phases(calls), [('S1', 'S2'), ('S1',), ('S1',), ('S2',)])
                left = e.draft_windows[1]
                self.assertEqual((left['status'], left['error']), ('failed', 'output_truncated'))
                self.assertNotIn('drafts', left)
                self.assertTrue(left['attempts'][1]['uncited_after_truncation'])
                self.assertEqual(e.draft_windows[2]['status'], 'processed')
                processed = e.coverage.summary()['processed_chars']
                self.assertEqual(processed, len('检验记录。'))
                saved = result['output_object']['record_writing']
                self.assertEqual(saved['stop_reason'], 'output_truncated')
                self.assertEqual(saved['reading']['processed_chars'], processed)
                self.assertNotIn(UNCITED, writing.encoded(saved))
                view = author_view(result['author_result'])
                completion = view['result_completion']
                self.assertNotEqual(completion['state'], 'complete')
                self.assertEqual(view['state_label'], '部分完成')
                self.assertIn('已送达但尚未整理', completion['record_writing']['reading_detail'])
                self.assertEqual(completion['record_writing']['reading']['processed_chars'], processed)

    def test_uncited_half_after_input_split_is_not_retried(self):
        e, result, calls = truncated_split_run({'S1': ['uncited'], 'S2': ['cited']}, parent_error='input_cap')
        self.assertEqual(draft_phases(calls), [('S1', 'S2'), ('S1',), ('S2',)])
        self.assertEqual(e.draft_windows[0]['error'], 'input_cap')
        left = e.draft_windows[1]
        self.assertEqual((left['status'], len(left['attempts'])), ('processed', 1))
        self.assertEqual(e.coverage.summary()['processed_chars'], e.manifest['total_chars'])

    def test_valid_empty_half_after_output_truncation_still_counts_without_retry(self):
        e, result, calls = truncated_split_run({'S1': ['empty'], 'S2': ['cited']})
        self.assertEqual(draft_phases(calls), [('S1', 'S2'), ('S1',), ('S2',)])
        left = e.draft_windows[1]
        self.assertEqual((left['status'], len(left['attempts']), left['drafts']), ('processed', 1, {}))
        self.assertEqual(e.coverage.summary()['processed_chars'], e.manifest['total_chars'])
        self.assertIsNone(result['output_object']['record_writing']['stop_reason'])

    def test_retry_without_budget_keeps_the_verified_half(self):
        e, result, calls = truncated_split_run({'S1': ['cited'], 'S2': ['uncited', 'cited']},
            deny_correction='cumulative_input_cap')
        self.assertEqual(draft_phases(calls), [('S1', 'S2'), ('S1',), ('S2',)])
        left, right = e.draft_windows[1:]
        self.assertEqual(left['status'], 'processed')
        self.assertEqual(right['correction_not_sent'], 'cumulative_input_cap')
        self.assertEqual((right['status'], right['error'], len(right['attempts'])),
            ('failed', 'cumulative_input_cap', 1))
        self.assertEqual(e.coverage.summary()['processed_chars'], len('用药记录。'))
        saved = result['output_object']['record_writing']
        self.assertIn('用药记录', saved['prose'])
        self.assertNotIn(UNCITED, writing.encoded(saved))
        self.assertEqual(author_view(result['author_result'])['state_label'], '部分完成')

    def test_uncited_truncation_child_uses_only_deterministic_facts(self):
        parent = [dict(index=1, error='output_truncated')]
        uncited = {'context': [dict(text='占位。', refs=[])]}
        cited = {'context': [dict(text='占位。', refs=[]), dict(text='正文。', refs=['S1'])]}
        invalid = [dict(code='draft_source_invalid', text='错。', refs=['S9'])]
        check = writing.uncited_truncation_child
        self.assertTrue(check(parent, 1, uncited, []))
        self.assertTrue(check(parent, 1, {}, invalid))
        self.assertFalse(check(parent, 1, cited, []))
        self.assertFalse(check(parent, 1, {}, []))
        self.assertFalse(check(parent, 1, {'context': []}, []))
        self.assertFalse(check(parent, None, uncited, []))
        self.assertFalse(check([dict(index=1, error='input_cap')], 1, uncited, []))
        self.assertFalse(check([dict(index=1)], 1, uncited, []))

if __name__ == '__main__':
    unittest.main()
