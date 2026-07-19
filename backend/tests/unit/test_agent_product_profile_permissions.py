from __future__ import annotations

import unittest
from unittest.mock import patch

from app.schemas.auth import CurrentUser
from app.services.agent_product_profile_service import (
    AgentProductProfileServiceError,
    save_agent_product_profile,
)


def user(user_id="owner", role="member"):
    return CurrentUser(user_id=user_id, role=role, display_name=user_id, auth_method="test")


def profile(enabled=False):
    value = {"schema_version": "agent_product_profile_v1", "agent_enabled": enabled}
    if enabled:
        value.update({
            "display_name": "处方点评助手",
            "short_description": "帮助药师完成处方合理性点评并整理依据。",
            "use_cases": ["门诊处方点评"],
            "product_category": "medication_review",
            "tags": [],
        })
    return value


class AgentProductProfilePermissionTests(unittest.TestCase):
    def skill(self, **overrides):
        value = {
            "skill_id": "skill-1",
            "skill_name": "Skill",
            "owner_user_id": "owner",
            "updated_by": "owner",
            "publish_restricted": False,
            "agent_product_profile_json": None,
        }
        value.update(overrides)
        return value

    @patch("app.services.agent_product_profile_service.execute")
    @patch("app.services.agent_product_profile_service.fetch_one")
    def test_owner_and_admin_can_save_disabled_draft(self, fetch_one, execute):
        for actor in (user(), user("admin", "admin")):
            fetch_one.return_value = self.skill()
            result = save_agent_product_profile(object(), "skill-1", profile(False), actor=actor)
            self.assertEqual(result["updated_by"], actor.user_id)
        self.assertEqual(execute.call_count, 2)

    @patch("app.services.agent_product_profile_service.execute")
    @patch("app.services.agent_product_profile_service.fetch_one")
    def test_non_owner_is_denied_without_write(self, fetch_one, execute):
        fetch_one.return_value = self.skill()
        with self.assertRaisesRegex(AgentProductProfileServiceError, "agent_profile_edit_forbidden"):
            save_agent_product_profile(object(), "skill-1", profile(False), actor=user("other"))
        execute.assert_not_called()

    @patch("app.services.agent_product_profile_service.execute")
    @patch("app.services.agent_product_profile_service.fetch_one")
    def test_viewer_is_denied_even_if_legacy_owner_field_matches(self, fetch_one, execute):
        fetch_one.return_value = self.skill(owner_user_id="viewer")
        with self.assertRaisesRegex(AgentProductProfileServiceError, "agent_profile_edit_forbidden"):
            save_agent_product_profile(object(), "skill-1", profile(False), actor=user("viewer", "viewer"))
        execute.assert_not_called()

    @patch("app.services.agent_product_profile_service.execute")
    @patch("app.services.agent_product_profile_service.consume_approval_token", return_value=False)
    @patch("app.services.agent_product_profile_service.fetch_one")
    def test_restricted_enable_requires_atomic_token(self, fetch_one, consume, execute):
        fetch_one.return_value = self.skill(publish_restricted=True)
        with self.assertRaisesRegex(AgentProductProfileServiceError, "approval_token_required"):
            save_agent_product_profile(object(), "skill-1", profile(True), actor=user())
        consume.assert_called_once()
        execute.assert_not_called()

    @patch("app.services.agent_product_profile_service.execute")
    @patch("app.services.agent_product_profile_service.consume_approval_token", return_value=True)
    @patch("app.services.agent_product_profile_service.fetch_one")
    def test_valid_token_is_consumed_before_same_transaction_update(self, fetch_one, consume, execute):
        fetch_one.return_value = self.skill(publish_restricted=True)
        result = save_agent_product_profile(
            object(), "skill-1", profile(True), actor=user(), approval_token_id="token-1"
        )
        self.assertTrue(result["profile"]["agent_enabled"])
        consume.assert_called_once_with(
            unittest.mock.ANY,
            skill_id="skill-1",
            token_id="token-1",
            consumed_by="owner",
        )
        execute.assert_called_once()


if __name__ == "__main__":
    unittest.main()
