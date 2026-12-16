"""Draft answers with unclosed section arrays are read back in the model's own order.

Synthetic, de-identified samples of the shapes the local model wrote (VERIFY-1641,
replays r1/c1/v1). No DB, external transport or real model.
"""
from tests.support import test_env  # noqa: F401

import json
import time
import unittest
from unittest.mock import patch

from app.services.check_result_completion import _writing_window_coverage
from app.services.material_blocks import record_writing as writing
from app.services.tool_loop_budget import ToolLoopBudgetExceeded
from tests.unit import test_record_writing_window_recovery as recovery
from tests.unit.test_record_writing_draft_no_repair import SWALLOWED, VALID, one_window
from tests.unit.test_record_writing_zero_draft_supplement import supplement_calls, supplement_run, writing_of

KEYS = ['context', 'ticketing', 'handoff']
read = writing.read_draft_json
Unreadable = writing.DraftJsonUnreadable

# One frozen sample per object category (R16): the reader looks only at structure.
CATEGORIES = {
    'medication': ['入院后停用阿司匹林，改为吲哚布芬。[S1]', '11-21 加用阿莫西林胶囊。[S2]',
        '| 药品 | 变化 |\n|---|---|\n| 呋塞米 | 减量 |'],
    'billing': ['住院费用清单列出注射用头孢曲松 7 日。[S1]', '医保目录限定：限重症感染。[S2]',
        '| 项目 | 金额 |\n|---|---|\n| 床位费 | 120 |'],
    'lab': ['NT-proBNP 由 5010 降至 892 pg/mL。[S1]', '血钾 3.2 mmol/L，偏低。[S2]',
        '| 项目 | 结果 |\n|---|---|\n| 肌酐 | 100 |'],
}


def q(text):
    return json.dumps(text, ensure_ascii=False)


def r1_shape(a, b, c):
    """Two arrays left open before the next key; the last table string never closed, then two real braces."""
    return ('{\n"sections": {\n"context": [\n' + q(a) + ',\n"ticketing": [\n' + q(b)
        + ',\n"handoff": [\n' + q(c)[:-1] + '\n}\n}')


def c1_shape(a, b, c):
    """Mixed: some arrays closed, some left open before the next key or the closing brace."""
    return ('{\n"sections": {\n"context": [\n' + q(a) + ',\n"ticketing": [\n' + q(b) + ',\n' + q(b)
        + '\n],\n"handoff": [\n' + q(c) + '\n}\n}')


def v1_shape(a, b, c):
    """Every array left open, a literal line break kept in a closed string, one surplus brace."""
    return ('{\n"sections": {\n"context": [\n' + q(a) + ',\n"ticketing": [\n' + q(b)
        + ',\n"handoff": [\n"' + c + '"\n}\n}\n}')


