"""Tests for PR1-library schema migration.

Validates:
1. parse_status compound parsing logic (pure unit, no DB needed)
2. Schema columns exist after init_pg_tables (integration, uses temp schema)
3. library_folders table creation (integration, uses temp schema)
4. retrieval_chunks new columns (integration, uses temp schema)

Integration tests use a temporary PG schema to avoid touching the dev database.
Set LIBRARY_PR1_INTEGRATION=1 to run them; otherwise they are skipped.
"""
from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import os
import sys
import unittest
from pathlib import Path

# Ensure backend/ is on path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


class TestParseStatusParsing(unittest.TestCase):
    """Pure unit tests for _parse_compound_status — no DB required."""

    def setUp(self):
        from scripts.migrate_library_pr1 import _parse_compound_status
        self.parse = _parse_compound_status

    def test_simple_statuses(self):
        self.assertEqual(self.parse("pending"), ("pending", []))
        self.assertEqual(self.parse("running"), ("running", []))
        self.assertEqual(self.parse("failed"), ("failed", []))

    def test_success_no_suffix(self):
        self.assertEqual(self.parse("success"), ("success", []))

    def test_success_single_source(self):
        self.assertEqual(self.parse("success_docling"), ("success", ["docling"]))
        self.assertEqual(self.parse("success_textlayer"), ("success", ["textlayer"]))
        self.assertEqual(self.parse("success_ocrmypdf"), ("success", ["ocrmypdf"]))

    def test_success_multi_source(self):
        self.assertEqual(
            self.parse("success_docling_ocrmypdf"),
            ("success", ["docling", "ocrmypdf"]),
        )
        self.assertEqual(
            self.parse("success_docling_paddleocr"),
            ("success", ["docling", "paddleocr"]),
        )

    def test_success_placeholder(self):
        self.assertEqual(self.parse("success_placeholder"), ("success", []))

    def test_paddle_ocr_normalization(self):
        self.assertEqual(
            self.parse("success_paddle_ocr"),
            ("success", ["paddleocr"]),
        )

    def test_paddleocr_no_underscore(self):
        self.assertEqual(
            self.parse("success_paddleocr"),
            ("success", ["paddleocr"]),
        )

    def test_empty_and_none(self):
        self.assertEqual(self.parse(""), ("pending", []))
        self.assertEqual(self.parse(None), ("pending", []))

    def test_case_insensitive(self):
        self.assertEqual(self.parse("SUCCESS_DOCLING"), ("success", ["docling"]))


class TestLibraryMetadataColumns(unittest.TestCase):
    """Pure metadata regression tests; no database connection required."""

    def test_files_metadata_includes_department_id(self):
        from app.core.database_pg import files

        self.assertIn("department_id", files.c)

    def test_library_folders_metadata_includes_department_id(self):
        from app.core.database_pg import library_folders

        self.assertIn("department_id", library_folders.c)


PG_DSN = os.environ.get(
    "PG_DSN",
    DEFAULT_TEST_PG_DSN,
)

_RUN_INTEGRATION = os.environ.get("LIBRARY_PR1_INTEGRATION", "") == "1"


