"""Opt-in PG integration coverage for skill_regression_suites migrations.

The test creates an isolated temporary schema with a deliberately dirty legacy
skill_regression_suites table, runs init_pg_tables() against that schema, and
asserts the migration normalizes data before creating hard constraints.

Run with:
    SKILL_REGRESSION_SUITE_PG_INTEGRATION=1 python3 -m unittest \
        backend.tests.unit.test_skill_regression_suite_schema_migration -v
"""
from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import os
import sys
import unittest
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

PG_DSN = os.environ.get(
    "PG_DSN",
    DEFAULT_TEST_PG_DSN,
)
RUN_INTEGRATION = os.environ.get("SKILL_REGRESSION_SUITE_PG_INTEGRATION", "") == "1"


def _pg_available() -> bool:
    if not RUN_INTEGRATION:
        return False
    try:
        import psycopg

        with psycopg.connect(PG_DSN, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _dsn_with_search_path(dsn: str, schema: str) -> str:
    parts = urlsplit(dsn)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.append(("options", f"-csearch_path={schema}"))
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
    )


def _clear_runtime_caches() -> None:
    from app.core import database_pg
    from app.core.config import get_settings

    get_settings.cache_clear()
    database_pg.get_engine.cache_clear()


@unittest.skipUnless(
    _pg_available(),
    "Set SKILL_REGRESSION_SUITE_PG_INTEGRATION=1 + PG available",
)
class SkillRegressionSuiteSchemaMigrationTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql

        self.schema = f"test_skill_reg_suite_{uuid.uuid4().hex[:12]}"
        self.addCleanup(self._drop_schema)
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
            conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(self.schema)))
            conn.execute(
                """
                CREATE TABLE skill_regression_suites (
                    suite_id TEXT PRIMARY KEY,
                    skill_id TEXT NOT NULL,
                    archetype TEXT,
                    suite_name TEXT,
                    cases_json TEXT NOT NULL,
                    is_default BOOLEAN,
                    created_by TEXT,
                    updated_by TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO skill_regression_suites (
                    suite_id, skill_id, archetype, suite_name, cases_json,
                    is_default, created_by, updated_by, created_at, updated_at
                ) VALUES
                    ('suite-alpha', 'skill-dt', 'decision_tree', 'Smoke', '[]',
                     TRUE, 'admin', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
                    ('suite-beta', 'skill-dt', 'decision_tree', 'Smoke', '[]',
                     TRUE, 'admin', 'admin', '2026-01-02T00:00:00Z', '2026-01-02T00:00:00Z'),
                    ('suite-gamma', 'skill-dt', 'decision_tree', 'Smoke [suite-beta]', '[]',
                     FALSE, 'admin', 'admin', '2026-01-03T00:00:00Z', '2026-01-03T00:00:00Z'),
                    ('suite-qc', 'skill-qc', %s, %s, '[]',
                     TRUE, 'admin', 'admin', '2026-01-04T00:00:00Z', '2026-01-04T00:00:00Z'),
                    ('suite-ws', 'skill-ws', 'weighted_scoring', 'Weighted smoke', '[]',
                     TRUE, 'admin', 'admin', '2026-01-05T00:00:00Z', '2026-01-05T00:00:00Z')
                """,
                ("qc_" + "x" * 60, "  " + ("LongName" * 30)),
            )

    def _drop_schema(self):
        import psycopg
        from psycopg import sql

        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.schema))
            )
        _clear_runtime_caches()

    def _run_init_pg_tables_in_temp_schema(self) -> None:
        from app.core import database_pg

        original_dsn = os.environ.get("PG_DSN")
        os.environ["PG_DSN"] = _dsn_with_search_path(PG_DSN, self.schema)
        _clear_runtime_caches()
        try:
            database_pg.init_pg_tables()
        finally:
            if original_dsn is None:
                os.environ.pop("PG_DSN", None)
            else:
                os.environ["PG_DSN"] = original_dsn
            _clear_runtime_caches()

    def test_dirty_legacy_rows_are_normalized_before_constraints(self):
        import psycopg
        from psycopg import sql
        from psycopg.rows import dict_row

        self._run_init_pg_tables_in_temp_schema()

        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(self.schema)))

            duplicate_names = conn.execute(
                """
                SELECT skill_id, archetype, LOWER(suite_name) AS normalized_name, COUNT(*) AS count
                FROM skill_regression_suites
                GROUP BY skill_id, archetype, LOWER(suite_name)
                HAVING COUNT(*) > 1
                """
            ).fetchall()
            self.assertEqual(duplicate_names, [])

            duplicate_defaults = conn.execute(
                """
                SELECT skill_id, archetype, COUNT(*) AS count
                FROM skill_regression_suites
                WHERE is_default = TRUE
                GROUP BY skill_id, archetype
                HAVING COUNT(*) > 1
                """
            ).fetchall()
            self.assertEqual(duplicate_defaults, [])

            invalid_archetypes = conn.execute(
                """
                SELECT COUNT(*) AS count
                FROM skill_regression_suites
                WHERE archetype NOT IN ('decision_tree', 'weighted_scoring')
                """
            ).fetchone()
            self.assertEqual(invalid_archetypes["count"], 0)

            lengths = conn.execute(
                """
                SELECT MAX(LENGTH(archetype)) AS max_archetype_length,
                       MAX(LENGTH(suite_name)) AS max_suite_name_length
                FROM skill_regression_suites
                """
            ).fetchone()
            self.assertLessEqual(lengths["max_archetype_length"], 40)
            self.assertLessEqual(lengths["max_suite_name_length"], 160)

            normalized_qc = conn.execute(
                """
                SELECT archetype, is_default
                FROM skill_regression_suites
                WHERE suite_id = 'suite-qc'
                """
            ).fetchone()
            self.assertEqual(normalized_qc["archetype"], "decision_tree")
            self.assertFalse(normalized_qc["is_default"])

            indexes = conn.execute(
                """
                SELECT indexname
                FROM pg_indexes
                WHERE schemaname = %s
                  AND indexname IN (
                    'uq_skill_regression_suites_default',
                    'uq_skill_regression_suites_name_ci'
                  )
                """,
                (self.schema,),
            ).fetchall()
            self.assertEqual(
                {row["indexname"] for row in indexes},
                {"uq_skill_regression_suites_default", "uq_skill_regression_suites_name_ci"},
            )

            column_lengths = conn.execute(
                """
                SELECT column_name, character_maximum_length
                FROM information_schema.columns
                WHERE table_schema = %s
                  AND table_name = 'skill_regression_suites'
                  AND column_name IN ('archetype', 'suite_name')
                """,
                (self.schema,),
            ).fetchall()
            self.assertEqual(
                {row["column_name"]: row["character_maximum_length"] for row in column_lengths},
                {"archetype": 40, "suite_name": 160},
            )

            check_constraint = conn.execute(
                """
                SELECT 1
                FROM pg_constraint constraint_row
                JOIN pg_class table_row ON table_row.oid = constraint_row.conrelid
                JOIN pg_namespace namespace_row ON namespace_row.oid = table_row.relnamespace
                WHERE namespace_row.nspname = %s
                  AND table_row.relname = 'skill_regression_suites'
                  AND constraint_row.conname = 'ck_skill_regression_suites_archetype'
                  AND constraint_row.contype = 'c'
                """,
                (self.schema,),
            ).fetchone()
            self.assertIsNotNone(check_constraint)
