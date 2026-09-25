import unittest

from app.services.document_mineru_ir_service import _merge_table_fragments


def fragment(page, caption, name, *, columns=2, repeat_header=True, table_type=""):
    cells = []
    if repeat_header:
        cells.extend([
            {"row_index": 1, "column_index": column, "text": value,
             "colspan": 1, "rowspan": 1, "is_header": True}
            for column, value in enumerate(["致病原", "检测方法"][:columns], 1)
        ])
    row = 2 if repeat_header else 1
    cells.extend([
        {"row_index": row, "column_index": column, "text": value,
         "colspan": 1, "rowspan": 1, "is_header": False}
        for column, value in enumerate([name, "PCR"][:columns], 1)
    ])
    return {"fragment_id": f"fragment-{page}-{name}", "source_item_id": name,
            "page_no": page, "order_index": page, "caption": [caption],
            "table_type": table_type, "cells": cells}


class TableContinuationMergeTests(unittest.TestCase):
    def merge(self, *fragments):
        return _merge_table_fragments({"source_file_sha256": "sha256:test"}, list(fragments))

    def test_numbered_three_page_continuation_deduplicates_headers(self):
        tables, cells = self.merge(
            fragment(5, "表 5 CAP 致病原的主要检测方法及其诊断意义", "A"),
            fragment(6, "续表 5", "B"), fragment(7, "续表 5", "C"),
        )
        self.assertEqual(len(tables), 1)
        table = tables[0]
        self.assertEqual(table["caption"], ["表 5 CAP 致病原的主要检测方法及其诊断意义"])
        self.assertEqual(table["page_numbers"], [5, 6, 7])
        self.assertEqual(table["row_count"], 4)
        self.assertEqual(sorted({cell["row_index"] for cell in cells}), [1, 2, 3, 4])
        self.assertEqual([cell["text"] for cell in cells if cell["text"] == "致病原"], ["致病原"])
        self.assertEqual([(record["page_no"], record["source_fragment_id"], record["row_count"])
                          for record in table["deduplicated_header_rows"]],
                         [(6, "fragment-6-B", 1), (7, "fragment-7-C", 1)])

    def test_number_column_and_page_mismatches_do_not_merge(self):
        for continuation in (
            fragment(6, "续表 6", "B"),
            fragment(6, "续表 6", "B", table_type="continued"),
            fragment(6, "续表 5", "B", columns=1),
            fragment(7, "续表 5", "B"),
        ):
            with self.subTest(continuation=continuation):
                tables, _ = self.merge(fragment(5, "表 5 CAP", "A"), continuation)
                self.assertEqual(len(tables), 2)

    def test_no_repeated_header_keeps_all_rows(self):
        tables, cells = self.merge(fragment(5, "表 5 CAP", "A"),
                                   fragment(6, "续表 5", "B", repeat_header=False))
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0]["row_count"], 3)
        self.assertEqual(tables[0]["deduplicated_header_rows"], [])
        self.assertEqual([cell["row_index"] for cell in cells if cell["text"] == "B"], [3])

    def test_equal_caption_path_also_deduplicates(self):
        tables, _ = self.merge(fragment(6, "续表 5", "A"), fragment(7, "续表 5", "B"))
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0]["row_count"], 3)
        self.assertEqual(tables[0]["deduplicated_header_rows"][0]["row_count"], 1)

    def test_other_numbered_caption_spellings(self):
        for first, continuation in (("表 5 CAP", "表 5（续）"),
                                    ("表 5 CAP", "表 5 (续)"),
                                    ("Table 5 CAP", "Table 5 (continued)"),
                                    ("Table 5 CAP", "table 5 continued")):
            with self.subTest(continuation=continuation):
                tables, _ = self.merge(fragment(5, first, "A"), fragment(6, continuation, "B"))
                self.assertEqual(len(tables), 1)


if __name__ == "__main__":
    unittest.main()