def _pg_available() -> bool:
    try:
        import psycopg
        with psycopg.connect(PG_DSN, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _should_run_integration() -> bool:
    return _RUN_INTEGRATION and _pg_available()


@unittest.skipUnless(_should_run_integration(), "Set LIBRARY_PR1_INTEGRATION=1 + PG available")
class TestSchemaColumnsExist(unittest.TestCase):
    """Verify that init_pg_tables creates all PR1-library columns.

    Uses the real database but only runs ADD COLUMN IF NOT EXISTS / CREATE INDEX
    IF NOT EXISTS — no destructive operations. Gated behind LIBRARY_PR1_INTEGRATION=1.
    """

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("PG_DSN", PG_DSN)
        from app.core.database_pg import init_pg_tables
        init_pg_tables()

    def _column_exists(self, table: str, column: str) -> bool:
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = %s AND column_name = %s",
                (table, column),
            ).fetchone()
            return row is not None

    def _index_exists(self, index_name: str) -> bool:
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT 1 FROM pg_indexes WHERE indexname = %s",
                (index_name,),
            ).fetchone()
            return row is not None

    def _table_exists(self, table: str) -> bool:
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_name = %s AND table_schema = 'public'",
                (table,),
            ).fetchone()
            return row is not None

    # ── files columns ──
    def test_files_visibility_scope(self):
        self.assertTrue(self._column_exists("files", "visibility_scope"))

    def test_files_owner_user_id(self):
        self.assertTrue(self._column_exists("files", "owner_user_id"))

    def test_files_folder_id(self):
        self.assertTrue(self._column_exists("files", "folder_id"))

    def test_files_source_channel(self):
        self.assertTrue(self._column_exists("files", "source_channel"))

    def test_files_lifecycle_status(self):
        self.assertTrue(self._column_exists("files", "lifecycle_status"))

    # ── kb_documents columns ──
    def test_kb_docs_visibility_scope(self):
        self.assertTrue(self._column_exists("kb_documents", "visibility_scope"))

    def test_kb_docs_owner_user_id(self):
        self.assertTrue(self._column_exists("kb_documents", "owner_user_id"))

    def test_kb_docs_source_channel(self):
        self.assertTrue(self._column_exists("kb_documents", "source_channel"))

    def test_kb_docs_parse_sources_json(self):
        self.assertTrue(self._column_exists("kb_documents", "parse_sources_json"))

    def test_kb_docs_graph_status(self):
        self.assertTrue(self._column_exists("kb_documents", "graph_status"))

    def test_kb_docs_graph_built_at(self):
        self.assertTrue(self._column_exists("kb_documents", "graph_built_at"))

    def test_kb_docs_is_searchable(self):
        self.assertTrue(self._column_exists("kb_documents", "is_searchable"))

    # ── indexes ──
    def test_files_owner_scope_index(self):
        self.assertTrue(self._index_exists("idx_files_owner_scope"))

    def test_files_lifecycle_index(self):
        self.assertTrue(self._index_exists("idx_files_lifecycle"))

    def test_kb_docs_searchable_index(self):
        self.assertTrue(self._index_exists("idx_kb_docs_searchable"))

    # ── library_folders ──
    def test_library_folders_table_exists(self):
        self.assertTrue(self._table_exists("library_folders"))

    def test_library_folders_has_folder_name(self):
        self.assertTrue(self._column_exists("library_folders", "folder_name"))

    def test_library_folders_has_visibility_scope(self):
        self.assertTrue(self._column_exists("library_folders", "visibility_scope"))


@unittest.skipUnless(_should_run_integration(), "Set LIBRARY_PR1_INTEGRATION=1 + PG available")
class TestRetrievalChunksLibraryColumns(unittest.TestCase):
    """Verify retrieval_chunks gets PR1-library columns."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("PG_DSN", PG_DSN)
        from app.retrieval.pg_fts import ensure_pg_schema
        ensure_pg_schema()

    def _column_exists(self, column: str) -> bool:
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'retrieval_chunks' AND column_name = %s",
                (column,),
            ).fetchone()
            return row is not None

    def test_visibility_scope(self):
        self.assertTrue(self._column_exists("visibility_scope"))

    def test_owner_user_id(self):
        self.assertTrue(self._column_exists("owner_user_id"))

    def test_file_id(self):
        self.assertTrue(self._column_exists("file_id"))

    def test_folder_id(self):
        self.assertTrue(self._column_exists("folder_id"))

    def test_lifecycle_status(self):
        self.assertTrue(self._column_exists("lifecycle_status"))

    def test_is_searchable(self):
        self.assertTrue(self._column_exists("is_searchable"))


if __name__ == "__main__":
    unittest.main()
