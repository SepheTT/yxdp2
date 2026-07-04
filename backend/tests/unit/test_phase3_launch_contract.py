from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


class TestPhase3LaunchContract(unittest.TestCase):
    @patch("app.services.skill_service.resolve_skill_authoring_bundle")
    @patch("app.services.skill_service.infer_skill_scope", return_value="general")
    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.fetch_one")
    @patch("app.services.launch_contract_service.infer_launch_contract")
    def test_create_skill_version_persists_explicit_valid_launch_contract_without_inference(
        self,
        mock_infer_launch_contract,
        mock_fetch_one,
        mock_execute,
        mock_infer_skill_scope,
        mock_resolve_authoring_bundle,
    ) -> None:
        from app.core.database import dumps_json
        from app.services.skill_service import create_skill_version

        explicit = {
            "mode": "chat",
            "entry_label": "立即对话",
            "result_surface": "chat_session",
            "supports_inline_edit": False,
            "export_formats": [],
            "history_mode": "session",
        }
        mock_resolve_authoring_bundle.return_value = {
            "section_schema": None,
            "facts_contract": None,
            "report_template": None,
            "authoring_meta": None,
        }
        mock_fetch_one.side_effect = [
            {
                "skill_id": "skill-1",
                "execution_profile": "general_flexible",
                "skill_scope": "general",
                "capability_type": None,
                "applicable_review_type": "general_task",
            },
            None,
            None,
            None,
        ]

        version_id = create_skill_version(
            MagicMock(),
            "skill-1",
            {
                "version_label": "draft-v1",
                "logic_notes": "hello",
                "input_schema": {},
                "output_schema": {},
                "skill_config": {},
                "runtime_mode": "default",
                "rule_templates": [],
                "risk_mapping_rules": [],
                "launch_contract": explicit,
            },
        )

        self.assertTrue(version_id)
        mock_infer_launch_contract.assert_not_called()
        execute_args = mock_execute.call_args.args[2]
        self.assertIn(dumps_json(explicit), execute_args)

    @patch("app.services.skill_service.resolve_skill_authoring_bundle")
    @patch("app.services.launch_contract_service.infer_launch_contract")
    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.fetch_one")
    def test_create_skill_version_persists_inferred_launch_contract_when_missing(
        self,
        mock_fetch_one,
        mock_execute,
        mock_infer_launch_contract,
        mock_resolve_authoring_bundle,
    ) -> None:
        from app.core.database import dumps_json
        from app.services.skill_service import create_skill_version

        inferred = {
            "mode": "chat",
            "entry_label": "开始对话",
            "result_surface": "chat_session",
            "supports_inline_edit": False,
            "export_formats": [],
            "history_mode": "session",
        }
        mock_infer_launch_contract.return_value = inferred
        mock_resolve_authoring_bundle.return_value = {
            "section_schema": None,
            "facts_contract": None,
            "report_template": None,
            "authoring_meta": None,
        }
        mock_fetch_one.side_effect = [
            {
                "skill_id": "skill-1",
                "execution_profile": "general_flexible",
                "skill_scope": "general",
                "capability_type": None,
                "applicable_review_type": "general_task",
            },
            None,
            None,
            None,
        ]

        version_id = create_skill_version(
            MagicMock(),
            "skill-1",
            {
                "version_label": "draft-v1",
                "logic_notes": "hello",
                "input_schema": {},
                "output_schema": {},
                "skill_config": {},
                "runtime_mode": "default",
                "rule_templates": [],
                "risk_mapping_rules": [],
            },
        )

        self.assertTrue(version_id)
        mock_infer_launch_contract.assert_called_once()
        execute_args = mock_execute.call_args.args[2]
        self.assertIn(dumps_json(inferred), execute_args)

    @patch("app.services.skill_service.resolve_skill_authoring_bundle")
    @patch("app.services.launch_contract_service.infer_launch_contract")
    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.fetch_one")
    def test_create_skill_version_falls_back_to_inference_when_explicit_contract_is_invalid(
        self,
        mock_fetch_one,
        mock_execute,
        mock_infer_launch_contract,
        mock_resolve_authoring_bundle,
    ) -> None:
        from app.core.database import dumps_json
        from app.services.skill_service import create_skill_version

        inferred = {
            "mode": "workspace",
            "entry_label": "打开工作台",
            "result_surface": "workspace_editor",
            "supports_inline_edit": True,
            "export_formats": [],
            "history_mode": "session",
        }
        mock_infer_launch_contract.return_value = inferred
        mock_resolve_authoring_bundle.return_value = {
            "section_schema": None,
            "facts_contract": None,
            "report_template": None,
            "authoring_meta": None,
        }
        mock_fetch_one.side_effect = [
            {
                "skill_id": "skill-1",
                "execution_profile": "general_flexible",
                "skill_scope": "general",
                "capability_type": None,
                "applicable_review_type": "general_task",
            },
            None,
            None,
            None,
        ]

        version_id = create_skill_version(
            MagicMock(),
            "skill-1",
            {
                "version_label": "draft-v2",
                "logic_notes": "hello",
                "input_schema": {},
                "output_schema": {},
                "skill_config": {},
                "runtime_mode": "deep_agent",
                "runtime_adapter": "deep_agent",
                "rule_templates": [],
                "risk_mapping_rules": [],
                "launch_contract": {
                    "mode": "chat",
                    "entry_label": "非法",
                    "result_surface": "workspace_editor",
                },
            },
        )

        self.assertTrue(version_id)
        mock_infer_launch_contract.assert_called_once()
        execute_args = mock_execute.call_args.args[2]
        self.assertIn(dumps_json(inferred), execute_args)

    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.fetch_one")
    @patch("app.services.launch_contract_service.infer_launch_contract")
    def test_publish_version_refreshes_launch_contract_json(
        self,
        mock_infer_launch_contract,
        mock_fetch_one,
        mock_execute,
    ) -> None:
        from app.core.database import dumps_json
        from app.services.skill_service import publish_version

        refreshed = {
            "mode": "job",
            "entry_label": "开始分析",
            "result_surface": "artifact_preview",
            "supports_inline_edit": False,
            "export_formats": [],
            "history_mode": "runs",
        }
        mock_infer_launch_contract.return_value = refreshed
        mock_fetch_one.side_effect = [
            {
                "validation_result": "pass",
                "clinical_intent": "intent",
                "rule_templates_json": "[]",
                "input_schema_json": "{}",
                "runtime_mode": "default",
                "agent_policy_json": None,
                "origin_listing_id": None,
                "compiled_dsl_json": "{}",
            },
            {
                "skill_id": "skill-1",
                "execution_profile": "general_flexible",
                "visibility_scope": "user",
                "owner_user_id": "user-1",
                "updated_by": "user-1",
            },
            {"cnt": 1},
        ]

        warnings = publish_version(MagicMock(), "skill-1", "version-1", "release note", user_id="author-1")

        self.assertEqual(warnings, [])
        update_calls = [call for call in mock_execute.call_args_list if "launch_contract_json" in call.args[1]]
        self.assertEqual(len(update_calls), 1)
        self.assertEqual(update_calls[0].args[2][1], dumps_json(refreshed))
        mock_infer_launch_contract.assert_called_once()


if __name__ == "__main__":
    unittest.main()
