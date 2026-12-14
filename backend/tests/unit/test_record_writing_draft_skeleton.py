"""The enumerated skeleton of a refused draft answer, kept in the trace.

Synthetic, de-identified samples only. No DB, external transport or real model.
"""
from tests.support import test_env  # noqa: F401

import json
import re
import unittest

from app.services.material_blocks import record_writing as writing
from tests.unit.test_record_writing_draft_no_repair import SWALLOWED, VALID, one_window

# Every kind of character a draft answer may hold, sentinels included: none may reach the skeleton.
SENTINELS = ['肌酐升高', 'Furosemide', '20261214', '¥€%#@', '😀', 'ⓐⓑ', 'ZQX']
HOSTILE = {
    'chinese_english_digits': '{"sections":{"context":["肌酐升高 Furosemide 20261214 ¥€%#@ 😀 ⓐⓑ ZQX。[S1]"]}}',
    'escapes': '{"sections":{"context":["ZQX\\u00e9\\n\\t\\\\ \\q 肌酐升高"]}}',
    'broken_quote': '{"sections":{"context":["医嘱写"肌酐升高"Furosemide。[S1]"]}}',
    'object_rows': '{"sections":{"context":[{"药品":"Furosemide","日期":"20261214"}]',
    'raw_newline_table': '{"sections":{"context":["| 肌酐升高 | ZQX |\n| 😀 | ¥€%#@ |"]',
    'truncated': '{"sections":{"context":["肌酐升高 Furosemide 2026121',
    'prose_and_fence': '好的 ZQX：\n```json\n{"sections":{"context":["ⓐⓑ。[S1]"] "ticketing":["😀"]}}\n```',
    'bare_words': '{"sections":{"context":[肌酐升高, Furosemide, 20261214]}}',
}


class DraftSkeletonTests(unittest.TestCase):
    def assert_enumerated_only(self, skeleton):
        self.assertEqual(set(skeleton), {'runs', 'runs_total', 'runs_from', 'error_run', 'counts', 'chars'})
        for token, count in skeleton['runs']:
            self.assertIn(token, writing.SKELETON_TOKENS)
            self.assertIs(type(count), int)
        self.assertTrue(set(skeleton['counts']) <= set(writing.SKELETON_TOKENS))
        self.assertTrue(all(type(v) is int for v in skeleton['counts'].values()))
        for key in ('runs_total', 'runs_from', 'chars'):
            self.assertIs(type(skeleton[key]), int)
        self.assertTrue(skeleton['error_run'] is None or type(skeleton['error_run']) is int)
        text = json.dumps(skeleton, ensure_ascii=False)
        self.assertRegex(text, r'^[A-Z_a-z0-9 ,:"\[\]{}]*$')
        for sentinel in SENTINELS:
            self.assertNotIn(sentinel, text)

    def test_skeleton_holds_only_enumerated_tokens_and_counts_for_any_answer(self):
        for name, raw in HOSTILE.items():
            with self.subTest(name=name):
                skeleton = writing.draft_json_skeleton(raw, ['context', 'ticketing'])
                self.assert_enumerated_only(skeleton)
                # Well-formed JSON (the first two) has no grammar break; every broken shape has one.
                self.assertEqual(skeleton['error_run'] is None, name in ('chinese_english_digits', 'escapes'), name)
        for raw in (None, '', 42):
            self.assert_enumerated_only(writing.draft_json_skeleton(raw, ['context']))

    def test_skeleton_points_at_the_first_grammar_break(self):
        def at(raw):
            skeleton = writing.draft_json_skeleton(raw, ['context', 'ticketing'])
            return skeleton['runs'][skeleton['error_run']][0] if skeleton['error_run'] is not None else None
        self.assertIsNone(at(VALID))
        self.assertIsNone(at('```json\n' + VALID + '\n```'))
        self.assertEqual(at(HOSTILE['broken_quote']), 'INVALID')
        self.assertEqual(at(HOSTILE['object_rows']), 'END')
        self.assertEqual(at(HOSTILE['truncated']), 'END_IN_STRING')
        self.assertEqual(at(HOSTILE['prose_and_fence']), 'SECTION_KEY')
        skeleton = writing.draft_json_skeleton(HOSTILE['raw_newline_table'], ['context'])
        self.assertEqual(skeleton['counts'].get('STRING_CONTROL'), 1)
        long = '{"sections":{"context":[' + ','.join(['"甲。[S1]"'] * 500) + ']'
        skeleton = writing.draft_json_skeleton(long, ['context'])
        self.assertLessEqual(len(skeleton['runs']), writing.SKELETON_RUNS)
        self.assertEqual(skeleton['runs'][skeleton['error_run']][0], 'END')
        self.assertEqual(skeleton['counts']['STRING'], 500)

    def test_refused_draft_records_its_skeleton_in_the_trace_without_answer_text(self):
        for name, raw in SWALLOWED.items():
            with self.subTest(name=name):
                e, calls = one_window(raw)
                e.generate_draft(e.draft_batches[0], None)
                refused = [s for s in e.steps if s['step'] == 'record_writing_json_recovery' and s['status'] == 'refused']
                self.assertEqual(len(refused), 1)
                self.assert_enumerated_only(refused[0]['skeleton'])
                self.assertIsNotNone(refused[0]['skeleton']['error_run'])
                text = json.dumps(refused[0], ensure_ascii=False)
                self.assertIsNone(re.search(r'[一-鿿]', text))


if __name__ == '__main__':
    unittest.main()
