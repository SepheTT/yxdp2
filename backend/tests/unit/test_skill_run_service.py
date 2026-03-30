"""Tests for public skill run visibility and summary resolution."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.skill_run import router as skill_run_router
from app.services.skill_run_service import batch_run_summary, resolve_public_run_target


_TEST_USER_ID = "member-1"


def _mock_member():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id=_TEST_USER_ID,
        role="member",
        display_name="Member",
        auth_method="test",
    )


class TestResolvePublicRunTarget(unittest.TestCase):
    def test_private_skill_hidden_from_non_owner(self):
        conn = MagicMock()
        skill = {
            "skill_id": "sk-private",
            "skill_name": "Private Skill",
            "skill_code": "private_skill",
            "execution_profile": "general_flexible",
            "status": "published",
            "visibility_scope": "user",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }

        with patch("app.services.skill_run_service.fetch_one", return_value=skill):
            result = resolve_public_run_target(conn, "sk-private", user_id=_TEST_USER_ID, is_admin=False)

        self.assertIsNone(result["skill"])
        self.assertFalse(result["can_run"])

    def test_system_skill_can_run_without_install(self):
        conn = MagicMock()
        skill = {
            "skill_id": "sk-system",
            "skill_name": "System Skill",
            "skill_code": "system_skill",
            "execution_profile": "general_flexible",
            "status": "published",
            "visibility_scope": "system",
            "owner_user_id": "system",
            "updated_by": "system",
        }
        version = {
            "skill_version_id": "v-system",
            "runtime_mode": "default",
            "runtime_status": "ready",
        }

        with patch(
            "app.services.skill_run_service.fetch_one",
            side_effect=[skill, None, version],
        ):
            result = resolve_public_run_target(conn, "sk-system", user_id=_TEST_USER_ID, is_admin=False)

        self.assertTrue(result["can_run"])
        self.assertFalse(result["is_installed"])
        self.assertIsNone(result["effective_install_source"])


class TestSkillRunApiVisibility(unittest.TestCase):
    def setUp(self):
        from app.api.deps import get_current_user, get_db

        self.app = FastAPI()
        self.app.include_router(skill_run_router, prefix="/api/v1")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.mock_conn = MagicMock()

        self.app.dependency_overrides[get_db] = lambda: self.mock_conn
        self.app.dependency_overrides[get_current_user] = _mock_member

    def tearDown(self):
        self.app.dependency_overrides.clear()

    @patch("app.api.v1.skill_run.get_settings")
    @patch("app.services.skill_run_service.fetch_one")
    def test_run_config_private_skill_returns_404(self, mock_fetch_one, mock_settings):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {
            "skill_id": "sk-private",
            "skill_name": "Private Skill",
            "skill_code": "private_skill",
            "execution_profile": "general_flexible",
            "status": "published",
            "visibility_scope": "user",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }

        resp = self.client.get("/api/v1/skills/sk-private/run-config")
        self.assertEqual(resp.status_code, 404)


class TestBatchRunSummary(unittest.TestCase):
    def test_system_visible_skill_is_runnable_without_install(self):
        conn = MagicMock()
        skill_rows = [{
            "skill_id": "sk-system",
            "status": "published",
            "execution_profile": "general_flexible",
            "owner_user_id": "system",
            "updated_by": "system",
            "visibility_scope": "system",
        }]
        latest_pub_rows = [{
            "skill_id": "sk-system",
            "skill_version_id": "v-system",
            "runtime_mode": "default",
            "runtime_status": "ready",
            "bundle_root_path": None,
        }]

        with patch(
            "app.services.skill_run_service.fetch_all",
            side_effect=[skill_rows, [], latest_pub_rows],
        ):
            result = batch_run_summary(conn, ["sk-system"], user_id=_TEST_USER_ID)

        self.assertTrue(result["sk-system"]["can_run"])
        self.assertIsNone(result["sk-system"]["run_block_reason"])
        self.assertIsNone(result["sk-system"]["effective_install_source"])

    def test_pinned_system_install_uses_pinned_version(self):
        conn = MagicMock()
        skill_rows = [{
            "skill_id": "sk-1",
            "status": "published",
            "execution_profile": "general_flexible",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
            "visibility_scope": "user",
        }]
        install_rows = [{
            "installed_skill_id": "sk-1",
            "install_user_id": "system",
            "pin_version": True,
            "installed_version_id": "v-pinned",
        }]
        latest_pub_rows = [{
            "skill_id": "sk-1",
            "skill_version_id": "v-latest",
            "runtime_mode": "deep_agent",
            "runtime_status": "building",
            "bundle_root_path": None,
        }]
        pinned_rows = [{
            "skill_id": "sk-1",
            "skill_version_id": "v-pinned",
            "runtime_mode": "default",
            "runtime_status": "ready",
            "bundle_root_path": None,
        }]

        with patch(
            "app.services.skill_run_service.fetch_all",
            side_effect=[skill_rows, install_rows, latest_pub_rows, pinned_rows],
        ):
            result = batch_run_summary(conn, ["sk-1"], user_id=_TEST_USER_ID)

        self.assertTrue(result["sk-1"]["can_run"])
        self.assertIsNone(result["sk-1"]["run_block_reason"])
        self.assertEqual(result["sk-1"]["effective_install_source"], "system")

    def test_missing_pinned_version_blocks_even_if_newer_release_exists(self):
        conn = MagicMock()
        skill_rows = [{
            "skill_id": "sk-1",
            "status": "published",
            "execution_profile": "general_flexible",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
            "visibility_scope": "user",
        }]
        install_rows = [{
            "installed_skill_id": "sk-1",
            "install_user_id": "default",
            "pin_version": True,
            "installed_version_id": "v-pinned",
        }]
        latest_pub_rows = [{
            "skill_id": "sk-1",
            "skill_version_id": "v-latest",
            "runtime_mode": "default",
            "runtime_status": "ready",
            "bundle_root_path": None,
        }]

        with patch(
            "app.services.skill_run_service.fetch_all",
            side_effect=[skill_rows, install_rows, latest_pub_rows, []],
        ):
            result = batch_run_summary(conn, ["sk-1"], user_id=_TEST_USER_ID)

        self.assertFalse(result["sk-1"]["can_run"])
        self.assertEqual(result["sk-1"]["run_block_reason"], "no_published_version")
        self.assertEqual(result["sk-1"]["effective_install_source"], "default")


if __name__ == "__main__":
    unittest.main()
