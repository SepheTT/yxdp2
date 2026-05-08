import unittest
from unittest.mock import patch

from app.services.skill_lifecycle_service import compute_lifecycle_impact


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


if __name__ == "__main__":
    unittest.main()
