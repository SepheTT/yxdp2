from __future__ import annotations

import unittest

from app.services.skill_predicates import (
    active_published_sql,
    drift_sql,
    is_skill_active_published,
    is_skill_drift,
)


class TestSkillPredicates(unittest.TestCase):
    def test_active_published_requires_published_and_empty_archived_at(self):
        self.assertTrue(is_skill_active_published({"status": "published", "archived_at": None}))
        self.assertTrue(is_skill_active_published({"status": "published", "archived_at": "   "}))
        self.assertFalse(is_skill_active_published({"status": "published", "archived_at": "2026-04-27T10:00:00Z"}))
        self.assertFalse(is_skill_active_published({"status": "archived", "archived_at": None}))

    def test_drift_is_non_archived_with_archived_at(self):
        self.assertTrue(is_skill_drift({"status": "published", "archived_at": "2026-04-27T10:00:00Z"}))
        self.assertTrue(is_skill_drift({"status": "draft", "archived_at": "2026-04-27T10:00:00Z"}))
        self.assertFalse(is_skill_drift({"status": "archived", "archived_at": "2026-04-27T10:00:00Z"}))
        self.assertFalse(is_skill_drift({"status": "published", "archived_at": ""}))

    def test_sql_helpers_support_aliases(self):
        self.assertEqual(
            active_published_sql("s"),
            "(s.status = 'published' AND NULLIF(BTRIM(s.archived_at), '') IS NULL)",
        )
        self.assertEqual(
            drift_sql("s"),
            "(s.status != 'archived' AND NULLIF(BTRIM(s.archived_at), '') IS NOT NULL)",
        )


if __name__ == "__main__":
    unittest.main()