class DraftReaderTests(unittest.TestCase):
    def test_observed_shapes_read_back_in_answer_order_for_three_object_categories(self):
        for category, (a, b, c) in CATEGORIES.items():
            for name, shape, want in (
                    ('r1', r1_shape, dict(context=[a], ticketing=[b], handoff=[c])),
                    ('c1', c1_shape, dict(context=[a], ticketing=[b, b], handoff=[c])),
                    ('v1', v1_shape, dict(context=[a], ticketing=[b], handoff=[c]))):
                with self.subTest(category=category, shape=name):
                    raw = shape(a, b, c)
                    with self.assertRaises(json.JSONDecodeError):
                        json.loads(raw)
                    got, notes = read(raw, KEYS)
                    self.assertEqual(got, dict(sections=want))
                    self.assertGreater(notes['closed_arrays'], 0)
        self.assertEqual(read(r1_shape(*CATEGORIES['lab']), KEYS)[1],
            dict(closed_arrays=3, closed_final_string=1, trailing_closers=0))
        self.assertEqual(read(v1_shape(*CATEGORIES['lab']), KEYS)[1]['trailing_closers'], 1)

    def test_valid_drafts_read_like_json_and_any_dropped_bracket_keeps_ownership(self):
        for category, (a, b, c) in CATEGORIES.items():
            want = dict(sections=dict(context=[a, b], ticketing=[c], handoff=[b]))
            for indent in (None, 1):
                raw = json.dumps(want, ensure_ascii=False, indent=indent)
                self.assertEqual(read(raw, KEYS), (want, dict(closed_arrays=0, closed_final_string=0,
                    trailing_closers=0)))
                closers = [i for i, ch in enumerate(raw) if ch == ']' and raw[i-1] in '"\n ']
                self.assertEqual(len(closers), 3)
                for i in closers:
                    with self.subTest(category=category, indent=indent, at=i):
                        self.assertEqual(read(raw[:i] + raw[i+1:], KEYS)[0], want)
                both = ''.join(ch for i, ch in enumerate(raw) if i not in closers)
                self.assertEqual(read(both, KEYS)[0], want)

    def test_a_section_key_written_as_a_paragraph_refuses_the_answer(self):
        cases = {
            'missing_bracket': '{"sections":{"context":["甲[S1]","ticketing","乙[S2]"}}',
            'surplus_brace': '{"sections":{"context":["甲[S1]","ticketing","乙[S2]"]}}}',
            'string_value': '{"sections":{"context":"ticketing","handoff":["乙[S2]"]}}}',
            'literal_line_break': '{"sections":{"context":["甲\n[S1]","handoff"\n}}',
            'before_open_key': '{"sections":{"context":["甲[S1]","ticketing",\n"handoff": ["乙[S2]"}}',
        }
        for name, raw in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(json.JSONDecodeError):
                    json.loads(raw)
                with self.assertRaises(Unreadable) as caught:
                    read(raw, KEYS)
                self.assertEqual(caught.exception.code, 'section_key_as_paragraph')

    def test_prose_naming_keys_with_escapes_and_json_examples_is_kept_verbatim(self):
        paragraphs = ['本节对应 ticketing 一栏，"context": [ 只是举例。[S1]', '医嘱写"慎用"，路径 C:\\temp\\a。[S2]',
            '示例 {"a": [1, 2]} 与 ] , } 符号。[S1]', 'handoff']
        a, b, c, _ = paragraphs
        raw = ('{"sections":{"context":[' + q(a) + ',' + q(b) + ',\n"ticketing":[' + q(c) + '\n}}')
        got, _ = read(raw, KEYS)
        self.assertEqual(got, dict(sections=dict(context=[a, b], ticketing=[c])))
        self.assertIn('\\"慎用\\"', raw)

    def test_truncated_endings_are_refused_and_no_brace_is_ever_supplied(self):
        cases = {
            'no_closing_quote_at_eof': '{"sections":{"context":["甲[S1]',
            'only_a_line_break': '{"sections":{"context":["甲[S1]\n',
            'one_brace': '{"sections":{"context":["甲[S1]\n}',
            'bracket_and_one_brace': '{"sections":{"context":["甲[S1]\n]\n}',
            'no_line_end_before_closers': '{"sections":{"context":["甲[S1]}}',
            'string_value_with_bracket': '{"sections":{"context":"甲[S1]\n]\n}\n}',
        }
        for name, raw in cases.items():
            with self.subTest(name=name), self.assertRaises(Unreadable):
                read(raw, KEYS)
        self.assertEqual(read('{"sections":{"context":["甲[S1]\n}\n}', KEYS)[0],
            dict(sections=dict(context=['甲[S1]'])))
        self.assertEqual(read('{"sections":{"context":"甲[S1]\n}\n}', KEYS)[0],
            dict(sections=dict(context='甲[S1]')))
        full = r1_shape(*CATEGORIES['medication'])
        for end in range(len(full) - 1):
            prefix = full[:end]
            if prefix.rstrip(' \n') == full.rstrip(' \n'):
                continue
            with self.subTest(end=end), self.assertRaises(Unreadable):
                read(prefix, KEYS)

    def test_crlf_line_end_closes_the_final_string_like_lf(self):
        for eol in ('\n', '\r\n'):
            with self.subTest(eol=repr(eol)):
                # A section key left as the final paragraph is refused either way.
                for raw in ('{"sections":{"context":["ticketing' + eol + ']}}',
                            '{"sections":{"context":["甲[S1]","ticketing' + eol + '}' + eol + '}'):
                    with self.assertRaises(Unreadable) as caught:
                        read(raw, KEYS)
                    self.assertEqual(caught.exception.code, 'section_key_as_paragraph')
                # A normal paragraph ending in [S1] comes back byte for byte, without the CR.
                for raw in ('{"sections":{"context":["甲[S1]' + eol + ']}}',
                            '{"sections":{"context":["甲[S1]' + eol + '}' + eol + '}',
                            '{"sections":{"context":"甲[S1]' + eol + '}' + eol + '}'):
                    got, notes = read(raw, KEYS)
                    self.assertIn(got['sections']['context'], (['甲[S1]'], '甲[S1]'))
                    self.assertEqual(notes['closed_final_string'], 1)

    def test_a_bracket_alone_on_the_last_line_is_read_as_the_array_closer(self):
        # Ambiguous by structure alone (an unfinished [S1 or a closed array); recorded as-is:
        # the bracket closes the array and the paragraph keeps "[S1" without a citation.
        got, _ = read('{"sections":{"context":["甲[S1\n]\n}}', KEYS)
        self.assertEqual(got, dict(sections=dict(context=['甲[S1'])))

    def test_other_broken_shapes_still_go_to_the_format_retry(self):
        cases = dict(SWALLOWED, **{
            'unknown_key_in_array': '{"sections":{"context":["甲",\n"其他":["乙"]}}',
            'unknown_section': '{"sections":{"其他":["甲"]}}}',
            'duplicate_key': '{"sections":{"context":["甲"],"context":["乙"]}}}',
            'duplicate_through_open_array': '{"sections":{"context":["甲",\n"context":["乙"]}}',
            'key_first_in_array': '{"sections":{"context":[\n"ticketing":["乙"]}}',
            'two_paragraphs_without_comma': '{"sections":{"context":["甲"\n"乙"]}}',
            'code_fence': '```json\n{"sections":{}}\n```',
            'extra_top_key': '{"sections":{},"note":"x"}',
            'trailing_text': '{"sections":{"context":["甲"]}} 以上',
            'unclosed_before_next_key': '{"sections":{"context":["| a |\n],\n"ticketing":["乙"]}}',
            'not_text': None,
        })
        for name, raw in cases.items():
            with self.subTest(name=name), self.assertRaises(Unreadable):
                read(raw, KEYS)

    def test_scan_time_grows_linearly_with_blank_lines(self):
        def answer(n):
            blank = ' \n' * n
            return ('{"sections":{' + blank + '"context":[' + blank + q('甲' + '\n\n' * n + '乙') + ','
                + blank + '"ticketing":[' + blank + '"丙' + '\n \n' * n + '\n' + blank + '}' + blank + '}' + blank)

        def seconds(n):
            raw = answer(n)
            started = time.perf_counter()
            got, _ = read(raw, KEYS)
            self.assertEqual(sorted(got['sections']), ['context', 'ticketing'])
            return time.perf_counter() - started, len(raw)

        small, small_len = seconds(20000)
        large, large_len = seconds(160000)
        self.assertGreater(large_len, 7 * small_len)
        # Quadratic work would be ~64x; allow generous noise above linear.
        self.assertLess(large, max(small, 0.005) * 24)
        self.assertLess(large, 2.0)


