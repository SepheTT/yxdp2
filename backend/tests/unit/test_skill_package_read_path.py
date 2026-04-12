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
        self.assertEqual(item["package_import_status"], "materialized")
        self.assertEqual(item["package_pack_format"], "prompt_md")


if __name__ == "__main__":
    unittest.main()
