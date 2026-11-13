"""Empty rows cannot repair evidence; a completed ledger can keep manual items."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from app.services.tool_runtime.table_rows_tool import builder
from tests.unit import test_table_check_items as fixtures


class EmptySubmissionFeedback(unittest.TestCase):
    DOMAINS = (('用药', '合成药甲'), ('医保收费', '合成服务甲'), ('检查检验', '合成检查甲'))

    def table(self, column, value):
        obj = fixtures.obj()
        obj['rows'] = [dict(row=2, fields={column:value, '数量':'2'}),
                       dict(row=3, fields={column:value+'乙', '数量':'1'})]
        t = fixtures.TableItems()
        with patch.object(fixtures, 'obj', return_value=obj):
            t.setUp(strict=True)
        return t

    def test_empty_retry_explains_how_to_keep_manual_without_weakening_evidence(self):
        for column, value in self.DOMAINS:
            with self.subTest(domain=column):
                t = self.table(column, value)
                saved = t.append([t.row(), t.row('c1'), t.row('c2')])
                t.acc.returned('append_table_rows', saved)
                before = deepcopy((t.acc.item_rows, t.acc.item_correction_pending, t.acc.item_correction_counts))
                for reason in ('已保存所有项', '没有新的原文依据，保留待人工'):
                    receipt = t.acc.append(dict(start_row=3, rows=[], no_entries_reason=reason))
                    self.assertEqual(receipt['error'], 'check_items_no_entries_reason_required')
                    for text in ('rows=[]', '不能纠正', '完整cells与basis', '{"complete":true}', '待人工'):
                        self.assertIn(text, receipt['notice'])
                    self.assertEqual(receipt['saved_rows'], 3)
                    self.assertEqual((t.acc.item_rows, t.acc.item_correction_pending, t.acc.item_correction_counts), before)
                report = t.finish()['output_object']
                self.assertEqual(report['items'][0]['conclusion_code'], 'manual_required')
                self.assertIn('reference_original_basis_missing', report['items'][0]['gap_reasons'])
                self.assertEqual(report['completion']['model_submitted_pairs'], 3)

    def test_real_read_without_rows_can_still_close_and_missing_items_are_not_done(self):
        for column, value in self.DOMAINS:
            with self.subTest(domain=column):
                t = self.table(column, value)
                bad = t.acc.append(dict(start_row=0, rows=[], no_entries_reason='没有相关条目'))
                self.assertFalse(bad['ok'])
                self.assertNotIn('直接输出{"complete":true}', bad['notice'])
                t.acc.reads_since_submit = 1
                receipt = t.acc.append(dict(start_row=0, rows=[], no_entries_reason='本次读取没有相关条目'))
                self.assertTrue(receipt['ok'])
                self.assertTrue(receipt['read_batch_closed'])
                self.assertEqual(receipt['saved_rows'], 0)
                self.assertEqual(receipt['remaining_pairs'], 3)

    def test_finite_table_tool_explains_empty_rows_and_keeps_other_mode_unchanged(self):
        for column, value in self.DOMAINS:
            with self.subTest(domain=column):
                t = self.table(column, value)
                schema = builder(t.acc.item_contract).schema['function']
                self.assertIn('不能纠正', schema['description'])
                self.assertIn('{"complete":true}', schema['parameters']['properties']['no_entries_reason']['description'])
        section = builder(section=True).schema['function']
        self.assertIn('complete=true', section['description'])
        self.assertNotIn('correction_rows', section['parameters']['properties']['no_entries_reason']['description'])


if __name__ == '__main__':
    unittest.main()