def steps_named(e, name):
    return [s for s in e.steps if s['step'] == name]


class DraftReaderEngineTests(unittest.TestCase):
    SHAPE = '{"sections":{"context":["用药记录。[S1]",\n"ticketing": [\n"复查记录。[S1]"\n}}'

    def test_recovered_draft_is_processed_in_one_request_with_its_original_hash(self):
        e, calls = one_window(self.SHAPE)
        with patch.object(writing, 'read_draft_json', wraps=writing.read_draft_json) as reader:
            e.generate_draft(e.draft_batches[0], None)
        self.assertEqual(reader.call_args.args[1], ['context', 'ticketing', 'handoff'])
        window = e.draft_windows[0]
        self.assertEqual((len(calls), window['status'], len(window['attempts'])), (1, 'processed', 1))
        self.assertEqual({k: [c['text'] for c in v] for k, v in window['drafts'].items()},
            dict(context=['用药记录。[S1]'], ticketing=['复查记录。[S1]']))
        self.assertEqual(window['attempts'][0]['json_recovered'],
            dict(closed_arrays=2, closed_final_string=0, trailing_closers=0))
        self.assertNotIn('shape_error', window['attempts'][0])
        self.assertEqual(window['response_hash'], writing._support_hash(self.SHAPE))
        self.assertEqual(window['drafts_hash'], writing._support_hash(window['drafts']))
        parse, = steps_named(e, 'record_writing_json')
        self.assertEqual(parse['error_message'], "Expecting ',' delimiter")
        recovered, = steps_named(e, 'record_writing_json_recovery')
        self.assertEqual(recovered['status'], 'recovered')
        self.assertNotIn('用药', writing.encoded(e.steps))

    def test_outer_recovery_keeps_all_paragraphs_and_the_original_response_hash(self):
        # D1's two EOF shapes had 5 arrays / 25 strings and 1 array / 6 strings.
        # M1's six-array shape is compatible with an exact fence.
        for category, (a, b, table) in CATEGORIES.items():
            keys = KEYS + ['detail', 'review', 'summary']
            for method, counts in (
                    ('missing_root_closer', [5] * 5),
                    ('missing_root_closer', [6]),
                    ('json_fence', [1] * 6)):
                with self.subTest(category=category, method=method, counts=counts):
                    sections = {key: [a, b, '原文「双引号」及"直引号"。[S1]', a, b, a][:count]
                        for key, count in zip(keys, counts)}
                    sections[keys[0]][-1] = table + ' [S1]'
                    full = writing.encoded(dict(sections=sections))
                    if method == 'json_fence':
                        raw = '```json\r\n' + full + '\r\n```\r\n'
                    else:
                        raw = full[:-1] + '\n\t'
                    e, calls = one_window(raw)
                    batch = e.draft_batches[0]
                    batch['body']['sections'] = [{'key': key} for key in keys]
                    with self.assertRaises(json.JSONDecodeError):
                        writing.unique_object(raw, repair=False)
                    with self.assertRaises(Unreadable):
                        read(raw, keys)
                    with patch.object(e, 'draft_claims', wraps=e.draft_claims) as claims:
                        e.generate_draft(batch, None)
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(claims.call_args.args[:2], (dict(sections=sections), {'S1'}))
                    window = e.draft_windows[0]
                    self.assertEqual(window['response_hash'], writing._support_hash(raw))
                    self.assertEqual(window['attempts'][0]['json_recovered'], {'envelope': method})
                    self.assertEqual(window['status'], 'processed')
                    self.assertNotIn(a, writing.encoded(e.steps))

    def test_outer_recovery_rejects_ambiguous_or_incomplete_answers(self):
        valid = '{"sections":{"context":["甲。[S1]"]}}'
        cases = (
            '{"sections":{"unknown":["甲"]}',
            '{"sections":{"context":["甲"],"context":["乙"]}',
            valid[:-2],
            valid[:-1] + '{"sections":{}}',
            valid[:-1] + '附注',
            '{"sections":{"context":["甲]}',
            '{"sections":{"context":["甲"}',
            '{"sections":{"context":[NaN]}',
            '```json ' + valid + '\n```',
            '```json\n' + valid + '\n``` end',
            '首语\n```json\n' + valid + '\n```',
            '```json\n' + valid[:-1] + '\n```',
            '```json\n' + valid + ' {}\n```',
        )
        for raw in cases:
            with self.subTest(raw=raw):
                e, calls = one_window(raw)
                e.generate_draft(e.draft_batches[0], None)
                self.assertEqual(len(calls), 2)
                self.assertNotIn('json_recovered', e.draft_windows[0]['attempts'][0])

    def test_strictly_valid_answer_with_a_key_as_paragraph_never_reaches_the_reader(self):
        raw = '{"sections":{"context":["用药记录。[S1]","ticketing"]}}'
        e, calls = one_window(raw)
        with patch.object(writing, 'read_draft_json') as reader:
            e.generate_draft(e.draft_batches[0], None)
        reader.assert_not_called()
        self.assertEqual((len(calls), e.draft_windows[0]['status']), (1, 'processed'))
        self.assertEqual(steps_named(e, 'record_writing_json_recovery'), [])

    def test_draft_claims_still_check_recovered_sources(self):
        e, calls = one_window('{"sections":{"context":["外窗出处。[S9]",\n"ticketing": ["复查记录。[S1]"\n}}')
        e.generate_draft(e.draft_batches[0], None)
        window = e.draft_windows[0]
        self.assertEqual(len(calls), 1)
        self.assertEqual(window['drafts']['context'], [])
        self.assertEqual([d['code'] for d in window['diagnostics']], ['draft_source_invalid'])

    def test_refused_answer_then_recovered_retry_uses_the_one_correction(self):
        e, calls = one_window(SWALLOWED['inner_quote_and_missing_bracket'], self.SHAPE)
        e.generate_draft(e.draft_batches[0], None)
        window = e.draft_windows[0]
        self.assertEqual(len(calls), 2)
        self.assertIn(writing.DRAFT_FORMAT_CORRECTION, calls[1][0]['content'])
        self.assertEqual(window['attempts'][0]['shape_error'], 'json_syntax')
        self.assertIn('json_recovered', window['attempts'][1])
        self.assertEqual(window['status'], 'processed')
        self.assertEqual([s['status'] for s in steps_named(e, 'record_writing_json_recovery')],
            ['refused', 'recovered'])
        self.assertEqual(steps_named(e, 'record_writing_json_recovery')[0]['code'], 'unexpected_token')

    def test_refused_twice_sends_no_third_request(self):
        raw = SWALLOWED['inner_quote_and_missing_bracket']
        e, calls = one_window(raw, raw)
        with self.assertRaisesRegex(ValueError, writing.DRAFT_SHAPE_ERROR):
            e.generate_draft(e.draft_batches[0], None)
        self.assertEqual(len(calls), 2)
        self.assertEqual(e.draft_windows[0]['status'], 'failed')

    def test_length_finish_never_reaches_either_reader(self):
        e = recovery.window_engine(['用药记录。'])

        def model(messages, tools, **kwargs):
            e.budget.input_sent(messages)
            return dict(content='{"sections":{"context":["甲。[S1]"]}', finish_reason='length')

        e.call_model = model
        with (
            patch.object(writing, 'read_draft_json') as reader,
            patch.object(writing, 'read_draft_envelope') as envelope,
            self.assertRaisesRegex(ToolLoopBudgetExceeded, 'output_truncated'),
        ):
            e.generate_draft(e.draft_batches[0], None)
        reader.assert_not_called()
        envelope.assert_not_called()
        window = e.draft_windows[0]
        self.assertEqual((window['status'], window['error']), ('failed', 'output_truncated'))
        self.assertNotIn('drafts', window)

    def test_outer_change_requires_stop(self):
        e, calls = one_window('{"sections":{"context":["甲。[S1]"]}')
        call = e.call_model
        e.call_model = lambda *a, **kw: {**call(*a, **kw), 'finish_reason': None}
        e.generate_draft(e.draft_batches[0], None)
        self.assertEqual(len(calls), 2)
        self.assertNotIn('json_recovered', e.draft_windows[0]['attempts'][0])


