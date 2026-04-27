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


if __name__ == "__main__":
    unittest.main()
