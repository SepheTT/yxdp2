from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _admin_user() -> SimpleNamespace:
    return SimpleNamespace(role="admin", user_id="u-1", is_department_head=False, department=None)


class ChartStudioPhase5Tests(unittest.TestCase):
    def _skill_row(self) -> dict[str, str]:
        return {
            "skill_id": "skill-1",
            "skill_name": "Chart Skill",
            "skill_code": "chart_qc_v1",
            "applicable_review_type": "chart_qc_case_review",
            "capability_type": "chart_qc",
            "updated_by": "u-1",
            "owner_user_id": "u-1",
            "visibility_scope": "user",
        }

    def _runtime_bundle(self) -> dict[str, object]:
        from app.services.clinical_method_bundle_service import build_clinical_method_bundle

        return build_clinical_method_bundle(
            review_type="chart_qc_case_review",
            capability_type="chart_qc",
            clinical_intent="bundle intent",
            logic_notes="bundle notes",
            section_schema={
                "schema_id": "bundle-schema",
                "schema_name": "Bundle Schema",
                "sections": [
                    {
                        "section_type": "入院记录",
                        "checklist_category": "admission",
                        "keywords": ["入院记录"],
                        "semantic_roles": ["admission_record"],
                    }
                ],
            },
            facts_contract={
                "contract_id": "bundle-contract",
                "required_facts": ["diagnoses"],
                "enabled_extensions": ["document_structure_facts_v1"],
            },
            report_template={
                "template_id": "bundle-template",
                "sections": [{"key": "summary"}],
            },
            authoring_meta={"compat_mode": "legacy_chart_qc_adapter"},
            reasoning_schema={
                "reasoning_units": [
                    {
                        "unit_id": "bundle-unit",
                        "unit_name": "入院记录审查",
                        "unit_type": "review",
                        "checkpoints": [{"id": "QC-001", "check": "主诉完整"}],
                    }
                ]
            },
            explicit_fields={"section_schema", "facts_contract", "report_template", "authoring_meta"},
            source="legacy_chart_studio_update",
        )

    @patch("app.api.v1.chart_studio.fetch_all", return_value=[])
    @patch("app.api.v1.chart_studio._check_skill_visibility")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_get_authoring_prefers_runtime_bundle_over_legacy_fields(
        self,
        mock_fetch_one,
        mock_check_visibility,
        mock_fetch_all,
    ) -> None:
        from app.api.v1.chart_studio import get_authoring

        runtime_bundle = self._runtime_bundle()
        mock_check_visibility.return_value = None
        mock_fetch_one.side_effect = [
            self._skill_row(),
            {
                "skill_version_id": "ver-1",
                "version_label": "v1",
                "is_published": 0,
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
            },
        ]

        response = get_authoring("skill-1", conn=object(), current_user=_admin_user())
        data = response["data"]
        self.assertEqual(data["version"]["clinical_intent"], "bundle intent")
        self.assertEqual(data["version"]["logic_notes"], "bundle notes")
        self.assertEqual(data["authoring"]["section_schema"]["schema_id"], "bundle-schema")
        self.assertEqual(data["reasoning_schema"]["reasoning_units"][0]["unit_id"], "bundle-unit")
        self.assertEqual(data["required_case_views"], ["timeline"])

    @patch("app.api.v1.chart_studio.create_skill_version", return_value="ver-new")
    @patch("app.api.v1.chart_studio._check_skill_write_access")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_update_authoring_persists_clinical_runtime_bundle(
        self,
        mock_fetch_one,
        mock_check_access,
        mock_create_skill_version,
    ) -> None:
        from app.api.v1.chart_studio import update_authoring
        from app.schemas.chart_studio import UpdateAuthoringRequest

        runtime_bundle = self._runtime_bundle()
        mock_check_access.return_value = None
        mock_fetch_one.side_effect = [
            self._skill_row(),
            {
                "skill_version_id": "ver-1",
                "version_label": "v1",
                "runtime_bundle_json": json.dumps(runtime_bundle, ensure_ascii=False),
                "authoring_bundle_json": json.dumps(runtime_bundle["authoring_bundle"], ensure_ascii=False),
                "section_schema_json": json.dumps({"schema_id": "legacy-schema", "sections": []}, ensure_ascii=False),
                "facts_contract_json": json.dumps({"contract_id": "legacy-contract"}, ensure_ascii=False),
                "report_template_json": json.dumps({"template_id": "legacy-template"}, ensure_ascii=False),
                "authoring_meta_json": json.dumps({"compat_mode": "legacy"}, ensure_ascii=False),
                "reasoning_schema_json": json.dumps({"reasoning_units": [{"unit_id": "legacy-unit"}]}, ensure_ascii=False),
                "clinical_intent": "legacy intent",
                "logic_notes": "legacy notes",
            },
        ]

        update_authoring(
            "skill-1",
            UpdateAuthoringRequest(
                clinical_intent="new intent",
                logic_notes="new notes",
                reasoning_schema={
                    "reasoning_units": [
                        {
                            "unit_id": "new-unit",
                            "unit_name": "新审查",
                            "unit_type": "review",
                            "checkpoints": [{"id": "QC-002", "check": "现病史完整"}],
                        }
                    ]
                },
            ),
            conn=object(),
            current_user=_admin_user(),
        )

        payload = mock_create_skill_version.call_args.args[2]
        self.assertEqual(payload["clinical_intent"], "new intent")
        self.assertEqual(payload["logic_notes"], "new notes")
        self.assertEqual(payload["runtime_bundle"]["bundle_type"], "clinical_method_bundle")
        self.assertEqual(payload["runtime_bundle"]["clinical_intent"], "new intent")
        self.assertEqual(payload["runtime_bundle"]["reasoning_schema"]["reasoning_units"][0]["unit_id"], "new-unit")
        self.assertEqual(payload["authoring_bundle"]["section_schema"]["schema_id"], "bundle-schema")

    @patch("app.api.v1.chart_studio.publish_version", return_value=[])
    @patch("app.api.v1.chart_studio._check_skill_write_access")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_publish_chart_skill_validates_runtime_bundle_when_legacy_fields_empty(
        self,
        mock_fetch_one,
        mock_check_access,
        mock_publish_version,
    ) -> None:
        from app.api.v1.chart_studio import publish_chart_skill

        runtime_bundle = self._runtime_bundle()
        mock_check_access.return_value = None
        mock_fetch_one.side_effect = [
            self._skill_row(),
            {
                "skill_version_id": "ver-1",
                "section_schema_json": None,
                "facts_contract_json": None,
                "report_template_json": None,
                "reasoning_schema_json": None,
                "runtime_bundle_json": json.dumps(runtime_bundle, ensure_ascii=False),
                "authoring_bundle_json": json.dumps(runtime_bundle["authoring_bundle"], ensure_ascii=False),
                "clinical_intent": "legacy intent",
                "logic_notes": "legacy notes",
            },
            {"sandbox_run_id": "sb-1", "passed": 1},
        ]

        response = publish_chart_skill("skill-1", conn=object(), current_user=_admin_user())
        self.assertEqual(response["data"]["version_id"], "ver-1")
        mock_publish_version.assert_called_once()


if __name__ == "__main__":
    unittest.main()
