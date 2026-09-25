"""Tests for im_user_bindings dedup migration logic.

Uses a temporary table (test_im_bindings) with identical schema to avoid
any destructive operations on the real im_user_bindings table.
"""
from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import os
import unittest

import psycopg
from psycopg.rows import dict_row

PG_DSN = os.environ.get("PG_DSN", DEFAULT_TEST_PG_DSN)

# Same dedup logic as database_pg.py but targeting the temp table
DEDUP_SQL = """
    DELETE FROM test_im_bindings
    WHERE binding_id NOT IN (
        SELECT DISTINCT ON (im_platform, im_user_id) binding_id
        FROM test_im_bindings
        ORDER BY im_platform, im_user_id,
                 is_active DESC NULLS LAST,
                 updated_at DESC NULLS LAST,
                 created_at DESC NULLS LAST,
                 binding_id DESC
    )
"""

CREATE_TEMP_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS test_im_bindings (
        binding_id VARCHAR PRIMARY KEY,
        im_platform VARCHAR NOT NULL,
        im_user_id VARCHAR NOT NULL,
        platform_user_id VARCHAR NOT NULL,
        role VARCHAR NOT NULL DEFAULT 'viewer',
        display_name VARCHAR,
        is_active BOOLEAN DEFAULT true,
        created_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL
    )
"""

ADD_CONSTRAINT_SQL = """
    ALTER TABLE test_im_bindings
    ADD CONSTRAINT uq_test_im_bindings_platform_user
    UNIQUE(im_platform, im_user_id)
"""

DROP_CONSTRAINT_SQL = """
    ALTER TABLE test_im_bindings
    DROP CONSTRAINT IF EXISTS uq_test_im_bindings_platform_user
"""


def _insert_binding(conn, binding_id, platform, user_id, is_active,
                    updated_at="2026-01-01T00:00:00Z", created_at="2026-01-01T00:00:00Z"):
    conn.execute(
        """
        INSERT INTO test_im_bindings(
            binding_id, im_platform, im_user_id, platform_user_id,
            role, display_name, is_active, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (binding_id, platform, user_id, f"plat-{binding_id}",
         "member", f"User {binding_id}", is_active,
         created_at, updated_at),
    )


@unittest.skipUnless(
    os.environ.get("RUN_DB_TESTS", "").lower() in {"1", "true", "yes"},
    "Skipped: set RUN_DB_TESTS=1 to run database tests",
)
class TestDedupMigration(unittest.TestCase):
    """Tests use a dedicated test_im_bindings table — never touches real data."""

    @classmethod
    def setUpClass(cls):
        cls._conn = psycopg.connect(PG_DSN, row_factory=dict_row, autocommit=True)
        cls._conn.execute(CREATE_TEMP_TABLE_SQL)

    @classmethod
    def tearDownClass(cls):
        cls._conn.execute("DROP TABLE IF EXISTS test_im_bindings")
        cls._conn.close()

    def setUp(self):
        self.conn = self.__class__._conn
        self.conn.execute(DROP_CONSTRAINT_SQL)
        self.conn.execute("DELETE FROM test_im_bindings")

    def tearDown(self):
        self.conn.execute("DELETE FROM test_im_bindings")
        self.conn.execute(DROP_CONSTRAINT_SQL)

    def _count(self, platform, user_id):
        row = self.conn.execute(
            "SELECT count(*) as cnt FROM test_im_bindings WHERE im_platform = %s AND im_user_id = %s",
            (platform, user_id),
        ).fetchone()
        return row["cnt"]

    def _get_remaining(self, platform, user_id):
        return self.conn.execute(
            "SELECT * FROM test_im_bindings WHERE im_platform = %s AND im_user_id = %s",
            (platform, user_id),
        ).fetchone()

    def test_active_vs_inactive_keeps_active(self):
        """Active record preserved over inactive one."""
        _insert_binding(self.conn, "b-active", "t", "u1", True)
        _insert_binding(self.conn, "b-inactive", "t", "u1", False)

        self.assertEqual(self._count("t", "u1"), 2)
        self.conn.execute(DEDUP_SQL)
        self.assertEqual(self._count("t", "u1"), 1)

        r = self._get_remaining("t", "u1")
        self.assertEqual(r["binding_id"], "b-active")
        self.assertTrue(r["is_active"])

        self.conn.execute(ADD_CONSTRAINT_SQL)

    def test_active_active_keeps_most_recently_updated(self):
        """Both active: keep the one with more recent updated_at."""
        _insert_binding(self.conn, "b-old", "t", "u2", True,
                        updated_at="2026-01-01T00:00:00Z")
        _insert_binding(self.conn, "b-new", "t", "u2", True,
                        updated_at="2026-02-01T00:00:00Z")

        self.conn.execute(DEDUP_SQL)
        self.assertEqual(self._count("t", "u2"), 1)
        self.assertEqual(self._get_remaining("t", "u2")["binding_id"], "b-new")

    def test_same_updated_at_falls_back_to_created_at(self):
        """Both active, same updated_at: fall back to created_at."""
        _insert_binding(self.conn, "b-early", "t", "u3", True,
                        updated_at="2026-01-15T00:00:00Z",
                        created_at="2026-01-01T00:00:00Z")
        _insert_binding(self.conn, "b-late", "t", "u3", True,
                        updated_at="2026-01-15T00:00:00Z",
                        created_at="2026-02-01T00:00:00Z")

        self.conn.execute(DEDUP_SQL)
        self.assertEqual(self._count("t", "u3"), 1)
        self.assertEqual(self._get_remaining("t", "u3")["binding_id"], "b-late")

    def test_all_equal_falls_back_to_binding_id(self):
        """All fields equal: binding_id DESC is the final tie-break."""
        _insert_binding(self.conn, "b-aaa", "t", "u5", True,
                        updated_at="2026-01-01T00:00:00Z",
                        created_at="2026-01-01T00:00:00Z")
        _insert_binding(self.conn, "b-zzz", "t", "u5", True,
                        updated_at="2026-01-01T00:00:00Z",
                        created_at="2026-01-01T00:00:00Z")

        self.conn.execute(DEDUP_SQL)
        self.assertEqual(self._count("t", "u5"), 1)
        self.assertEqual(self._get_remaining("t", "u5")["binding_id"], "b-zzz")

    def test_no_duplicates_is_noop(self):
        """Single record per group: dedup is a no-op."""
        _insert_binding(self.conn, "b-solo", "t", "u4", True)

        self.conn.execute(DEDUP_SQL)
        self.assertEqual(self._count("t", "u4"), 1)
        self.assertEqual(self._get_remaining("t", "u4")["binding_id"], "b-solo")

        self.conn.execute(ADD_CONSTRAINT_SQL)


if __name__ == "__main__":
    unittest.main()
