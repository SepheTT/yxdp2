from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services.agent_exposure_service import evaluate_agent_exposure


def profile(enabled=True):
    return {
        "schema_version": "agent_product_profile_v1",
        "agent_enabled": enabled,
        "display_name": "处方点评助手",
        "short_description": "帮助药师完成处方合理性点评并整理依据。",
        "use_cases": ["门诊处方点评"],
        "product_category": "medication_review",
        "tags": [],
    }


def skill(**overrides):
    value = {
        "skill_id": "skill-1",
        "skill_name": "Skill",
        "skill_code": "skill",
        "status": "published",
        "archived_at": None,
        "visibility_scope": "system",
        "owner_user_id": "owner",
        "updated_by": "owner",
        "execution_profile": "general_flexible",
        "agent_product_profile_json": profile(),
    }
    value.update(overrides)
    return value


def version(version_id="v1", **overrides):
    value = {
        "skill_id": "skill-1",
        "skill_version_id": version_id,
        "is_published": 1,
        "created_at": version_id,
        "runtime_mode": "default",
        "runtime_adapter": "prompt",
        "runtime_status": "ready",
        "bundle_status": "ready",
        "entry_shell_policy": "chat",
        "launch_contract_json": '{"mode":"chat","result_surface":"chat_session","runner_scope":"general"}',
        "output_object_types_json": '["text"]',
    }
    value.update(overrides)
    return value


SUBJECT = {"user_id": "member", "role": "member", "department": None, "is_department_head": False, "simulated": True}


class AgentExposureServiceTests(unittest.TestCase):
    def evaluate(self, skill_row=None, versions=None, installs=None, runtime=None):
        skill_row = skill_row or skill()
        versions = [version()] if versions is None else versions
        installs = [] if installs is None else installs
        runtime = runtime or {"can_run": True, "version_id": "v1", "relationship": "system_distribution", "reason": None}
        with (
            patch("app.services.agent_exposure_service.fetch_one", return_value=skill_row),
            patch("app.services.agent_exposure_service.fetch_all", side_effect=[versions, installs]),
            patch("app.services.agent_exposure_service.resolve_runtime_policy", return_value=runtime),
        ):
            return evaluate_agent_exposure(object(), "skill-1", subject=SUBJECT)

    def test_eligible_uses_resolver_version_and_relationship(self):
        result = self.evaluate()
        self.assertTrue(result["eligible"])
        self.assertEqual(result["resolved_version_id"], "v1")
        self.assertEqual(result["relationship"], "system_distribution")

    def test_profile_reasons_and_precise_validation_are_preserved(self):
        missing = self.evaluate(skill(agent_product_profile_json=None))
        self.assertEqual(missing["primary_reason"], "agent_profile_missing")
        invalid = self.evaluate(skill(agent_product_profile_json={"schema_version": "bad", "agent_enabled": True}))
        self.assertIn("agent_profile_invalid", invalid["reason_codes"])
        self.assertIn("agent_profile_schema_version_invalid", {
            item["code"] for item in invalid["profile"]["validation"]["errors"]
        })

    def test_hidden_substrate_precedes_other_defects(self):
        result = self.evaluate(
            skill_row=skill(agent_product_profile_json=None),
            versions=[version(runtime_adapter="default_chat_agent")],
        )
        self.assertEqual(result["primary_reason"], "hidden_platform_substrate")

    def test_all_reasons_include_scope_multiple_version_and_stale_pin(self):
        result = self.evaluate(
            skill_row=skill(visibility_scope="org"),
            versions=[version("v2"), version("v1")],
            installs=[{"pin_version": True, "installed_version_id": "old", "user_id": "member"}],
        )
        self.assertTrue({"invalid_visibility_scope", "multiple_published_versions", "stale_version_pin"}.issubset(result["reason_codes"]))

    def test_viewer_has_no_launch_grant(self):
        with (
            patch("app.services.agent_exposure_service.fetch_one", return_value=skill()),
            patch("app.services.agent_exposure_service.fetch_all", side_effect=[[version()], []]),
            patch("app.services.agent_exposure_service.resolve_runtime_policy", return_value={"can_run": True, "version_id": "v1", "relationship": "system_distribution"}),
        ):
            result = evaluate_agent_exposure(object(), "skill-1", subject={**SUBJECT, "role": "viewer"})
        self.assertIn("permission_denied", result["reason_codes"])
        self.assertTrue(result["can_browse"])
        self.assertFalse(result["can_launch"])

    def test_current_user_active_install_grants_private_agent_read(self):
        with (
            patch("app.services.agent_exposure_service.fetch_one", return_value=skill(visibility_scope="user", owner_user_id="other")),
            patch("app.services.agent_exposure_service.fetch_all", side_effect=[
                [version()],
                [{"pin_version": False, "installed_version_id": None, "user_id": "member"}],
            ]),
            patch("app.services.agent_exposure_service.resolve_runtime_policy", return_value={
                "can_run": True,
                "version_id": "v1",
                "relationship": "user_install",
                "reason": None,
            }),
        ):
            result = evaluate_agent_exposure(object(), "skill-1", subject=SUBJECT)
        self.assertTrue(result["can_browse"])
        self.assertTrue(result["can_launch"])
        self.assertEqual(result["relationship"], "user_install")

    def test_unknown_resolver_reason_fails_contract(self):
        with self.assertRaisesRegex(RuntimeError, "unmapped Agent resolver reason"):
            self.evaluate(runtime={"can_run": False, "reason": "new_unmapped_reason"})


if __name__ == "__main__":
    unittest.main()
