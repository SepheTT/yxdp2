"""Draft windows ask again on broken JSON instead of trusting a local repair.

Synthetic same-shape samples only. No DB, external transport or real model.
"""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from app.services.material_blocks import record_writing as writing, report_json
from app.services.skill_result_view_service import author_view
from app.services.tool_loop_budget import ToolLoopBudgetExceeded
from tests.unit import test_record_writing_window_recovery as recovery
from tests.unit.test_record_writing import record_resolver
from tests.unit.test_record_writing_window_recovery import window_engine


# The model forgot to close a section, so the next section key ends up inside
# a string of the previous one. Local repair returns valid JSON with the wrong
# section ownership (the next key and its text become a paragraph of "context").
SWALLOWED = {
    'missing_bracket_keep_comma': '{"sections":{"context":["基线：男性。[S1]","初始监护计划。",\n'
        '"ticketing": [\n"11-19：胸闷好转。[S1]"\n]}}',
    'missing_bracket_and_comma': '{"sections":{"context":["基线。[S1]","计划。"\n"ticketing": [\n"好转。[S1]"\n]}}',
    'unclosed_table_string': '{"sections":{"context":["| 药 | 依据 |\n| 美罗培南 | 1g [S1] |\n],\n'
        '"ticketing": [\n"风险。[S1]"\n]}}',
    'inner_quote_and_missing_bracket': '{"sections":{"context":["医嘱写"慎用"，需核对。[S1]"\n'
        '"ticketing": ["变化。[S1]"]}}',
}
# Broken JSON that local repair used to fix correctly; it now costs one format retry.
REPAIRABLE = {
    'inner_ascii_quote': '{"sections":{"context":["患者说"不舒服"，需核对。[S1]"]}}',
    'missing_comma_between_sections': '{"sections":{"context":["甲。[S1]"] "ticketing":["乙。[S1]"]}}',
}
VALID = writing.encoded(dict(sections=dict(context=['用药记录。[S1]'], ticketing=['复查记录。[S1]'])))


def one_window(first, second=VALID):
    e = window_engine(['用药记录。'])
    calls = []

    def model(messages, tools, **kwargs):
        e.budget.input_sent(messages)
        calls.append(deepcopy(messages))
        return dict(content=first if len(calls) == 1 else second, finish_reason='stop')

    e.call_model = model
    return e, calls


