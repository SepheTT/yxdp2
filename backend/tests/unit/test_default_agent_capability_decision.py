from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1 import skills as skills_api
from app.core.database_pg import skill_versions
from app.schemas.auth import CurrentUser
from app.schemas.chat import SendMessageRequest
from app.services.default_agent_capability_service import (
    evaluate_default_agent_auto_select,
    resolve_default_agent_execution_route,
)
from app.services.skill_service import set_default_agent_auto_select


def _skill() -> dict:
    return {
        "skill_id": "skill-1",
        "skill_name": "Reusable capability",
        "status": "published",
        "archived_at": None,
        "replaced_by_skill_id": None,
        "execution_profile": "general_flexible",
    }


def _version(**overrides) -> dict:
    value = {
        "skill_id": "skill-1",
        "skill_version_id": "version-1",
        "is_published": 1,
        "validation_result": "pass",
        "bundle_status": "ready",
        "runtime_mode": "deep_agent",
        "runtime_status": "ready",
        "clinical_intent": "Create a polished reusable artifact.",
        "default_agent_auto_select_enabled": True,
    }
    value.update(overrides)
    return value


def _verdict(*, version=None, published_version_count=1, role="member", can_run=True, route="child_run", opt_in=True):
    return evaluate_default_agent_auto_select(
        skill=_skill(),
        version=version or _version(),
        published_version_count=published_version_count,
        role=role,
        can_run=can_run,
        display_name="Reusable capability",
        display_description="Create a polished reusable artifact.",
        execution_route=route,
        require_opt_in=opt_in,
    )


class DefaultAgentCapabilityEligibilityTests(unittest.TestCase):
    def test_only_case_workspace_is_a_redirect_only_entry_shell(self) -> None:
        self.assertEqual(resolve_default_agent_execution_route("chat"), "child_run")
        self.assertEqual(resolve_default_agent_execution_route(None), "child_run")
        self.assertEqual(resolve_default_agent_execution_route("case_workspace"), "entry_shell")

    def test_version_column_is_additive_default_false(self) -> None:
        column = skill_versions.c.default_agent_auto_select_enabled

        self.assertFalse(column.nullable)
        self.assertEqual(str(column.server_default.arg).lower(), "false")

    def test_eligible_child_requires_explicit_version_opt_in(self) -> None:
        self.assertEqual(_verdict(), {"eligible": True, "reason": None})
        self.assertEqual(
            _verdict(version=_version(default_agent_auto_select_enabled=False)),
            {"eligible": False, "reason": "not_enabled"},
        )

    def test_duplicate_warn_not_ready_viewer_and_entry_shell_fail_closed(self) -> None:
        cases = [
            (_verdict(published_version_count=2), "unique_published_version_required"),
            (_verdict(version=_version(validation_result="warn")), "validation_not_approved"),
            (_verdict(version=_version(runtime_status="failed")), "runtime_not_ready"),
            (_verdict(role="viewer"), "role_not_allowed"),
            (_verdict(route="entry_shell"), "entry_shell_required"),
        ]
        for verdict, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(verdict, {"eligible": False, "reason": reason})


