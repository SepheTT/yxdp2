from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


class TestPhase3LaunchContract(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