class DraftNoLocalRepairTests(unittest.TestCase):
    def test_strict_failure_raises_without_calling_repair_and_keeps_diagnostics(self):
        for name, raw in {**SWALLOWED, **REPAIRABLE}.items():
            with self.subTest(name=name):
                audit = {}
                with patch.object(report_json, 'repair', wraps=report_json.repair) as repair:
                    with self.assertRaises(json.JSONDecodeError):
                        writing.unique_object(raw, audit=audit, repair=False)
                    repair.assert_not_called()
                self.assertTrue(audit)
                self.assertNotIn('repair_actions', audit)

    def test_default_callers_still_repair(self):
        # Shows why the draft path must not repair: the swallowed samples come
        # back valid with the next section folded into "context".
        for raw in SWALLOWED.values():
            if (result := writing.unique_object(raw)) is not None:
                self.assertNotIn('ticketing', result['sections'])
        self.assertEqual(writing.unique_object(REPAIRABLE['missing_comma_between_sections']),
            dict(sections=dict(context=['甲。[S1]'], ticketing=['乙。[S1]'])))
        e = window_engine(['合成原文。'])
        self.assertEqual(e.object(dict(content=REPAIRABLE['inner_ascii_quote']), 'support_review:0'),
            dict(sections=dict(context=['患者说"不舒服"，需核对。[S1]'])))
        self.assertEqual(e.steps[-1]['phase'], 'support_review:0')

    def test_valid_draft_parses_unchanged_in_one_request(self):
        e, calls = one_window(VALID)
        with patch.object(report_json, 'repair') as repair:
            e.generate_draft(e.draft_batches[0], None)
        repair.assert_not_called()
        window = e.draft_windows[0]
        self.assertEqual((len(calls), window['status'], len(window['attempts'])), (1, 'processed', 1))
        self.assertEqual({k: [c['text'] for c in v] for k, v in window['drafts'].items()},
            dict(context=['用药记录。[S1]'], ticketing=['复查记录。[S1]']))

    def test_broken_draft_is_asked_again_and_only_the_valid_answer_counts(self):
        for name, raw in {**SWALLOWED, **REPAIRABLE}.items():
            with self.subTest(name=name):
                e, calls = one_window(raw)
                with patch.object(report_json, 'repair') as repair:
                    e.generate_draft(e.draft_batches[0], None)
                repair.assert_not_called()
                window = e.draft_windows[0]
                self.assertEqual(len(calls), 2)
                self.assertIn(writing.DRAFT_FORMAT_CORRECTION, calls[1][0]['content'])
                self.assertEqual([a.get('shape_error') for a in window['attempts']], ['json_syntax', None])
                self.assertEqual(window['status'], 'processed')
                self.assertEqual(sorted(window['drafts']), ['context', 'ticketing'])
                self.assertFalse(any('ticketing' in c['text'] for v in window['drafts'].values() for c in v))
                json_steps = [s for s in e.steps if s['step'] == 'record_writing_json']
                self.assertEqual([s['phase'] for s in json_steps], ['draft'])
                self.assertNotIn('repair_actions', json_steps[0])
                self.assertEqual(e.coverage.summary()['processed_chars'], e.manifest['total_chars'])

    def test_broken_retry_leaves_the_window_unprocessed_without_a_third_request(self):
        for name, raw in {**SWALLOWED, **REPAIRABLE}.items():
            with self.subTest(name=name):
                e, calls = one_window(raw, raw)
                with self.assertRaisesRegex(ValueError, writing.DRAFT_SHAPE_ERROR):
                    e.generate_draft(e.draft_batches[0], None)
                window = e.draft_windows[0]
                self.assertEqual(len(calls), 2)
                self.assertEqual((window['status'], window['error']), ('failed', writing.DRAFT_SHAPE_ERROR))
                self.assertEqual([a['shape_error'] for a in window['attempts']], ['json_syntax'] * 2)
                self.assertNotIn('drafts', window)
                self.assertEqual(e.coverage.summary()['processed_chars'], 0)

    def test_retry_refused_by_budget_is_not_sent_and_not_processed(self):
        for name, raw in {**SWALLOWED, **REPAIRABLE}.items():
            with self.subTest(name=name):
                e, calls = one_window(raw)
                e.draft_limit = lambda size: 'cumulative_input_cap'
                with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'cumulative_input_cap'):
                    e.generate_draft(e.draft_batches[0], None)
                window = e.draft_windows[0]
                self.assertEqual(len(calls), 1)
                self.assertEqual(window['correction_not_sent'], 'cumulative_input_cap')
                self.assertEqual((window['status'], window['error']), ('failed', 'cumulative_input_cap'))
                self.assertEqual(e.coverage.summary()['processed_chars'], 0)

    def run_two_windows(self, first_window, second_window):
        """Window S1 answers first_window in order; window S2 raises or answers second_window."""
        texts = ['用药记录。', '检验记录。']
        e = window_engine(texts)
        answers = list(first_window)

        def model(messages, tools, **kwargs):
            body = json.loads(messages[1]['content'])
            if 'drafts' in body:
                e.budget.input_sent(messages)
                return dict(content='## ' + body['sections'][0]['title'] + '\n' + body['drafts'][0],
                    finish_reason='stop')
            ref = body['materials'][0]['ref']
            if ref == 'S2' and isinstance(second_window, BaseException):
                raise second_window
            e.budget.input_sent(messages)
            return dict(content=answers.pop(0) if ref == 'S1' else second_window, finish_reason='stop')

        def original_report(conn, run_id, draft, registry, **kwargs):
            return dict(output_object=deepcopy(draft), output='', audit=dict(rejections=[]), warnings=[])

        e.call_model, e.prepare = model, lambda: e.draft_batches
        e.save = lambda: writing.RecordWriting.save(e)
        with record_resolver(e), patch('app.services.material_blocks.transaction.validate_report',
                side_effect=original_report):
            result = e.run()
        return e, result

    def test_retry_spent_budget_then_next_window_cannot_send_is_partial_and_honest(self):
        raw = SWALLOWED['missing_bracket_keep_comma']
        e, result = self.run_two_windows([raw, VALID], ToolLoopBudgetExceeded('cumulative_input_cap'))
        first, second = e.draft_windows
        self.assertEqual([a.get('shape_error') for a in first['attempts']], ['json_syntax', None])
        self.assertEqual(first['status'], 'processed')
        self.assertEqual((second['status'], second['error']), ('failed', 'cumulative_input_cap'))
        processed = e.coverage.summary()['processed_chars']
        self.assertEqual(processed, len('用药记录。'))
        saved = result['output_object']['record_writing']
        self.assertEqual(saved['stop_reason'], 'cumulative_input_cap')
        self.assertEqual(saved['reading']['processed_chars'], processed)
        self.assertNotIn('胸闷好转', writing.encoded(saved))
        view = author_view(result['author_result'])
        self.assertEqual(view['state_label'], '部分完成')
        self.assertNotEqual(view['result_completion']['state'], 'complete')

    def test_broken_retry_with_nothing_deliverable_fails_instead_of_partial(self):
        raw = SWALLOWED['missing_bracket_keep_comma']
        e, result = self.run_two_windows([raw, raw], ToolLoopBudgetExceeded('cumulative_input_cap'))
        self.assertEqual(e.draft_windows[0]['error'], writing.DRAFT_SHAPE_ERROR)
        self.assertEqual(e.coverage.summary()['processed_chars'], 0)
        self.assertEqual(result['status'], 'failed')
        self.assertNotEqual(author_view(result['author_result'])['state_label'], '部分完成')


