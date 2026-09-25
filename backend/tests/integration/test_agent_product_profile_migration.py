from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import os
import unittest

import psycopg


@unittest.skipUnless(os.getenv("RUN_PG_INTEGRATION_TESTS") == "1", "set RUN_PG_INTEGRATION_TESTS=1")
class AgentProductProfileMigrationIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.getenv("PG_DSN", DEFAULT_TEST_PG_DSN))
        self.conn.autocommit = False

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def test_fresh_and_existing_rows_remain_null_and_runs_are_unchanged(self):
        before_runs = tuple(self.conn.execute(
            "SELECT (SELECT COUNT(*) FROM general_runs), (SELECT COUNT(*) FROM review_runs)"
        ).fetchone())
        before_profiles = self.conn.execute(
            "SELECT COUNT(*) FROM skills WHERE agent_product_profile_json IS NOT NULL"
        ).fetchone()[0]

        self.conn.execute("CREATE TEMP TABLE phase1_skills (skill_id VARCHAR PRIMARY KEY)")
        self.conn.execute("INSERT INTO phase1_skills(skill_id) VALUES ('existing')")
        self.conn.execute("ALTER TABLE phase1_skills ADD COLUMN IF NOT EXISTS agent_product_profile_json JSONB")
        self.assertIsNone(self.conn.execute(
            "SELECT agent_product_profile_json FROM phase1_skills WHERE skill_id = 'existing'"
        ).fetchone()[0])

        self.conn.execute("ALTER TABLE skills ADD COLUMN IF NOT EXISTS agent_product_profile_json JSONB")
        after_profiles = self.conn.execute(
            "SELECT COUNT(*) FROM skills WHERE agent_product_profile_json IS NOT NULL"
        ).fetchone()[0]
        self.assertEqual(before_profiles, after_profiles)
        after_runs = tuple(self.conn.execute(
            "SELECT (SELECT COUNT(*) FROM general_runs), (SELECT COUNT(*) FROM review_runs)"
        ).fetchone())
        self.assertEqual(before_runs, after_runs)


if __name__ == "__main__":
    unittest.main()
