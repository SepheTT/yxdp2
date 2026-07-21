from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _admin_user():
    class _User:
        user_id = "admin-1"
        role = "admin"
        is_department_head = False
        department = None

    return _User()


class TestResolverConsumersRegression(unittest.TestCase):
    @patch("app.services.market_service.resolve_latest_published")
    @patch("app.services.market_service.fetch_all")
    def test_market_listing_uses_published_resolver(self, mock_fetch_all, mock_resolve_latest) -> None:
        from app.services.market_service import list_listings

        mock_fetch_all.side_effect = [
            [
                {
                    "listing_id": "lst-1",
                    "skill_id": "skill-1",
                    "status": "published",
                    "source_type": "local",
                    "source_repo": None,
                    "source_path": None,
                    "display_name": "Demo Listing",
                    "display_description": None,
                    "tags": "[]",
                    "extra_meta_json": "{}",
                    "install_count": 0,
                    "created_at": "2026-04-19T00:00:00Z",
                    "updated_at": "2026-04-19T00:00:00Z",
                    "skill_name": "Demo Skill",
                    "skill_code": "demo_skill",
                    "skill_category": "general",
                    "execution_profile": "general_flexible",
                    "skill_scope": "general",
                    "capability_type": "directory_query",
                    "skill_kind": "package",
                    "domain_engine": "general",
                    "capability_family": "utility",
                    "domain_profile_json": None,
                    "default_launch_contract_json": None,
                }
            ],
            [],
        ]
        mock_resolve_latest.return_value = {
            "skill_version_id": "ver-published",
            "skill_id": "skill-1",
            "runtime_mode": "default",
            "runtime_adapter": "prompt",
            "output_object_types_json": '["consult_answer"]',
            "launch_contract_json": '{"mode":"chat","entry_label":"开始","result_surface":"chat_session","supports_inline_edit":false,"export_formats":[],"history_mode":"session"}',
            "reasoning_schema_json": None,
            "is_published": 1,
            "package_id": None,
            "entry_shell_policy": "auto",
        }

        result = list_listings(MagicMock(), include_all=True)

        self.assertEqual(result[0]["runtime_adapter"], "prompt")
        mock_resolve_latest.assert_called_once_with(unittest.mock.ANY, "skill-1")

    @patch("app.api.v1.chart_studio.fetch_all", return_value=[])
    @patch("app.api.v1.chart_studio.resolve_latest_for_authoring")
    @patch("app.api.v1.chart_studio._check_skill_visibility")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_chart_studio_get_authoring_uses_viewer_scoped_resolver(
        self,
        mock_fetch_one,
        mock_check_visibility,
        mock_resolve_latest,
        mock_fetch_all,
    ) -> None:
        from app.api.v1.chart_studio import get_authoring

        runtime_bundle = {
            "bundle_type": "clinical_method_bundle",
            "clinical_intent": "bundle intent",
            "logic_notes": "bundle notes",
            "authoring_bundle": {
                "section_schema": {"schema_id": "bundle-schema", "sections": []},
                "facts_contract": {"contract_id": "bundle-contract"},
                "report_template": {"template_id": "bundle-template"},
                "required_case_views": ["timeline"],
            },
            "reasoning_schema": {"reasoning_units": [{"unit_id": "bundle-unit"}]},
            "runtime_adapter": "clinical_case",
        }
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "skill_name": "Skill",
            "skill_code": "skill_code",
            "applicable_review_type": "chart_qc_case_review",
            "capability_type": "chart_qc",
            "updated_by": "owner-1",
            "owner_user_id": "owner-1",
            "visibility_scope": "shared",
        }
        mock_check_visibility.return_value = None
        mock_resolve_latest.return_value = {
            "skill_version_id": "ver-published",
            "version_label": "v1",
            "is_published": 1,
            "clinical_intent": "legacy intent",
            "logic_notes": "legacy notes",
            "validation_result": "pass",
            "validation_messages_json": json.dumps([], ensure_ascii=False),
            "compiled_dsl_json": json.dumps({"rules": []}, ensure_ascii=False),
            "runtime_bundle_json": json.dumps(runtime_bundle, ensure_ascii=False),
            "authoring_bundle_json": json.dumps(runtime_bundle["authoring_bundle"], ensure_ascii=False),
            "section_schema_json": json.dumps({"schema_id": "legacy-schema", "sections": []}, ensure_ascii=False),
            "facts_contract_json": json.dumps({"contract_id": "legacy-contract"}, ensure_ascii=False),
            "report_template_json": json.dumps({"template_id": "legacy-template"}, ensure_ascii=False),
            "authoring_meta_json": json.dumps({"compat_mode": "legacy"}, ensure_ascii=False),
            "reasoning_schema_json": json.dumps({"reasoning_units": [{"unit_id": "legacy-unit"}]}, ensure_ascii=False),
            "skill_config_json": json.dumps({"required_case_views": ["timeline"]}, ensure_ascii=False),
        }

        response = get_authoring("skill-1", conn=object(), current_user=_admin_user())

        self.assertEqual(response["data"]["version"]["version_id"], "ver-published")
        mock_resolve_latest.assert_called_once_with(
            unittest.mock.ANY,
            "skill-1",
            viewer_user_id="admin-1",
            is_admin=True,
        )