@unittest.skipUnless(hasattr(writing, 'uncited_truncation_child') and hasattr(recovery, 'truncated_split_run'),
    'needs the output-truncation retry (uncited half after split)')
class DraftNoLocalRepairWithTruncationRetryTests(unittest.TestCase):
    # Same shape as SWALLOWED, keyed so a local repair would have produced a
    # cited "context" paragraph and counted the half as processed.
    BROKEN = '{"sections":{"context":["用药记录。[S1]"\n"ticketing": ["用药记录。[S1]"]}}'

    def run_split(self, answers):
        with patch.object(recovery, 'INVALID_JSON', self.BROKEN):
            return recovery.truncated_split_run(answers)

    def assert_left_half_unprocessed(self, e, result, calls):
        self.assertEqual(recovery.draft_phases(calls), [('S1', 'S2'), ('S1',), ('S1',), ('S2',)])
        left = e.draft_windows[1]
        self.assertEqual(left['status'], 'failed')
        self.assertNotIn('drafts', left)
        self.assertEqual(e.draft_windows[2]['status'], 'processed')
        self.assertEqual(e.coverage.summary()['processed_chars'], len('检验记录。'))
        self.assertEqual(author_view(result['author_result'])['state_label'], '部分完成')
        return left

    def test_format_failure_then_uncited_retry_sends_no_third_request(self):
        e, result, calls = self.run_split({'S1': ['invalid', 'uncited'], 'S2': ['cited']})
        left = self.assert_left_half_unprocessed(e, result, calls)
        self.assertEqual(left['error'], 'output_truncated')
        self.assertEqual(left['attempts'][0]['shape_error'], 'json_syntax')
        self.assertTrue(left['attempts'][1]['uncited_after_truncation'])

    def test_uncited_then_format_failure_on_retry_sends_no_third_request(self):
        e, result, calls = self.run_split({'S1': ['uncited', 'invalid'], 'S2': ['cited']})
        left = self.assert_left_half_unprocessed(e, result, calls)
        self.assertEqual(left['error'], writing.DRAFT_SHAPE_ERROR)
        self.assertTrue(left['attempts'][0]['uncited_after_truncation'])
        self.assertEqual(left['attempts'][1]['shape_error'], 'json_syntax')


if __name__ == '__main__':
    unittest.main()
