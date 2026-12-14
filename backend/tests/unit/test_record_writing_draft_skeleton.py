"""The enumerated skeleton of a refused draft answer, kept in the trace.

Synthetic, de-identified samples only. No DB, external transport or real model.
"""
from tests.support import test_env  # noqa: F401

import json
import re
import unittest

from app.services.material_blocks import record_writing as writing
from tests.unit.test_record_writing_draft_no_repair import SWALLOWED, VALID, one_window

# Declared here on purpose, not imported: the test fixes what a persisted refused step may hold.
ALLOWED_TOKENS = frozenset({'OBJ_OPEN', 'OBJ_CLOSE', 'ARRAY_OPEN', 'ARRAY_CLOSE', 'COLON', 'COMMA',
    'KEY_SECTIONS', 'SECTION_KEY', 'STRING', 'STRING_TABLE', 'STRING_CONTROL', 'STRING_ESCAPE_INVALID',
    'LITERAL', 'INVALID', 'END_IN_STRING', 'END'})
REFUSED_FIELDS = {'step', 'phase', 'status', 'code', 'skeleton'}
SKELETON_FIELDS = {'runs', 'runs_total', 'runs_from', 'error_run', 'counts', 'chars'}
REFUSAL_CODES = frozenset({'json_missing', 'unexpected_token', 'invalid_string', 'unterminated_string',
    'outer_shape', 'unknown_section', 'duplicate_key', 'key_in_array', 'paragraph_shape', 'trailing_text',
    'section_key_as_paragraph'})
# One sentinel per kind of character a draft answer may hold; none may reach the trace.
SENTINELS = {'chinese': '肌酐升高', 'english': 'Furosemide', 'digits': '20261214', 'symbols': '¥€%#@',
    'emoji': '😀', 'unicode': 'ⓐⓑ', 'escape': '\\u00e9', 'marker': 'ZQX'}
ALL = ' '.join(SENTINELS.values())
# Every answer below is refused by strict parsing and by the narrow reader, so it reaches the refused branch.
HOSTILE = {
    'all_kinds_inner_quote': '{"sections":{"context":["医嘱写"' + ALL + '"，需核对。[S1]"\n"ticketing": ["' + ALL + '"]}}',
    'invalid_escape': '{"sections":{"context":["' + ALL + ' \\q 坏转义。[S1]"]}}',
    'broken_quote': '{"sections":{"context":["医嘱写"肌酐升高"Furosemide 20261214。[S1]"]}}',
    'object_rows': '{"sections":{"context":[{"药品":"Furosemide","日期":"20261214","备注":"' + ALL + '"}]',
    'raw_newline_table': '{"sections":{"context":["| 肌酐升高 | ZQX |\n| 😀 | ¥€%#@ |"] "ticketing":["ⓐⓑ"]}}',
    'truncated': '{"sections":{"context":["' + ALL + ' 2026121',
    'prose_and_fence': '好的 ZQX：\n```json\n{"sections":{"context":["ⓐⓑ。[S1]"] "ticketing":["😀 ' + ALL + '"]}}\n```',
    'bare_words': '{"sections":{"context":[肌酐升高, Furosemide, 20261214, ZQX]}}',
}


