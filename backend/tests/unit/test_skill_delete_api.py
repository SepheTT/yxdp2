from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser

_ADMIN_USER = CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test")


class _SkillDeleteTestBase(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        self.mock_conn = MagicMock()

        app.dependency_overrides[get_db] = lambda: self.mock_conn
        app.dependency_overrides[get_current_user] = lambda: _ADMIN_USER

    def tearDown(self):
        app.dependency_overrides.clear()


class TestSkillDeleteApi(_SkillDeleteTestBase):
    @patch("app.services.skill_lifecycle_service.guarded_delete_skill", return_value={"deleted": True, "force": False})
    @patch("app.api.v1.skills.fetch_one", return_value={"skill_id": "skill-1", "status": "archived"})
    def test_delete_skill_route_returns_ok_envelope(self, _mock_fetch_one, mock_guarded_delete):
        resp = self.client.delete("/api/v1/skills/skill-1")

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["success"])
        self.assertEqual(resp.json()["data"]["skill_id"], "skill-1")
        mock_guarded_delete.assert_called_once_with(self.mock_conn, "skill-1", force=False)

    @patch("app.api.v1.skills.fetch_one", return_value=None)
    def test_delete_skill_route_maps_missing_skill_to_404(self, _mock_fetch_one):
        resp = self.client.delete("/api/v1/skills/missing-skill")

        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.json()["detail"], "skill not found")


class TestSkillDeleteService(unittest.TestCase):
    @patch("app.services.skill_service.delete_skill_data_tables")
    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.fetch_one", return_value={"skill_id": "skill-1"})
    def test_delete_skill_service_cleans_children_before_parent(
        self,
        _mock_fetch_one,
        mock_execute,
        mock_delete_tables,
    ):
        from app.services.skill_service import delete_skill

        delete_skill(MagicMock(), "skill-1")

        statements = [call.args[1] for call in mock_execute.call_args_list]
        # Eval tables are deleted first (FK order: feedback → gradings → runs → iterations → cases)
        self.assertIn("DELETE FROM skill_eval_feedback", statements[0])
        self.assertIn("DELETE FROM skill_eval_gradings", statements[1])
        self.assertIn("DELETE FROM skill_eval_runs", statements[2])
        self.assertIn("DELETE FROM skill_eval_iterations", statements[3])
        self.assertIn("DELETE FROM skill_eval_cases", statements[4])
        # Then original tables
        self.assertIn("DELETE FROM sandbox_runs", statements[5])
        self.assertIn("UPDATE general_runs", statements[6])
        self.assertIn("DELETE FROM library_saved_artifacts", statements[7])
        self.assertIn("DELETE FROM general_run_events", statements[8])
        self.assertIn("DELETE FROM general_runs", statements[9])
        self.assertIn("DELETE FROM skill_versions", statements[-2])
        self.assertIn("DELETE FROM skills", statements[-1])
        mock_delete_tables.assert_called_once()


if __name__ == "__main__":
    unittest.main()