class DefaultAgentCapabilityToggleTests(unittest.TestCase):
    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.resolve_preferred_entry_shell", return_value="chat")
    @patch("app.services.skill_runtime_policy.resolve_runtime_policy")
    @patch("app.services.skill_service.fetch_all")
    @patch("app.services.skill_service.fetch_one")
    def test_enable_locks_skill_before_versions_and_reuses_shared_eligibility(
        self,
        mock_fetch_one,
        mock_fetch_all,
        mock_resolve,
        _mock_shell,
        mock_execute,
    ) -> None:
        mock_fetch_one.side_effect = [_skill(), {"display_description": "Public description"}]
        mock_fetch_all.return_value = [_version(default_agent_auto_select_enabled=False)]
        mock_resolve.return_value = {
            "can_run": True,
            "version_id": "version-1",
            "version": _version(default_agent_auto_select_enabled=False),
        }

        result = set_default_agent_auto_select(
            object(),
            skill_id="skill-1",
            version_id="version-1",
            enabled=True,
            actor_user_id="admin-1",
        )

        self.assertTrue(result["default_agent_auto_select_enabled"])
        self.assertIn("FROM skills", mock_fetch_one.call_args_list[0].args[1])
        self.assertIn("FOR UPDATE", mock_fetch_one.call_args_list[0].args[1])
        self.assertIn("FROM skill_versions", mock_fetch_all.call_args_list[0].args[1])
        self.assertIn("FOR UPDATE", mock_fetch_all.call_args_list[0].args[1])
        mock_execute.assert_called_once()

    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.fetch_all")
    @patch("app.services.skill_service.fetch_one")
    def test_disable_is_always_allowed_for_an_existing_exact_version(
        self,
        mock_fetch_one,
        mock_fetch_all,
        mock_execute,
    ) -> None:
        mock_fetch_one.return_value = _skill()
        mock_fetch_all.return_value = [
            _version(validation_result="warn", runtime_status="failed", default_agent_auto_select_enabled=True),
            _version(skill_version_id="version-2", is_published=1),
        ]

        result = set_default_agent_auto_select(
            object(),
            skill_id="skill-1",
            version_id="version-1",
            enabled=False,
            actor_user_id="admin-1",
        )

        self.assertFalse(result["default_agent_auto_select_enabled"])
        mock_execute.assert_called_once()

    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.resolve_preferred_entry_shell", return_value=None)
    @patch("app.services.skill_runtime_policy.resolve_runtime_policy")
    @patch("app.services.skill_service.fetch_all")
    @patch("app.services.skill_service.fetch_one")
    def test_enable_rejects_duplicate_published_versions(
        self,
        mock_fetch_one,
        mock_fetch_all,
        mock_resolve,
        _mock_shell,
        mock_execute,
    ) -> None:
        mock_fetch_one.side_effect = [_skill(), {"display_description": "Public description"}]
        mock_fetch_all.return_value = [
            _version(default_agent_auto_select_enabled=False),
            _version(skill_version_id="version-2", is_published=1),
        ]
        mock_resolve.return_value = {"can_run": True, "version_id": "version-1"}

        with self.assertRaisesRegex(ValueError, "unique_published_version_required"):
            set_default_agent_auto_select(
                object(),
                skill_id="skill-1",
                version_id="version-1",
                enabled=True,
                actor_user_id="admin-1",
            )
        mock_execute.assert_not_called()


class DefaultAgentCapabilityToggleRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = FastAPI()
        self.app.include_router(skills_api.router, prefix="/api/v1")
        self.app.dependency_overrides[get_db] = lambda: object()
        self.client = TestClient(self.app, raise_server_exceptions=False)

    def tearDown(self) -> None:
        self.app.dependency_overrides.clear()

    def _actor(self, role: str) -> CurrentUser:
        return CurrentUser(
            user_id=f"{role}-1",
            role=role,
            display_name=role.title(),
            auth_method="test",
        )

    @patch("app.api.v1.skills.set_default_agent_auto_select")
    def test_only_admin_can_toggle(self, mock_toggle) -> None:
        mock_toggle.return_value = {
            "skill_id": "skill-1",
            "skill_version_id": "version-1",
            "default_agent_auto_select_enabled": True,
        }
        path = "/api/v1/skills/skill-1/versions/version-1/default-agent-auto-select"
        for role in ("viewer", "member"):
            with self.subTest(role=role):
                self.app.dependency_overrides[get_current_user] = lambda role=role: self._actor(role)
                response = self.client.patch(path, json={"enabled": True})
                self.assertEqual(response.status_code, 403)
        mock_toggle.assert_not_called()

        self.app.dependency_overrides[get_current_user] = lambda: self._actor("admin")
        response = self.client.patch(path, json={"enabled": True})

        self.assertEqual(response.status_code, 200)
        mock_toggle.assert_called_once()


