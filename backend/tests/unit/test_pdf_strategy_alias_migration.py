from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class TestPdfStrategyAliasMigration(unittest.TestCase):
    def test_init_pg_tables_normalizes_removed_strategy_aliases(self):
        from app.core import database_pg

        source = inspect.getsource(database_pg.init_pg_tables)
        self.assertIn("_seed_default_pdf_parse_strategy_setting(conn", source)
        source += inspect.getsource(database_pg._seed_default_pdf_parse_strategy_setting)
        self.assertIn("P1-B final convergence", source)
        self.assertIn("SET parse_strategy = 'vlm_ocr'", source)
        self.assertIn("parse_strategy IN ('adaptive', 'opendataloader')", source)
        self.assertIn("setting_key = 'kb_default_pdf_parse_strategy'", source)
        self.assertIn('\'"legacy"\', \'"adaptive"\', \'"opendataloader"\'', source)
        self.assertIn("'legacy', 'adaptive', 'opendataloader'", source)


if __name__ == "__main__":
    unittest.main()
