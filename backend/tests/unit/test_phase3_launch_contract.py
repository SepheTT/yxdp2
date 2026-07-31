from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch


PUBLISH_SKILL_ROW = {
    "skill_id": "skill-1",
    "skill_code": "skill-1",
    "skill_name": "Skill One",
    "status": "published",
    "archived_at": None,
    "execution_profile": "general_flexible",
    "visibility_scope": "user",
    "owner_user_id": "user-1",
    "updated_by": "user-1",
    "publish_restricted": False,
    "applicable_review_type": "general_task",
    "capability_type": None,
}


def _publish_fetch_one(*, version_row: dict):
    """Query-dispatching ``fetch_one`` stub for ``publish_version``."""

    def fetch_one(_conn, query, _params=None):
        text = str(query)
        if "FROM skills" in text:
            return dict(PUBLISH_SKILL_ROW)
        if "FROM skill_versions" in text:
            return dict(version_row)
        if "FROM users" in text:
            return {"user_id": "author-1"}
        if "FROM skill_kb_bindings" in text:
            return {"cnt": 1}
        return None

    return fetch_one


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
        # The explicit contract is persisted in canonical form, not verbatim: the
        # write path normalises it so every reader sees one shape. What must not
        # happen is inference replacing the author's declaration.
        persisted = [
            value for value in execute_args
            if isinstance(value, str) and '"result_surface": "chat_session"' in value
        ]
        self.assertEqual(len(persisted), 1)
        stored = json.loads(persisted[0])
        self.assertEqual(stored["mode"], explicit["mode"])
        self.assertEqual(stored["entry_label"], explicit["entry_label"])
        self.assertEqual(stored["result_surface"], explicit["result_surface"])
        self.assertEqual(stored["history_mode"], explicit["history_mode"])
        self.assertEqual(stored["contract_schema_version"], "v2")
        self.assertNotIn("completion", stored)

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
    def test_create_skill_version_rejects_invalid_explicit_contract_without_inference_fallback(
        self,
        mock_fetch_one,
        mock_execute,
        mock_infer_launch_contract,
        mock_resolve_authoring_bundle,
    ) -> None:
        """An explicit contract that fails validation must not become an inferred one.

        Silently swallowing the error and inferring a contract is precisely how a
        broken declaration used to turn into a loosely-succeeding Skill: the row
        landed with launch semantics nobody declared and no completion contract.
        """
        from app.services.skill_service import create_skill_version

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

        with self.assertRaises(ValueError) as ctx:
            create_skill_version(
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

        self.assertIn("completion_contract_invalid", str(ctx.exception))
        mock_infer_launch_contract.assert_not_called()
        # No version row is written for a rejected explicit contract.
        insert_calls = [
            call for call in mock_execute.call_args_list
            if "INSERT INTO skill_versions" in str(call.args[1])
        ]
        self.assertEqual(insert_calls, [])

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
        # Dispatch on the query text: publish_version reads the Skill row first and
        # the Version row second, and the completion gate may read extra columns.
        # A positional side_effect list silently mis-assigns rows when that order
        # changes, which is what used to make this test fail for the wrong reason.
        mock_fetch_one.side_effect = _publish_fetch_one(
            version_row={
                "skill_version_id": "version-1",
                "validation_result": "pass",
                "clinical_intent": "intent",
                "rule_templates_json": "[]",
                "input_schema_json": "{}",
                "runtime_mode": "default",
                "agent_policy_json": None,
                "origin_listing_id": None,
                "compiled_dsl_json": "{}",
                "launch_contract_json": None,
                "authoring_source": "manual",
            },
        )

        warnings = publish_version(MagicMock(), "skill-1", "version-1", "release note", user_id="author-1")

        self.assertEqual(warnings, [])
        update_calls = [call for call in mock_execute.call_args_list if "launch_contract_json" in call.args[1]]
        self.assertEqual(len(update_calls), 1)
        self.assertEqual(update_calls[0].args[2][1], dumps_json(refreshed))
        mock_infer_launch_contract.assert_called_once()


if __name__ == "__main__":
    unittest.main()