class DefaultAgentStructuredTargetTests(unittest.TestCase):
    @patch("app.services.skill_runtime_policy.resolve_runtime_policy")
    def test_requested_target_freezes_exact_resolved_version_with_real_role(self, mock_resolve) -> None:
        from app.api.v1.chat import _freeze_default_agent_target

        mock_resolve.return_value = {
            "can_run": True,
            "version_id": "version-exact",
            "skill": {"skill_name": "Exact Capability"},
            "version": {"clinical_intent": "Create the selected artifact."},
        }

        target = _freeze_default_agent_target(
            object(),
            skill_id="skill-exact",
            user_id="member-1",
            user_role="member",
            source="requested",
        )

        self.assertEqual(target, {
            "source": "requested",
            "skill_id": "skill-exact",
            "skill_version_id": "version-exact",
            "skill_name": "Exact Capability",
            "description": "Create the selected artifact.",
        })
        self.assertFalse(mock_resolve.call_args.kwargs["is_admin"])
        self.assertEqual(mock_resolve.call_args.kwargs["require_general"], False)

    @patch("app.services.skill_runtime_policy.resolve_runtime_policy")
    def test_viewer_target_fails_before_resolution(self, mock_resolve) -> None:
        from app.api.v1.chat import _freeze_default_agent_target

        with self.assertRaisesRegex(ValueError, "structured_skill_target_not_runnable"):
            _freeze_default_agent_target(
                object(),
                skill_id="skill-exact",
                user_id="viewer-1",
                user_role="viewer",
                source="requested",
            )
        mock_resolve.assert_not_called()

    def test_old_chat_request_remains_valid_without_requested_skill_id(self) -> None:
        request = SendMessageRequest(content="ordinary question")

        self.assertIsNone(request.requested_skill_id)


class PublishMutationLockOrderTests(unittest.TestCase):
    @patch("app.services.skill_normalizer.publish_gate.validate_skill_publish")
    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.fetch_one")
    def test_rollback_locks_skill_before_version(
        self,
        mock_fetch_one,
        _mock_execute,
        _mock_validate,
    ) -> None:
        from app.services.skill_service import rollback_skill

        mock_fetch_one.side_effect = [
            {"skill_id": "skill-1", "status": "published", "archived_at": None},
            {"skill_version_id": "version-1"},
            # Rollback also re-runs the V2 publish gate before flipping
            # is_published; a non-workflow version makes it a no-op.
            {"runtime_mode": "default"},
        ]

        rollback_skill(object(), "skill-1", "v1")

        self.assertIn("FROM skills", mock_fetch_one.call_args_list[0].args[1])
        self.assertIn("FOR UPDATE", mock_fetch_one.call_args_list[0].args[1])
        self.assertIn("FROM skill_versions", mock_fetch_one.call_args_list[1].args[1])
        self.assertIn("FOR UPDATE", mock_fetch_one.call_args_list[1].args[1])

    @patch("app.services.skill_normalizer.restriction._emit_event")
    @patch("app.services.skill_normalizer.restriction.check_restriction_trigger", return_value=False)
    @patch("app.services.skill_normalizer.restriction.execute")
    @patch("app.services.skill_normalizer.restriction.fetch_one")
    def test_alert_downgrade_locks_skill_before_alert_version_and_before_mutation(
        self,
        mock_fetch_one,
        mock_execute,
        _mock_restriction,
        _mock_event,
    ) -> None:
        from app.services.skill_normalizer.restriction import resolve_alert

        alert = {
            "alert_id": "alert-1",
            "skill_version_id": "version-1",
            "metric_name": "empty_evidence_ratio",
            "created_at": "2026-07-23T00:00:00Z",
            "resolved_at": None,
            "skill_id": "skill-1",
            "version_label": "v1",
        }
        mock_fetch_one.side_effect = [
            alert,
            {"skill_id": "skill-1"},
            alert,
            {"status": "published", "archived_at": None},
            None,
        ]

        resolve_alert(
            object(),
            alert_id="alert-1",
            action="downgrade_to_draft",
            note="unsafe publication",
            resolved_by="admin-1",
            notifier=lambda *_args: None,
        )

        queries = [call.args[1] for call in mock_fetch_one.call_args_list[:3]]
        self.assertNotIn("FOR UPDATE", queries[0])
        self.assertIn("FROM skills", queries[1])
        self.assertIn("FOR UPDATE", queries[1])
        self.assertIn("JOIN skill_versions", queries[2])
        self.assertIn("FOR UPDATE OF a, sv", queries[2])
        first_write_sql = mock_execute.call_args_list[0].args[1]
        self.assertIn("UPDATE skill_versions", first_write_sql)


if __name__ == "__main__":
    unittest.main()
