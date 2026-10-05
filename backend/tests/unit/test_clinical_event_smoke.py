from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _admin_user() -> SimpleNamespace:
    return SimpleNamespace(role="admin", user_id="u-1", is_department_head=False, department=None)


def _event_skill_row() -> dict[str, str]:
    return {
        "skill_id": "skill-event",
        "skill_name": "Clinical Event Skill",
        "skill_code": "clinical_event_skill",
        "applicable_review_type": "clinical_event_review",
        "capability_type": "clinical_event",
        "updated_by": "u-1",
        "owner_user_id": "u-1",
        "visibility_scope": "user",
    }


def _json_or_none(value):
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False)


def _version_row_from_payload(version_id: str, payload: dict[str, object]) -> dict[str, object]:
    return {
        "skill_version_id": version_id,
        "version_label": payload.get("version_label", "v0.1"),
        "is_published": 0,
        "clinical_intent": payload.get("clinical_intent", ""),
        "logic_notes": payload.get("logic_notes", ""),
        "validation_result": "pass",
        "validation_messages_json": json.dumps([], ensure_ascii=False),
        "compiled_dsl_json": json.dumps({"rules": []}, ensure_ascii=False),
        "runtime_bundle_json": _json_or_none(payload.get("runtime_bundle")),
        "authoring_bundle_json": _json_or_none(payload.get("authoring_bundle")),
        "section_schema_json": _json_or_none(payload.get("section_schema")),
        "facts_contract_json": _json_or_none(payload.get("facts_contract")),
        "report_template_json": _json_or_none(payload.get("report_template")),
        "authoring_meta_json": _json_or_none(payload.get("authoring_meta")),
        "reasoning_schema_json": _json_or_none(payload.get("reasoning_schema")),
        "input_schema_json": _json_or_none(payload.get("input_schema")),
        "skill_config_json": _json_or_none(payload.get("skill_config")),
        "runtime_adapter": payload.get("runtime_adapter"),
    }