class DraftSkeletonTests(unittest.TestCase):
    def assert_enumerated_only(self, skeleton):
        self.assertEqual(set(skeleton), SKELETON_FIELDS)
        for token, count in skeleton['runs']:
            self.assertIn(token, ALLOWED_TOKENS)
            self.assertIs(type(count), int)
        self.assertTrue(set(skeleton['counts']) <= ALLOWED_TOKENS)
        self.assertTrue(all(type(v) is int for v in skeleton['counts'].values()))
        for key in ('runs_total', 'runs_from', 'chars'):
            self.assertIs(type(skeleton[key]), int)
        self.assertTrue(skeleton['error_run'] is None or type(skeleton['error_run']) is int)
        self.assert_no_answer_text(skeleton)

    def assert_no_answer_text(self, value):
        for text in (json.dumps(value, ensure_ascii=False), json.dumps(value)):
            for sentinel in SENTINELS.values():
                self.assertNotIn(sentinel, text)
            self.assertIsNone(re.search(r'[\u4e00-\u9fff]', text))

    def persisted_steps(self, e):
        # The trace is stored as JSON: read the steps back the way they are saved.
        return json.loads(writing.encoded(dict(steps=e.steps)))['steps']

    def test_skeleton_holds_only_enumerated_tokens_and_counts_for_any_answer(self):
        for name, raw in HOSTILE.items():
            with self.subTest(name=name):
                skeleton = writing.draft_json_skeleton(raw, ['context', 'ticketing'])
                self.assert_enumerated_only(skeleton)
                # error_run locates structural breaks only: an invalid escape inside a string is a
                # string fault (STRING_ESCAPE_INVALID), not a break.
                self.assertEqual(skeleton['error_run'] is None, name == 'invalid_escape', name)
        self.assertEqual(writing.draft_json_skeleton(HOSTILE['invalid_escape'], ['context'])['counts']
            .get('STRING_ESCAPE_INVALID'), 1)
        for raw in (None, '', 42):
            self.assert_enumerated_only(writing.draft_json_skeleton(raw, ['context']))

    def test_skeleton_points_at_the_first_grammar_break(self):
        def at(raw):
            skeleton = writing.draft_json_skeleton(raw, ['context', 'ticketing'])
            return skeleton['runs'][skeleton['error_run']][0] if skeleton['error_run'] is not None else None
        self.assertIsNone(at(VALID))
        self.assertIsNone(at('```json\n' + VALID + '\n```'))
        self.assertEqual(at(HOSTILE['broken_quote']), 'INVALID')
        self.assertEqual(at(HOSTILE['truncated']), 'END_IN_STRING')
        self.assertEqual(at(HOSTILE['prose_and_fence']), 'SECTION_KEY')
        self.assertEqual(at('{"sections":{"context":[{"药品":"甲"}]'), 'END')
        skeleton = writing.draft_json_skeleton(HOSTILE['raw_newline_table'], ['context', 'ticketing'])
        self.assertEqual(skeleton['counts'].get('STRING_CONTROL'), 1)
        long = '{"sections":{"context":[' + ','.join(['"甲。[S1]"'] * 500) + ']'
        skeleton = writing.draft_json_skeleton(long, ['context'])
        self.assertLessEqual(len(skeleton['runs']), writing.SKELETON_RUNS)
        self.assertEqual(skeleton['runs'][skeleton['error_run']][0], 'END')
        self.assertEqual(skeleton['counts']['STRING'], 500)

    def test_refused_draft_records_only_its_skeleton_in_the_persisted_trace(self):
        for name, raw in {**HOSTILE, **SWALLOWED}.items():
            with self.subTest(name=name):
                e, calls = one_window(raw)
                e.generate_draft(e.draft_batches[0], None)
                self.assertEqual(len(calls), 2)   # refused, then asked again
                steps = self.persisted_steps(e)
                refused = [s for s in steps if s.get('step') == 'record_writing_json_recovery']
                self.assertEqual(len(refused), 1)
                step = refused[0]
                self.assertEqual(set(step), REFUSED_FIELDS)
                self.assertEqual((step['step'], step['phase'], step['status']),
                                 ('record_writing_json_recovery', 'draft', 'refused'))
                self.assertIn(step['code'], REFUSAL_CODES)
                self.assert_enumerated_only(step['skeleton'])
                self.assert_no_answer_text(step)
                # Only the refused step carries a skeleton.
                self.assertEqual([s for s in steps if 'skeleton' in s], [step])

    def test_no_skeleton_when_the_draft_parses_or_the_narrow_reader_recovers_it(self):
        recovered = '{"sections":{"context":["甲。[S1]",\n"ticketing":["乙。[S1]"]}}'
        for name, raw, status in (('strict', VALID, None), ('narrow', recovered, 'recovered')):
            with self.subTest(name=name):
                e, calls = one_window(raw)
                e.generate_draft(e.draft_batches[0], None)
                self.assertEqual(len(calls), 1)
                steps = self.persisted_steps(e)
                self.assertFalse(any('skeleton' in s for s in steps))
                self.assertEqual([s['status'] for s in steps if s.get('step') == 'record_writing_json_recovery'],
                                 [status] if status else [])


if __name__ == '__main__':
    unittest.main()