@unittest.skipUnless(hasattr(recovery, 'truncated_split_run'), 'needs the output-truncation split')
class DraftReaderWithTruncationTests(unittest.TestCase):
    # Recoverable, but no source: the truncated half must still be asked for citations once.
    RECOVERABLE_UNCITED = '{"sections":{"context":["' + recovery.UNCITED + '",\n"ticketing": ["' + recovery.UNCITED + '"\n}}'

    def run_split(self, answers):
        with patch.object(recovery, 'INVALID_JSON', self.RECOVERABLE_UNCITED):
            return recovery.truncated_split_run(answers)

    def test_recovered_uncited_half_gets_the_citation_retry(self):
        e, result, calls = self.run_split({'S1': ['invalid', 'cited'], 'S2': ['cited']})
        self.assertEqual(recovery.draft_phases(calls), [('S1', 'S2'), ('S1',), ('S1',), ('S2',)])
        left = e.draft_windows[1]
        self.assertTrue(left['attempts'][0]['uncited_after_truncation'])
        self.assertIn('json_recovered', left['attempts'][0])
        self.assertEqual(left['status'], 'processed')

    def test_recovered_uncited_twice_sends_no_third_request(self):
        e, result, calls = self.run_split({'S1': ['invalid', 'invalid'], 'S2': ['cited']})
        self.assertEqual(recovery.draft_phases(calls), [('S1', 'S2'), ('S1',), ('S1',), ('S2',)])
        left = e.draft_windows[1]
        self.assertEqual((left['status'], left['error']), ('failed', 'output_truncated'))
        self.assertNotIn('drafts', left)


