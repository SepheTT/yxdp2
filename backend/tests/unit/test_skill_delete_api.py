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


if __name__ == "__main__":
    unittest.main()