class TestSkillServiceReadPathRegression(unittest.TestCase):
    @patch("app.services.skill_run_service.batch_run_summary", return_value={
        "skill-bad-adapter": {
            "can_run": True,
            "run_block_reason": None,
            "effective_install_source": "owner",
        }
    })
    @patch("app.services.launch_contract_service.infer_launch_contract", return_value={
        "mode": "chat",
        "entry_label": "开始",
        "result_surface": "chat_session",
        "supports_inline_edit": False,
        "export_formats": [],
        "history_mode": "session",
    })
    @patch("app.services.skill_service.fetch_all")
    def test_list_skills_coerces_unknown_canonical_fields_in_read_path(
        self,
        mock_fetch_all,
        mock_infer_launch_contract,
        mock_batch_run_summary,
    ) -> None:
        from app.services.skill_service import list_skills

        skill_row = {
            "skill_id": "skill-bad-adapter",
            "skill_name": "Bad Adapter Skill",
            "skill_code": "bad_adapter_skill",
            "skill_category": "general",
            "applicable_review_type": "general_task",
            "status": "published",
            "execution_profile": "general_flexible",
            "skill_scope": "general",
            "capability_type": "directory_query",
            "skill_kind": "assistant",
            "domain_engine": "mystery",
            "capability_family": "utility",
            "domain_profile_json": None,
            "default_launch_contract_json": None,
            "visibility_scope": "shared",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
            "created_at": "2026-06-27T00:00:00Z",
            "updated_at": "2026-06-27T00:00:00Z",
            "replaced_by_skill_id": None,
            "archived_at": None,
        }
        polluted_version_row = {
            "skill_id": "skill-bad-adapter",
            "version_label": "v1",
            "is_published": 1,
            "clinical_intent": "demo",
            "runtime_mode": "deep_agent",
            "runtime_adapter": "general_deep_agent",
            "output_object_types_json": '["artifact"]',
            "launch_contract_json": None,
            "reasoning_schema_json": None,
            "entry_shell_policy": "auto",
            "package_id": None,
            "package_source_type": None,
            "package_source_ref": None,
            "package_source_repo": None,
            "package_source_path": None,
            "package_source_branch": None,
            "package_import_status": None,
            "package_pack_format": None,
            "rn_latest": 1,
            "rn_pub": 1,
        }
        mock_fetch_all.side_effect = [[skill_row], [polluted_version_row], []]

        result = list_skills(
            MagicMock(),
            user_id="admin-1",
            role="admin",
            include_run_summary=True,
            active_published=True,
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["skill_id"], "skill-bad-adapter")
        self.assertEqual(result[0]["skill_kind"], "package")
        self.assertEqual(result[0]["domain_engine"], "general")
        self.assertEqual(result[0]["runtime_adapter"], "deep_agent")
        self.assertTrue(result[0]["can_run"])
        mock_infer_launch_contract.assert_called_once()
        mock_batch_run_summary.assert_called_once_with(
            unittest.mock.ANY,
            ["skill-bad-adapter"],
            user_id="admin-1",
            is_admin=True,
        )


if __name__ == "__main__":
    unittest.main()