class ClinicalEventSmokeTests(unittest.TestCase):
    @patch("app.api.v1.chart_studio.publish_version", return_value=[])
    @patch("app.api.v1.chart_studio.create_skill_version", side_effect=["ver-1", "ver-2"])
    @patch("app.api.v1.chart_studio.create_skill", return_value="skill-event")
    def test_clinical_event_round_trip_create_publish_and_run(
        self,
        mock_create_skill,
        mock_create_skill_version,
        mock_publish_version,
    ) -> None:
        from app.api.v1.chart_studio import (
            create_chart_skill,
            publish_chart_skill,
            update_authoring,
            validate_authoring,
        )
        from app.schemas.chart_studio import (
            CreateChartSkillRequest,
            UpdateAuthoringRequest,
            ValidateAuthoringRequest,
        )
        from app.services.general_task_service import create_general_task
        from app.services.skill_run_service import resolve_public_run_target

        create_response = create_chart_skill(
            CreateChartSkillRequest(
                skill_name="Clinical Event Skill",
                skill_code="clinical_event_skill",
                clinical_mode="clinical_event",
            ),
            conn=MagicMock(),
            current_user=_admin_user(),
        )
        self.assertEqual(create_response["data"]["skill_id"], "skill-event")

        initial_payload = mock_create_skill_version.call_args_list[0].args[2]
        initial_version = _version_row_from_payload("ver-1", initial_payload)

        with patch("app.api.v1.chart_studio._check_skill_write_access", return_value=None), patch(
            "app.api.v1.chart_studio.fetch_one",
            side_effect=[_event_skill_row(), initial_version],
        ):
            update_response = update_authoring(
                "skill-event",
                UpdateAuthoringRequest(
                    clinical_intent="事件触发型用药点评",
                    logic_notes="重点关注检验异常后的用药处置",
                    input_schema={
                        "schema_id": "clinical_event_input_v2",
                        "source": "general",
                        "fields": [
                            {
                                "key": "event_type",
                                "label": "事件类型",
                                "type": "select",
                                "required": True,
                                "options": [{"label": "检验结果", "value": "lab_result"}],
                            },
                            {
                                "key": "event_summary",
                                "label": "事件摘要",
                                "type": "textarea",
                                "required": True,
                            },
                        ],
                    },
                    event_trigger={
                        "trigger_type": "lab_result",
                        "dispatch_mode": "manual",
                        "summary_field": "event_summary",
                        "supported_event_types": ["lab_result"],
                    },
                    reasoning_schema={
                        "reasoning_units": [
                            {
                                "unit_id": "event-unit-1",
                                "unit_name": "检验异常审查",
                                "unit_type": "review",
                                "task_template": "检查是否需要触发用药点评",
                                "checkpoints": [{"id": "EVT-001", "check": "识别高风险检验异常"}],
                            }
                        ]
                    },
                ),
                conn=MagicMock(),
                current_user=_admin_user(),
            )
        self.assertEqual(update_response["data"]["version_id"], "ver-2")

        updated_payload = mock_create_skill_version.call_args_list[1].args[2]
        updated_version = _version_row_from_payload("ver-2", updated_payload)

        with patch("app.api.v1.chart_studio._check_skill_write_access", return_value=None), patch(
            "app.api.v1.chart_studio.fetch_one",
            side_effect=[_event_skill_row(), updated_version, {"cnt": 0}],
        ):
            validation_response = validate_authoring(
                "skill-event",
                ValidateAuthoringRequest(),
                conn=MagicMock(),
                current_user=_admin_user(),
            )
        self.assertTrue(validation_response["data"]["ready"])

        with patch("app.api.v1.chart_studio._check_skill_write_access", return_value=None), patch(
            "app.api.v1.chart_studio.fetch_one",
            side_effect=[_event_skill_row(), updated_version, {"sandbox_run_id": "sb-1", "passed": 1}],
        ):
            publish_response = publish_chart_skill(
                "skill-event",
                conn=MagicMock(),
                current_user=_admin_user(),
            )
        self.assertEqual(publish_response["data"]["version_id"], "ver-2")
        mock_publish_version.assert_called_once()

        public_skill = {
            "skill_id": "skill-event",
            "skill_name": "Clinical Event Skill",
            "skill_code": "clinical_event_skill",
            "execution_profile": "medical_strict",
            "status": "published",
            "visibility_scope": "system",
            "owner_user_id": "system",
            "updated_by": "system",
        }
        public_version = {
            "skill_version_id": "ver-2",
            "runtime_mode": "default",
            "runtime_status": "ready",
            "runtime_adapter": "clinical_event",
            "clinical_intent": "事件触发型用药点评",
            "skill_md_path": None,
            "created_at": "2026-04-13T00:00:00Z",
        }

        with patch(
            "app.services.skill_run_service.fetch_one",
            side_effect=lambda conn, sql, *args: public_skill if "FROM skills" in sql else public_version if "FROM skill_versions" in sql else None,
        ):
            target = resolve_public_run_target(MagicMock(), "skill-event", user_id="system", is_admin=False)
        self.assertTrue(target["can_run"])
        self.assertEqual(target["version"]["skill_version_id"], "ver-2")

        with patch(
            "app.services.general_task_service._build_file_role_context",
            return_value={"system": [], "data": [], "has_visible_samples": False},
        ), patch("app.services.general_task_service._EXECUTOR") as mock_executor, patch(
            "app.services.general_task_service.uuid.uuid4",
            return_value="run-event-smoke",
        ), patch(
            "app.services.general_task_service.utc_now_iso",
            return_value="2026-04-13T00:00:00Z",
        ), patch(
            "app.services.general_task_service.fetch_one",
            side_effect=lambda conn, sql, *args: public_skill if "FROM skills" in sql else public_version if "FROM skill_versions" in sql else None,
        ), patch("app.services.general_task_service.execute"):
            general_run = create_general_task(
                MagicMock(),
                {"skill_id": "skill-event", "input_text": "INR 升高，触发点评"},
                user_id="system",
            )

        self.assertEqual(general_run["run_id"], "run-event-smoke")
        self.assertEqual(general_run["status"], "queued")
        mock_create_skill.assert_called_once()
        mock_executor.submit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
