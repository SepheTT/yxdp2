"""A2.2/A2.3: evidence_convergence_json column DDL + plumbing (DB tests).

Requires a reachable PostgreSQL (PG_DSN). A2.2 verifies the column exists.
"""
from __future__ import annotations

import unittest

from app.core.database import fetch_one, get_conn


class TestEclColumn(unittest.TestCase):
    def test_column_exists(self):
        with get_conn() as conn:
            row = fetch_one(
                conn,
                """SELECT 1 FROM information_schema.columns
                   WHERE table_name = 'skill_versions'
                     AND column_name = 'evidence_convergence_json'""",
            )
            self.assertIsNotNone(
                row, "skill_versions.evidence_convergence_json column is missing"
            )


if __name__ == "__main__":
    unittest.main()
