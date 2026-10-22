"""Pure offline: the append trace summary counts cell_ref and copied-quote basis claims."""
import unittest

from app.services.tool_runtime.table_rows_tool import redact_args


class AppendTraceCountTests(unittest.TestCase):
    def test_counts_basis_styles_without_content(self):
        args = dict(start_row=2, rows=[
            dict(cells={}, basis=[dict(cell_ref='c3'), dict(source_ref='r1', quote='原文')]),
            dict(cells={}, basis=[dict(cell_ref='c4')]), 'bad'])
        self.assertEqual(redact_args(args), dict(start_row=2, row_count=3, basis_cell_refs=2, basis_quotes=1))

    def test_malformed_rows_are_counted_safely(self):
        self.assertEqual(redact_args(dict(rows='x')), dict(start_row=None, row_count=0, basis_cell_refs=0, basis_quotes=0))


if __name__ == '__main__':
    unittest.main()
