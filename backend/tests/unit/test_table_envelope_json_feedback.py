"""Observed malformed JSON stays rejected and gets an actionable native-array hint."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from app.services.check_items_contract import COLUMNS
from tests.unit import test_table_tolerant_args as fixtures


class EnvelopeJsonFeedback(unittest.TestCase):
    DOMAINS = fixtures.TolerantTableArgs.DOMAINS

    def fixture(self, fields):
        return fixtures.TolerantTableArgs().fixture(fields)

    def malformed(self, row, variant):
        first = json.dumps(row, ensure_ascii=False)
        if variant == 'missing_row_brace':
            return '\n[' + first + ', ' + first[1:] + ']\n'
        return '\n[' + first + ', "object_id":"one"}, ' + first + '], "columns":' + json.dumps(COLUMNS) + ']\n'

    def test_observed_syntax_errors_remain_rejected_and_explain_location_and_one_row_retry(self):
        for fields in self.DOMAINS:
            for variant in ('missing_row_brace', 'misnested_fields'):
                with self.subTest(fields=fields, variant=variant):
                    fx = self.fixture(fields)
                    raw = self.malformed(fx.row(), variant)
                    try:
                        json.loads(raw)
                    except json.JSONDecodeError as error:
                        expected = dict(line=error.lineno, column=error.colno, message=error.msg)
                    else:
                        self.fail('fixture must match an invalid JSON string')
                    args = dict(start_row=0, rows=raw)
                    before = deepcopy(args)
                    for attempt in range(2):
                        receipt = fx.acc.append(args)
                        self.assertFalse(receipt['ok'])
                        self.assertEqual(receipt['error'], 'check_items_envelope_invalid')
                        issue = next(i for i in receipt['issues'] if i['field'] == 'rows')
                        self.assertEqual(issue.get('json_error'), expected)
                        for text in ('不是合法JSON', '不是字符串', '先只提交一个', '完整对象', 'columns与rows同层', 'object_id放在cells', '示例'):
                            self.assertIn(text, issue['fix'])
                        if attempt:
                            self.assertIn('这一批上次已被拒绝', receipt['notice'])
                        self.assertEqual(receipt['saved_rows'], 0)
                        self.assertFalse(fx.acc.saved_batches)
                        self.assertEqual(args, before)
                    repaired = fx.acc.append(dict(start_row=0, rows=[fx.row()]))
                    self.assertTrue(repaired['ok'], repaired)
                    self.assertEqual(repaired['saved_rows'], 1)

    def test_valid_stringified_array_still_uses_all_existing_evidence_checks(self):
        for fields in self.DOMAINS:
            with self.subTest(fields=fields):
                fx = self.fixture(fields)
                row = fx.row(basis=[dict(source_ref='not-delivered', quote='合成原文')])
                receipt = fx.acc.append(dict(start_row=0, columns=json.dumps(COLUMNS), rows=json.dumps([row], ensure_ascii=False)))
                self.assertTrue(receipt['ok'], receipt)
                item = fx.acc.item_rows['one', 'c0']
                self.assertEqual(item['conclusion_code'], 'manual_required')
                self.assertEqual(item['basis'], [])

    def test_other_invalid_shapes_do_not_get_json_syntax_repair_or_implicit_conversion(self):
        for fields in self.DOMAINS:
            for raw in ({}, '{}', '"[]"'):
                with self.subTest(fields=fields, raw=raw):
                    fx = self.fixture(fields)
                    receipt = fx.acc.append(dict(start_row=0, rows=raw))
                    self.assertEqual(receipt['error'], 'check_items_envelope_invalid')
                    self.assertNotIn('json_error', next(i for i in receipt['issues'] if i['field'] == 'rows'))
                    self.assertEqual(receipt['saved_rows'], 0)


if __name__ == '__main__':
    unittest.main()
