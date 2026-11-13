"""Frozen CSV regression and domain-neutral literal boundary protections."""
from tests.support import test_env  # noqa: F401

import unittest
from unittest.mock import patch

from app.services.check_items_contract import item_quote_offset, item_quote_supported, resolve_item_basis
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB


# Both rejected claims and their delivered window are copied from the persisted
# synthetic trial in ~/.yxdp2/ops/rulebasis-20261113/api-trial-persisted.json.
DELIVERED = ('input: 住院号,日期,项目,数量,单价,金额\n'
             'RB001,2026-11-13,心电监护,13,2,26\n'
             'RB001,2026-11-13,心电监护,13,2,26\n'
             'RB001,2026-11-13,血常规,1,20,25')
REJECTED_QUOTES = (
    'RB001,2026-11-13,心电监护,13,2,26\nRB001,2026-11-13,心电监护,13,2,26',
    'RB001,2026-11-13,血常规,1,20,25',
)


class QuoteBoundaryTests(unittest.TestCase):
    def resolve(self, quote, text=DELIVERED, *, sent=True, spans=None):
        registry = HostReceiptRegistry(request_id='run', run_id='run', scope=SCOPE_SKILL_KB)
        registry.windowed_delivery = True
        source = dict(source_ref='table-source', source_kind='table_object', source_role='object',
                      general_run_id='run', runtime_owner='tool_runtime', table_ref='table')
        registry.prepare_window('table-source', start=0, end=len(text), text=text, source=source)
        registry.return_window('table-source')
        for lo, hi in spans if spans is not None else ([(0, len(text))] if sent else []):
            registry.send_window('table-source', lo, text[lo:hi])
        with patch('app.services.check_items_contract.authorize_source', return_value=None):
            return resolve_item_basis([dict(source_ref='table-source', quote=quote)], registry=registry,
                run_id='run', context={'table_ref': 'table'}, conn=None, delivery=None)

    def test_two_real_rejected_csv_quotes_keep_original_offsets(self):
        for quote in REJECTED_QUOTES:
            with self.subTest(quote=quote):
                self.assertTrue(item_quote_supported(quote, DELIVERED))
                self.assertEqual(item_quote_offset(quote, DELIVERED), DELIVERED.index(quote))
                accepted, rejected = self.resolve(quote)
                self.assertEqual(rejected, [])
                self.assertEqual(len(accepted), 1)
                self.assertEqual((accepted[0]['start'], accepted[0]['end']),
                                 (DELIVERED.index(quote), DELIVERED.index(quote) + len(quote)))

    def test_medication_charge_and_test_rows_keep_line_and_cell_boundaries(self):
        for topic, row in (
            ('用药', 'MED001,合成药物,100,mg'),
            ('收费', 'FEE001,合成收费,13,2,26'),
            ('检查检验', 'LAB001,合成检验,1,20,25'),
        ):
            for separator in ('\n', '\r\n', '\t'):
                with self.subTest(topic=topic, separator=repr(separator)):
                    original = f'前项,26{separator}{row}{separator}NEXT001,20'
                    self.assertTrue(item_quote_supported(row, original))
                    self.assertTrue(item_quote_supported(row + separator, original))
                    # Full-width punctuation normalization must retain the same
                    # row/cell boundary, including when line endings differ.
                    styled = original.replace(',', '，')
                    self.assertTrue(item_quote_supported(row, styled))
                    self.assertFalse(item_quote_supported(row + 'NEXT001', styled))

    def test_typography_cannot_join_digits_across_lines_or_cells(self):
        for separator in ('\n', '\r\n', '\t'):
            with self.subTest(separator=repr(separator)):
                self.assertFalse(item_quote_supported('100', '10' + separator + '0'))
                self.assertFalse(item_quote_supported('金额:26RB001', '金额：26' + separator + 'RB001'))
        self.assertTrue(item_quote_supported('金额:26\nRB001', '金额：26\r\nRB001'))

    def test_digit_and_negation_protections_still_reject_fabricated_quotes(self):
        for quote, original in (
            ('10', '100'), ('0', '2026-01-02'), ('1', '2026-01-02'),
            ('10\n', '100\n'), ('10\t', '100\t'), ('26\n', '260\n'),
            ('RB001', 'XRB001'), ('26', '260'),
            ('使用合成药物', '未使用合成药物'),
            ('记录合成收费', '无记录合成收费'),
            ('发现合成检验异常', '未发现合成检验异常'),
        ):
            with self.subTest(quote=quote, original=original):
                self.assertFalse(item_quote_supported(quote, original))
        self.assertTrue(item_quote_supported('2', '日期2026-01-02；数量：2'))

    def test_delivered_window_and_contiguous_span_remain_required(self):
        quote = REJECTED_QUOTES[0]
        for options in ({'sent': False}, {'spans': [(0, 40), (41, len(DELIVERED))]}):
            with self.subTest(options=options):
                accepted, rejected = self.resolve(quote, **options)
                self.assertEqual(accepted, [])
                self.assertEqual(rejected[0]['code'], 'quote_not_actually_sent')


if __name__ == '__main__':
    unittest.main()