class DraftReaderSupplementAndSealTests(unittest.TestCase):
    def test_recovered_first_round_is_sealed_and_read_back(self):
        first = lambda ref: '{"sections":{"context":["用药记录。[' + ref + ']",\n"ticketing": ["收费记录。[' + ref + ']"\n}}'
        e, result, calls, _ = supplement_run(lambda ref, _: '{"sections":{"handoff":[]}}', first=first)
        rw = writing_of(result)
        for window in rw['draft_windows'][:2]:
            self.assertEqual(window['status'], 'processed')
            self.assertIn('json_recovered', window['attempts'][0])
            self.assertEqual(window['drafts_hash'], writing._support_hash(window['drafts']))
        self.assertEqual(len([c for c in calls if writing.DRAFT_FORMAT_CORRECTION in c[0]['content']]), 0)
        self.assertTrue(_writing_window_coverage(rw, rw['reading'], compact=True))
        self.assertTrue(writing.writing_checkpoint_valid(rw, run_id='run'))

    def test_recovered_supplement_keeps_only_cited_target_rows(self):
        answer = lambda ref, _: ('{"sections":{"ticketing":["补充整理。[' + ref + ']","无出处的一句。",\n'
            '"handoff": ["交接整理。[' + ref + ']"\n}}')
        e, result, calls, _ = supplement_run(answer)
        rw = writing_of(result)
        self.assertEqual(rw['supplement']['status'], 'processed')
        for window in rw['draft_windows'][2:]:
            self.assertIn('json_recovered', window['attempts'][0])
            self.assertEqual(window['drafts_hash'], writing._support_hash(window['drafts']))
        staged = e.draft_windows[2]
        self.assertEqual({k: [r['text'] for r in v] for k, v in staged['drafts'].items()},
            dict(ticketing=['补充整理。[S1]'], handoff=['交接整理。[S1]']))
        self.assertIn('supplement_uncited_dropped', [d['code'] for d in staged['diagnostics']])
        self.assertTrue(writing.writing_checkpoint_valid(rw, run_id='run'))

    def test_supplement_reader_uses_the_request_keys_only(self):
        # The supplement request declares only the missing tail; a broken answer naming
        # an already drafted section is not read back but asked again.
        seen = []

        def answer(ref, calls):
            seen.append(ref)
            if seen.count(ref) == 1:
                return '{"sections":{"context":["重复。[' + ref + ']",\n"ticketing": ["补充整理。[' + ref + ']"\n}}'
            return '{"sections":{"ticketing":["补充整理。[' + ref + ']"],"handoff":["交接。[' + ref + ']"]}}'
        e, result, calls, _ = supplement_run(answer)
        rw = writing_of(result)
        self.assertEqual(len(supplement_calls(calls)), 4)
        staged = e.draft_windows[2]
        self.assertEqual(staged['attempts'][0]['shape_error'], 'json_syntax')
        self.assertEqual('unknown_section', next(s['code'] for s in e.steps
            if s['step'] == 'record_writing_json_recovery' and s['status'] == 'refused'))
        self.assertEqual(rw['supplement']['status'], 'processed')


if __name__ == '__main__':
    unittest.main()
