from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, patch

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
    @patch("app.api.v1.chart_studio.resolve_latest_for_authoring")
    @patch("app.api.v1.chart_studio._check_skill_visibility")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_get_authoring_prefers_runtime_bundle_over_legacy_fields(
        self,
        mock_fetch_one,
        mock_check_visibility,
        mock_resolve_latest,
        mock_fetch_all,
    ) -> None:
        from app.api.v1.chart_studio import get_authoring

        runtime_bundle = self._runtime_bundle()
        mock_check_visibility.return_value = None
        mock_fetch_one.return_value = self._skill_row()
        mock_resolve_latest.return_value = {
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
        }

        response = get_authoring("skill-1", conn=object(), current_user=_admin_user())
        data = response["data"]
        self.assertEqual(data["version"]["clinical_intent"], "bundle intent")
        self.assertEqual(data["version"]["logic_notes"], "bundle notes")
        self.assertEqual(data["authoring"]["section_schema"]["schema_id"], "bundle-schema")
        self.assertEqual(data["reasoning_schema"]["reasoning_units"][0]["unit_id"], "bundle-unit")
        self.assertEqual(data["required_case_views"], ["timeline"])

    @patch("app.services.skill_normalizer.chart_qc_catalog_library.load_catalog_detail")
    @patch("app.api.v1.chart_studio.fetch_all", return_value=[])
    @patch("app.api.v1.chart_studio.resolve_latest_for_authoring")
    @patch("app.api.v1.chart_studio._check_skill_visibility")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_get_authoring_exposes_chart_qc_catalog_binding(
        self,
        mock_fetch_one,
        mock_check_visibility,
        mock_resolve_latest,
        mock_fetch_all,
        mock_load_catalog_detail,
    ) -> None:
        from app.api.v1.chart_studio import get_authoring

        runtime_bundle = self._runtime_bundle()
        mock_check_visibility.return_value = None
        mock_fetch_one.return_value = self._skill_row()
        mock_load_catalog_detail.return_value = {
            "catalog_id": "chart_qc_generic_inpatient_v1",
            "catalog_version": "1.0.0-dev",
            "catalog_hash": "hash-48",
            "production_status": "published",
            "clinical_signoff": "signed",
            "rule_count": 48,
            "rules": [{"rule_id": "GEN-001"}, {"rule_id": "GEN-048"}],
        }
        mock_resolve_latest.return_value = {
            "skill_version_id": "ver-1",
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
            "facts_contract_json": json.dumps({"contract_id": "chart_qc_inpatient_v2"}, ensure_ascii=False),
            "report_template_json": json.dumps({"template_id": "chart_qc_inpatient_v1"}, ensure_ascii=False),
            "authoring_meta_json": json.dumps({}, ensure_ascii=False),
            "reasoning_schema_json": json.dumps({"reasoning_units": [{"unit_id": "legacy-unit"}]}, ensure_ascii=False),
            "skill_config_json": json.dumps({}, ensure_ascii=False),
            "facts_contract_id": "chart_qc_inpatient_v2",
            "catalog_id": "chart_qc_generic_inpatient_v1",
            "catalog_version": "1.0.0-dev",
            "catalog_hash": "hash-48",
            "report_template_id": "chart_qc_inpatient_v1",
            "method_compile_hash": "method-hash",
        }

        response = get_authoring("skill-1", conn=object(), current_user=_admin_user())
        data = response["data"]
        self.assertEqual(data["version"]["rule_count"], 48)
        self.assertEqual(data["version"]["catalog_id"], "chart_qc_generic_inpatient_v1")
        self.assertEqual(data["version"]["catalog_hash"], "hash-48")
        self.assertEqual(data["version"]["method_compile_hash"], "method-hash")
        self.assertEqual(data["version"]["chart_qc_catalog"]["rules"][-1]["rule_id"], "GEN-048")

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

    @patch("app.api.v1.chart_studio.create_skill_version")
    @patch("app.api.v1.chart_studio._check_skill_write_access")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_update_authoring_rejects_package_backed_table_batch_versions(
        self,
        mock_fetch_one,
        mock_check_access,
        mock_create_skill_version,
    ) -> None:
        from fastapi import HTTPException

        from app.api.v1.chart_studio import update_authoring
        from app.schemas.chart_studio import UpdateAuthoringRequest

        mock_check_access.return_value = None
        mock_fetch_one.side_effect = [
            self._skill_row(),
            {
                "skill_version_id": "ver-ppi",
                "runtime_adapter": "clinical_table_batch",
                "package_id": "canonical-ppi-table-batch-package",
            },
        ]

        with self.assertRaises(HTTPException) as ctx:
            update_authoring(
                "skill-1",
                UpdateAuthoringRequest(clinical_intent="new intent"),
                conn=object(),
                current_user=_admin_user(),
            )

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.detail, "package_backed_table_batch_authoring_read_only")
        mock_create_skill_version.assert_not_called()

    @patch("app.api.v1.chart_studio.resolve_latest_for_authoring")
    @patch("app.api.v1.chart_studio._check_skill_write_access")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_table_batch_dryrun_endpoint_rejects_non_package_backed_version(
        self,
        mock_fetch_one,
        mock_check_access,
        mock_resolve_latest,
    ) -> None:
        from fastapi import HTTPException

        from app.api.v1.chart_studio import TableBatchDryRunRequest, run_table_batch_dryrun

        mock_fetch_one.return_value = self._skill_row()
        mock_check_access.return_value = None
        mock_resolve_latest.return_value = {"runtime_adapter": "clinical_table_batch", "package_id": ""}

        with self.assertRaises(HTTPException) as ctx:
            run_table_batch_dryrun(
                "skill-1",
                TableBatchDryRunRequest(file_id="file-1"),
                conn=object(),
                current_user=_admin_user(),
            )

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.detail, "table_batch_package_version_required")

    @patch("app.api.v1.chart_studio.get_table_batch_authoring_readiness_report")
    @patch("app.api.v1.chart_studio.resolve_latest_for_authoring")
    @patch("app.api.v1.chart_studio._check_skill_write_access")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_table_batch_dryrun_report_endpoint_returns_authoring_report(
        self,
        mock_fetch_one,
        mock_check_access,
        mock_resolve_latest,
        mock_get_report,
    ) -> None:
        from app.api.v1.chart_studio import get_table_batch_dryrun_report

        mock_fetch_one.return_value = self._skill_row()
        mock_check_access.return_value = None
        mock_resolve_latest.return_value = {
            "runtime_adapter": "clinical_table_batch",
            "package_id": "canonical-ppi-table-batch-package",
        }
        mock_get_report.return_value = {
            "run_id": "run-1",
            "status": "success",
            "summary": {"total_patients": 10},
            "human_facing_views": {"business_summary": {"rule_hit_patient_count": 10}},
        }

        conn = object()
        response = get_table_batch_dryrun_report(
            "skill-1",
            "run-1",
            conn=conn,
            current_user=_admin_user(),
        )

        self.assertEqual(response["data"]["run_id"], "run-1")
        mock_get_report.assert_called_once_with(conn, skill_id="skill-1", run_id="run-1")

    @patch("app.api.v1.chart_studio.publish_version", return_value=[])
    @patch("app.api.v1.chart_studio.execute")
    @patch("app.api.v1.chart_studio._check_skill_write_access")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_publish_chart_skill_validates_runtime_bundle_when_legacy_fields_empty(
        self,
        mock_fetch_one,
        mock_check_access,
        mock_execute,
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
            None,
            None,
        ]

        response = publish_chart_skill("skill-1", conn=object(), current_user=_admin_user())
        self.assertEqual(response["data"]["version_id"], "ver-1")
        mock_publish_version.assert_called_once_with(
            ANY,
            "skill-1",
            "ver-1",
            "chart_studio_publish",
            user_id="u-1", is_admin=True,
            caller="chart_studio_publish",
        )
        self.assertFalse(mock_execute.called)

    @patch("app.api.v1.chart_studio.create_skill_version", return_value="ver-event")
    @patch("app.api.v1.chart_studio.create_skill", return_value="skill-event")
    def test_create_chart_skill_supports_clinical_event_mode(
        self,
        mock_create_skill,
        mock_create_skill_version,
    ) -> None:
        from app.api.v1.chart_studio import create_chart_skill
        from app.schemas.chart_studio import CreateChartSkillRequest

        response = create_chart_skill(
            CreateChartSkillRequest(
                skill_name="Event Skill",
                skill_code="event-skill",
                clinical_mode="clinical_event",
            ),
            conn=object(),
            current_user=_admin_user(),
        )

        self.assertEqual(response["data"]["skill_id"], "skill-event")
        create_skill_payload = mock_create_skill.call_args.args[1]
        self.assertEqual(create_skill_payload["skill_scope"], "general")
        self.assertEqual(create_skill_payload["capability_type"], "clinical_event")
        self.assertEqual(create_skill_payload["applicable_review_type"], "clinical_event_review")

        version_payload = mock_create_skill_version.call_args.args[2]
        self.assertEqual(version_payload["runtime_adapter"], "clinical_event")
        self.assertIn("input_schema", version_payload)
        self.assertEqual(version_payload["runtime_bundle"]["clinical_mode"], "clinical_event")
        self.assertEqual(version_payload["runtime_bundle"]["event_trigger"]["trigger_type"], "manual_event")

    def test_create_chart_qc_skill_is_migrated_to_nl_authoring(self) -> None:
        from fastapi import HTTPException

        from app.api.v1.chart_studio import create_chart_skill
        from app.schemas.chart_studio import CreateChartSkillRequest

        with self.assertRaises(HTTPException) as ctx:
            create_chart_skill(
                CreateChartSkillRequest(
                    skill_name="Chart QC Skill",
                    skill_code="chart-qc-skill",
                    clinical_mode="clinical_case",
                ),
                conn=object(),
                current_user=_admin_user(),
            )
        self.assertEqual(ctx.exception.status_code, 410)
        self.assertEqual(ctx.exception.detail["error"], "chart_qc_create_migrated_to_nl_authoring")

    @patch("app.api.v1.chart_studio._check_skill_write_access")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_validate_event_authoring_uses_event_requirements(
        self,
        mock_fetch_one,
        mock_check_access,
    ) -> None:
        from app.api.v1.chart_studio import validate_authoring
        from app.schemas.chart_studio import ValidateAuthoringRequest
        from app.services.clinical_method_bundle_service import build_clinical_method_bundle

        runtime_bundle = build_clinical_method_bundle(
            review_type="clinical_event_review",
            capability_type="clinical_event",
            clinical_intent="event",
            logic_notes="notes",
            authoring_meta={},
            explicit_fields={"authoring_meta"},
            source="clinical_event_studio_update",
            runtime_adapter="clinical_event",
            input_schema={"fields": [{"key": "event_type", "required": True}]},
            event_trigger={"trigger_type": "lab_result"},
        )
        mock_check_access.return_value = None
        mock_fetch_one.side_effect = [
            {
                **self._skill_row(),
                "applicable_review_type": "clinical_event_review",
                "capability_type": "clinical_event",
            },
            {
                "skill_version_id": "ver-event",
                "compiled_dsl_json": "{}",
                "validation_result": "pass",
                "section_schema_json": None,
                "facts_contract_json": None,
                "report_template_json": None,
                "reasoning_schema_json": json.dumps({"reasoning_units": []}, ensure_ascii=False),
                "input_schema_json": json.dumps(runtime_bundle["input_schema"], ensure_ascii=False),
                "runtime_bundle_json": json.dumps(runtime_bundle, ensure_ascii=False),
                "authoring_bundle_json": json.dumps(runtime_bundle["authoring_bundle"], ensure_ascii=False),
                "runtime_adapter": "clinical_event",
                "authoring_meta_json": json.dumps({"event_trigger": runtime_bundle["event_trigger"]}, ensure_ascii=False),
                "clinical_intent": "event",
                "logic_notes": "notes",
            },
            {"cnt": 0},
        ]

        response = validate_authoring(
            "skill-1",
            ValidateAuthoringRequest(),
            conn=object(),
            current_user=_admin_user(),
        )

        data = response["data"]
        self.assertTrue(data["ready"])
        self.assertEqual(data["blockers"], [])

    @patch("app.api.v1.chart_studio.publish_version", return_value=[])
    @patch("app.api.v1.chart_studio._check_skill_write_access")
    @patch("app.api.v1.chart_studio.fetch_one")
    def test_publish_event_skill_uses_event_readiness_checks(
        self,
        mock_fetch_one,
        mock_check_access,
        mock_publish_version,
    ) -> None:
        from app.api.v1.chart_studio import publish_chart_skill
        from app.services.clinical_method_bundle_service import build_clinical_method_bundle

        runtime_bundle = build_clinical_method_bundle(
            review_type="clinical_event_review",
            capability_type="clinical_event",
            clinical_intent="event",
            logic_notes="notes",
            authoring_meta={},
            explicit_fields={"authoring_meta"},
            source="clinical_event_studio_update",
            runtime_adapter="clinical_event",
            input_schema={"fields": [{"key": "event_type", "required": True}]},
            event_trigger={"trigger_type": "manual_event"},
        )
        mock_check_access.return_value = None
        mock_fetch_one.side_effect = [
            {
                **self._skill_row(),
                "applicable_review_type": "clinical_event_review",
                "capability_type": "clinical_event",
            },
            {
                "skill_version_id": "ver-event",
                "section_schema_json": None,
                "facts_contract_json": None,
                "report_template_json": None,
                "reasoning_schema_json": None,
                "input_schema_json": json.dumps(runtime_bundle["input_schema"], ensure_ascii=False),
                "runtime_bundle_json": json.dumps(runtime_bundle, ensure_ascii=False),
                "authoring_bundle_json": json.dumps(runtime_bundle["authoring_bundle"], ensure_ascii=False),
                "runtime_adapter": "clinical_event",
                "authoring_meta_json": json.dumps({"event_trigger": runtime_bundle["event_trigger"]}, ensure_ascii=False),
                "clinical_intent": "event",
                "logic_notes": "notes",
            },
            {"sandbox_run_id": "sb-event", "passed": 1},
        ]

        response = publish_chart_skill("skill-1", conn=object(), current_user=_admin_user())
        self.assertEqual(response["data"]["version_id"], "ver-event")
        mock_publish_version.assert_called_once()


if __name__ == "__main__":
    unittest.main()
