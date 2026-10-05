from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


class TestSkillPackageReadPath(unittest.TestCase):
    @patch("app.services.skill_service._apply_skill_canonical_fields", side_effect=lambda item, version=None: dict(item))
    @patch("app.services.visibility_policy.visibility_where", return_value=("1=1", []))
    @patch("app.services.launch_contract_service.infer_launch_contract", return_value=None)
    @patch("app.services.skill_service.fetch_all")
    def test_list_skills_includes_package_summary_from_best_version(
        self,
        mock_fetch_all,
        _mock_launch_contract,
        _mock_visibility_where,
        _mock_canonical,
    ) -> None:
        from app.services.skill_service import list_skills

        mock_fetch_all.side_effect = [
            [
                {
                    "skill_id": "skill-1",
                    "skill_name": "Stroke Review",
                    "skill_code": "stroke_review",
                    "skill_category": "drug",
                    "status": "published",
                    "execution_profile": "medical_strict",
                    "updated_at": "2026-04-12T10:00:00+00:00",
                    "created_at": "2026-04-11T10:00:00+00:00",
                }
            ],
            [
                {
                    "skill_id": "skill-1",
                    "version_label": "v1",
                    "is_published": 1,
                    "clinical_intent": "intent",
                    "runtime_mode": "default",
                    "runtime_adapter": "clinical_case",
                    "output_object_types_json": '["finding"]',
                    "launch_contract_json": None,
                    "reasoning_schema_json": None,
                    "package_id": "pkg-1",
                    "package_source_type": "github_repo",
                    "package_source_ref": "https://github.com/acme/repo",
                    "package_source_repo": "acme/repo",
                    "package_source_path": "skills/stroke",
                    "package_source_branch": "main",
                    "package_import_status": "materialized",
                    "package_pack_format": "clinical_method_bundle",
                    "rn_latest": 1,
                    "rn_pub": 1,
                }
            ],
            [],  # skill_market_listings tags
        ]

        items = list_skills(MagicMock(), user_id="user-1", role="admin")

        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["package_id"], "pkg-1")
        self.assertEqual(item["package_source_type"], "github_repo")
        self.assertEqual(item["package_source_repo"], "acme/repo")
        self.assertEqual(item["package_source_path"], "skills/stroke")
        self.assertEqual(item["package_import_status"], "materialized")
        self.assertEqual(item["package_pack_format"], "clinical_method_bundle")
        self.assertEqual(item["preferred_entry_shell"], "case_workspace")

    @patch("app.services.skill_service._apply_skill_canonical_fields", side_effect=lambda item, version=None: dict(item))
    @patch("app.services.launch_contract_service.infer_launch_contract", return_value=None)
    @patch("app.services.skill_service.fetch_one")
    def test_get_skill_detail_includes_package_summary_from_best_version(
        self,
        mock_fetch_one,
        _mock_launch_contract,
        _mock_canonical,
    ) -> None:
        from app.services.skill_service import get_skill_detail

        mock_fetch_one.side_effect = [
            {
                "skill_id": "skill-1",
                "skill_name": "Stroke Review",
                "skill_code": "stroke_review",
                "skill_category": "drug",
                "status": "published",
                "execution_profile": "medical_strict",
                "updated_at": "2026-04-12T10:00:00+00:00",
                "created_at": "2026-04-11T10:00:00+00:00",
            },
            {
                "skill_id": "skill-1",
                "version_label": "v1",
                "is_published": 1,
                "clinical_intent": "intent",
                "runtime_mode": "default",
                "runtime_adapter": "clinical_case",
                "output_object_types_json": '["finding"]',
                "launch_contract_json": None,
                "reasoning_schema_json": None,
                "package_id": "pkg-1",
                "package_source_type": "upload_file",
                "package_source_ref": "/tmp/skill.md",
                "package_source_repo": None,
                "package_source_path": None,
                "package_source_branch": None,
                "package_import_status": "materialized",
                "package_pack_format": "prompt_md",
            },
            {"version_label": "v1"},
            {"version_label": "v1"},
        ]

        item = get_skill_detail(MagicMock(), "skill-1")

        assert item is not None
        self.assertEqual(item["package_id"], "pkg-1")
        self.assertEqual(item["package_source_type"], "upload_file")
        self.assertEqual(item["package_source_ref"], "/tmp/skill.md")
        self.assertEqual(item["preferred_entry_shell"], "case_workspace")
        self.assertEqual(item["package_import_status"], "materialized")
        self.assertEqual(item["package_pack_format"], "prompt_md")

    @patch("app.services.launch_contract_service.infer_launch_contract", return_value=None)
    @patch("app.services.skill_service.fetch_all")
    @patch("app.services.skill_service.fetch_one")
    def test_list_skill_versions_includes_package_summary(
        self,
        mock_fetch_one,
        mock_fetch_all,
        _mock_launch_contract,
    ) -> None:
        from app.services.skill_service import list_skill_versions

        mock_fetch_one.return_value = {"skill_id": "skill-1"}
        mock_fetch_all.return_value = [
            {
                "skill_version_id": "ver-1",
                "skill_id": "skill-1",
                "package_id": "pkg-1",
                "package_source_type": "github",
                "package_source_ref": "sha-123",
                "package_source_repo": "acme/repo",
                "package_source_path": "skills/stroke",
                "package_source_branch": "main",
                "package_import_status": "materialized",
                "package_pack_format": "skill_md",
                "version_label": "v1",
                "clinical_intent": "intent",
                "logic_notes": "body",
                "contraindication_notes": None,
                "input_schema_json": "{}",
                "output_schema_json": "{}",
                "skill_config_json": "{}",
                "section_schema_json": None,
                "facts_contract_json": None,
                "report_template_json": None,
                "authoring_meta_json": None,
                "reasoning_schema_json": None,
                "rule_templates_json": "[]",
                "risk_mapping_rules_json": "[]",
                "compiled_dsl_json": "{}",
                "validation_result": "pass",
                "validation_messages_json": "[]",
                "runtime_bundle_json": None,
                "authoring_bundle_json": None,
                "output_object_types_json": '["consult_answer"]',
                "runtime_mode": "default",
                "runtime_adapter": "prompt",
                "bundle_root_path": None,
                "is_published": 1,
                "launch_contract_json": None,
                "created_at": "2026-04-12T10:00:00+00:00",
                "skill_scope": "general",
                "capability_type": "consult",
                "execution_profile": "general_flexible",
                "skill_kind": "prompt",
                "domain_engine": "general",
                "capability_family": "consult_answer",
                "domain_profile_json": None,
                "default_launch_contract_json": None,
            }
        ]

        versions = list_skill_versions(MagicMock(), "skill-1")

        self.assertEqual(len(versions), 1)
        version = versions[0]
        self.assertEqual(version["package_id"], "pkg-1")
        self.assertEqual(version["package_source_type"], "github")
        self.assertEqual(version["package_source_ref"], "sha-123")
        self.assertEqual(version["package_source_repo"], "acme/repo")
        self.assertEqual(version["package_source_path"], "skills/stroke")
        self.assertEqual(version["package_import_status"], "materialized")
        self.assertEqual(version["package_pack_format"], "skill_md")


if __name__ == "__main__":
    unittest.main()
