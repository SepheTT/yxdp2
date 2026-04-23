from __future__ import annotations

import sys
import unittest
from pathlib import Path

from sqlalchemy.dialects.postgresql import JSONB

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestChartAssetsSchemaDocumentsRules(unittest.TestCase):
    def test_chart_document_uses_page_spans_and_instance_unique_key(self):
        from app.core.database_pg import chart_document

        self.assertIsInstance(chart_document.c.page_spans.type, JSONB)
        self.assertFalse(chart_document.c.page_spans.nullable)
        self.assertFalse(chart_document.c.normalized_title.nullable)

        unique_names = {constraint.name for constraint in chart_document.constraints if getattr(constraint, "name", None)}
        self.assertIn("uq_chart_document_instance", unique_names)

        text_hash_indexes = [index for index in chart_document.indexes if index.name == "idx_chart_document_text_hash"]
        self.assertEqual(len(text_hash_indexes), 1)
        self.assertFalse(text_hash_indexes[0].unique)

    def test_chart_section_uses_page_spans_and_document_order_index(self):
        from app.core.database_pg import chart_section

        self.assertIsInstance(chart_section.c.page_spans.type, JSONB)
        self.assertFalse(chart_section.c.page_spans.nullable)
        self.assertFalse(chart_section.c.section_order.nullable)
        index_names = {index.name for index in chart_section.indexes}
        self.assertIn("idx_chart_section_document_order", index_names)


if __name__ == "__main__":
    unittest.main()
