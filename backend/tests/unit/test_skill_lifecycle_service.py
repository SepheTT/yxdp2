import unittest
from unittest.mock import MagicMock, patch

from app.services.skill_lifecycle_service import _can_delete, archive_skill, compute_lifecycle_impact, restore_skill


class SkillLifecycleImpactTests(unittest.TestCase):
    @patch("app.services.skill_lifecycle_service.fetch_one")
    def test_compute_lifecycle_impact_counts_case_and_top_level_general_runs(self, mock_fetch_one):
        conn = object()
        mock_fetch_one.side_effect = [
            {"cnt": 2},  # active installs
            {"cnt": 1},  # archived installs
            {"cnt": 5},  # historical unified runs
            {"cnt": 3},  # pinned sessions
            {"cnt": 4},  # scheduled tasks
            {"cnt": 1},  # listings
            {"cnt": 2},  # replacement references
        ]

        impact = compute_lifecycle_impact(conn, "skill-123")

        historical_sql = mock_fetch_one.call_args_list[2].args[1]
        historical_params = mock_fetch_one.call_args_list[2].args[2]
        self.assertIn("FROM production_skill_runs_view srv", historical_sql)
        self.assertIn("LEFT JOIN review_runs rr", historical_sql)
        self.assertIn("LEFT JOIN general_runs gr", historical_sql)
        self.assertIn("COALESCE(rr.external_run_id, gr.external_run_id) IS NULL", historical_sql)
        self.assertIn("srv.runner_scope = 'case'", historical_sql)
        self.assertIn("srv.runner_scope = 'general' AND srv.parent_run_id IS NULL", historical_sql)
        self.assertEqual(historical_params, ("skill-123",))

        self.assertEqual(impact["active_install_count"], 2)
        self.assertEqual(impact["archived_install_count"], 1)
        self.assertEqual(impact["historical_run_count"], 5)
        self.assertEqual(impact["pinned_session_count"], 3)
        self.assertEqual(impact["scheduled_task_count"], 4)
        self.assertEqual(impact["listing_count"], 1)
        self.assertEqual(impact["replacement_of_count"], 2)

    @patch("app.services.chat_service.utc_now_iso", return_value="2026-05-10T10:00:00+00:00")
    @patch("app.services.skill_lifecycle_service.fetch_one")
    @patch("app.services.skill_lifecycle_service.execute")
    def test_archive_skill_can_mark_replacement(self, mock_execute, mock_fetch_one, _mock_now):
        conn = MagicMock()
        mock_fetch_one.side_effect = [
            {"skill_id": "old-skill", "status": "published"},
            {"skill_id": "new-skill", "status": "published"},
            {"cnt": 0},
            {"cnt": 0},
            {"cnt": 0},
            {"cnt": 0},
            {"cnt": 0},
            {"cnt": 0},
            {"cnt": 0},
            {
                "skill_id": "old-skill",
                "status": "archived",
                "replaced_by_skill_id": "new-skill",
                "replaced_at": "2026-05-10T10:00:00+00:00",
                "replacement_reason": "rebuilt as table batch",
            },
        ]

        result = archive_skill(
            conn,
            "old-skill",
            archived_by="admin-1",
            reason="旧资产替换",
            replaced_by_skill_id="new-skill",
            replacement_reason="rebuilt as table batch",
        )

        update_sql = mock_execute.call_args_list[0].args[1]
        update_params = mock_execute.call_args_list[0].args[2]
        self.assertIn("replaced_by_skill_id = %s", update_sql)
        self.assertIn("replaced_at = %s", update_sql)
        self.assertIn("replacement_reason = %s", update_sql)
        self.assertEqual(update_params[3], "new-skill")
        self.assertEqual(update_params[4], "2026-05-10T10:00:00+00:00")
        self.assertEqual(update_params[5], "rebuilt as table batch")
        self.assertEqual(result["skill"]["replaced_by_skill_id"], "new-skill")

    @patch("app.services.chat_service.utc_now_iso", return_value="2026-05-10T10:05:00+00:00")
    @patch("app.services.skill_lifecycle_service.fetch_one")
    @patch("app.services.skill_lifecycle_service.execute")
    def test_restore_skill_clears_replacement_marker(self, mock_execute, mock_fetch_one, _mock_now):
        conn = MagicMock()
        mock_fetch_one.side_effect = [
            {"skill_id": "old-skill", "status": "archived", "execution_profile": "general_flexible", "replaced_by_skill_id": "new-skill"},
            {"skill_version_id": "version-1"},
            {"skill_id": "old-skill", "status": "published", "replaced_by_skill_id": None},
        ]

        restored = restore_skill(conn, "old-skill")

        update_sql = mock_execute.call_args.args[1]
        self.assertIn("replaced_by_skill_id = NULL", update_sql)
        self.assertIn("replaced_at = NULL", update_sql)
        self.assertIn("replacement_reason = NULL", update_sql)
        self.assertIsNone(restored["replaced_by_skill_id"])

    @patch("app.services.skill_lifecycle_service.fetch_one")
    @patch("app.services.skill_lifecycle_service.execute")
    def test_restore_skill_requires_published_version(self, mock_execute, mock_fetch_one):
        conn = MagicMock()
        mock_fetch_one.side_effect = [
            {"skill_id": "old-skill", "status": "archived", "execution_profile": "general_flexible"},
            None,
        ]

        with self.assertRaisesRegex(ValueError, "published version"):
            restore_skill(conn, "old-skill")

        mock_execute.assert_not_called()
        conn.commit.assert_not_called()

    def test_replacement_target_blocks_delete(self):
        can_delete, reasons = _can_delete(
            "archived",
            {
                "active_install_count": 0,
                "archived_install_count": 0,
                "historical_run_count": 0,
                "pinned_session_count": 0,
                "scheduled_task_count": 0,
                "replacement_of_count": 1,
            },
        )

        self.assertFalse(can_delete)
        self.assertIn("replacement_target_exists", reasons)

    @patch("app.services.skill_lifecycle_service.fetch_one")
    def test_archive_skill_requires_published_replacement(self, mock_fetch_one):
        conn = MagicMock()
        mock_fetch_one.side_effect = [
            {"skill_id": "old-skill", "status": "published"},
            {"skill_id": "draft-skill", "status": "draft"},
        ]

        with self.assertRaisesRegex(ValueError, "replacement skill must be published"):
            archive_skill(
                conn,
                "old-skill",
                archived_by="admin-1",
                replaced_by_skill_id="draft-skill",
            )


if __name__ == "__main__":
    unittest.main()
