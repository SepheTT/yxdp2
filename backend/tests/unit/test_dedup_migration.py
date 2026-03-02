"""Tests for im_user_bindings dedup migration logic.

Validates that the dedup SQL in database_pg.py correctly handles
historical duplicate rows before adding UNIQUE constraint.
"""
from __future__ import annotations

import os
import unittest

import psycopg
from psycopg.rows import dict_row

PG_DSN = os.environ.get("PG_DSN", "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review")

DEDUP_SQL = """
    DELETE FROM im_user_bindings
    WHERE binding_id NOT IN (
        SELECT DISTINCT ON (im_platform, im_user_id) binding_id
        FROM im_user_bindings
        ORDER BY im_platform, im_user_id,
                 is_active DESC NULLS LAST,
                 updated_at DESC NULLS LAST,
                 created_at DESC NULLS LAST,
                 binding_id DESC
    )
"""

DROP_CONSTRAINT_SQL = """
    ALTER TABLE im_user_bindings
    DROP CONSTRAINT IF EXISTS uq_im_bindings_platform_user
"""

ADD_CONSTRAINT_SQL = """
    ALTER TABLE im_user_bindings
    ADD CONSTRAINT uq_im_bindings_platform_user
    UNIQUE(im_platform, im_user_id)
"""


def _insert_binding(conn, binding_id, platform, user_id, is_active,
                    updated_at="2026-01-01T00:00:00Z", created_at="2026-01-01T00:00:00Z"):
    """Insert a test binding. Both updated_at and created_at are NOT NULL."""
    conn.execute(
        """
        INSERT INTO im_user_bindings(
            binding_id, im_platform, im_user_id, platform_user_id,
            role, display_name, is_active, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (binding_id, platform, user_id, f"plat-{binding_id}",
         "reviewer", f"User {binding_id}", is_active,
         created_at, updated_at),
    )


@unittest.skipUnless(
    os.environ.get("RUN_DB_TESTS", "").lower() in {"1", "true", "yes"},
    "Skipped: set RUN_DB_TESTS=1 to run database tests",
)
class TestDedupMigration(unittest.TestCase):
    """Tests require a running PostgreSQL with im_user_bindings table."""

    def setUp(self):
        self.conn = psycopg.connect(PG_DSN, row_factory=dict_row)
        self.conn.autocommit = True
        # Drop constraint so we can insert duplicates
        self.conn.execute(DROP_CONSTRAINT_SQL)
        # Clean test data
        self.conn.execute(
            "DELETE FROM im_user_bindings WHERE im_platform = 'test_dedup'"
        )

    def tearDown(self):
        # Always start clean: rollback any aborted txn, then clean up
        if not self.conn.closed:
            try:
                self.conn.rollback()
            except Exception:
                pass
            try:
                self.conn.autocommit = True
                self.conn.execute(
                    "DELETE FROM im_user_bindings WHERE im_platform = 'test_dedup'"
                )
                self.conn.execute(DEDUP_SQL)
                self.conn.execute(DROP_CONSTRAINT_SQL)
                self.conn.execute(ADD_CONSTRAINT_SQL)
            except Exception:
                pass
            self.conn.close()

    def _count_bindings(self, platform, user_id):
        row = self.conn.execute(
            "SELECT count(*) as cnt FROM im_user_bindings WHERE im_platform = %s AND im_user_id = %s",
            (platform, user_id),
        ).fetchone()
        return row["cnt"]

    def _get_remaining_binding(self, platform, user_id):
        return self.conn.execute(
            "SELECT * FROM im_user_bindings WHERE im_platform = %s AND im_user_id = %s",
            (platform, user_id),
        ).fetchone()

    def test_active_vs_inactive_keeps_active(self):
        """Active record preserved over inactive one."""
        _insert_binding(self.conn, "b-active", "test_dedup", "user1", True)
        _insert_binding(self.conn, "b-inactive", "test_dedup", "user1", False)

        self.assertEqual(self._count_bindings("test_dedup", "user1"), 2)
        self.conn.execute(DEDUP_SQL)
        self.assertEqual(self._count_bindings("test_dedup", "user1"), 1)

        remaining = self._get_remaining_binding("test_dedup", "user1")
        self.assertEqual(remaining["binding_id"], "b-active")
        self.assertTrue(remaining["is_active"])

        # Constraint should succeed now
        self.conn.execute(ADD_CONSTRAINT_SQL)

    def test_active_active_keeps_most_recently_updated(self):
        """Both active: keep the one with more recent updated_at."""
        _insert_binding(self.conn, "b-old", "test_dedup", "user2", True,
                        updated_at="2026-01-01T00:00:00Z")
        _insert_binding(self.conn, "b-new", "test_dedup", "user2", True,
                        updated_at="2026-02-01T00:00:00Z")

        self.conn.execute(DEDUP_SQL)
        self.assertEqual(self._count_bindings("test_dedup", "user2"), 1)

        remaining = self._get_remaining_binding("test_dedup", "user2")
        self.assertEqual(remaining["binding_id"], "b-new")

    def test_same_updated_at_falls_back_to_created_at(self):
        """Both active, same updated_at: fall back to created_at."""
        _insert_binding(self.conn, "b-early", "test_dedup", "user3", True,
                        updated_at="2026-01-15T00:00:00Z",
                        created_at="2026-01-01T00:00:00Z")
        _insert_binding(self.conn, "b-late", "test_dedup", "user3", True,
                        updated_at="2026-01-15T00:00:00Z",
                        created_at="2026-02-01T00:00:00Z")

        self.conn.execute(DEDUP_SQL)
        self.assertEqual(self._count_bindings("test_dedup", "user3"), 1)

        remaining = self._get_remaining_binding("test_dedup", "user3")
        self.assertEqual(remaining["binding_id"], "b-late")

    def test_all_equal_falls_back_to_binding_id(self):
        """All fields equal: binding_id DESC is the final tie-break."""
        _insert_binding(self.conn, "b-aaa", "test_dedup", "user5", True,
                        updated_at="2026-01-01T00:00:00Z",
                        created_at="2026-01-01T00:00:00Z")
        _insert_binding(self.conn, "b-zzz", "test_dedup", "user5", True,
                        updated_at="2026-01-01T00:00:00Z",
                        created_at="2026-01-01T00:00:00Z")

        self.conn.execute(DEDUP_SQL)
        self.assertEqual(self._count_bindings("test_dedup", "user5"), 1)

        remaining = self._get_remaining_binding("test_dedup", "user5")
        self.assertEqual(remaining["binding_id"], "b-zzz")  # 'z' > 'a' in DESC

    def test_no_duplicates_is_noop(self):
        """Single record per group: dedup is a no-op."""
        _insert_binding(self.conn, "b-solo", "test_dedup", "user4", True)

        self.conn.execute(DEDUP_SQL)
        self.assertEqual(self._count_bindings("test_dedup", "user4"), 1)

        remaining = self._get_remaining_binding("test_dedup", "user4")
        self.assertEqual(remaining["binding_id"], "b-solo")

        self.conn.execute(ADD_CONSTRAINT_SQL)


if __name__ == "__main__":
    unittest.main()
