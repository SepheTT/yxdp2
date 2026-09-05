"""Tests for launch_contract_service — inference, validation, edge cases."""
import unittest
from unittest.mock import MagicMock

from app.services.general_task_service import _validate_launch_contract_runtime_files
from app.services.launch_input_validator import LaunchInputValidationError
from app.services.launch_contract_service import (
    infer_launch_contract,
    normalize_launch_contract_payload,
    resolve_completion_contract,
    validate_launch_contract,
)
from app.services.skill_service import resolve_preferred_entry_shell


class TestValidateLaunchContract(unittest.TestCase):
    """D0: discriminated union validation."""

    def test_valid_job_review_detail(self):
        c = validate_launch_contract({"mode": "job", "result_surface": "review_detail"})
        self.assertIsNotNone(c)
        self.assertEqual(c["mode"], "job")
        self.assertEqual(c["result_surface"], "review_detail")
        self.assertEqual(c["history_mode"], "runs")

    def test_valid_job_artifact_preview(self):
        c = validate_launch_contract({"mode": "job", "result_surface": "artifact_preview"})
        self.assertIsNotNone(c)
        self.assertEqual(c["result_surface"], "artifact_preview")

    def test_ppt_content_work_candidate_has_owned_v3_completion_contract(self):
        candidate = normalize_launch_contract_payload({
            "contract_schema_version": "v3",
            "mode": "job",
            "result_surface": "artifact_preview",
            "runner_scope": "general",
            "requires_upload": False,
            "accepts_file_types": ["pptx"],
            "max_files_per_run": 1,
            "max_file_size_mb": 50,
            "export_formats": ["pptx"],
            "completion": {
                "schema_version": "completion_v1",
                "kind": "artifact",
                "min_count": 1,
                "formats": ["pptx"],
                "validator_ids": ["artifact_file_v1"],
            },
        })
        resolved = resolve_completion_contract(
            candidate,
            version_meta={
                "runtime_mode": "deep_agent",
                "execution_protocol": "code_block_v1",
                "output_object_types_json": '["artifact"]',
            },
        )
        self.assertTrue(resolved.is_valid_v3, resolved)
        self.assertEqual(resolved.formats, ["pptx"])

    def test_host_artifact_cannot_bypass_a_missing_file_contract(self):
        with self.assertRaises(LaunchInputValidationError) as raised:
            _validate_launch_contract_runtime_files(
                MagicMock(),
                {"launch_contract_json": None},
                [],
                host_artifact_input={
                    "artifact_id": "art-1",
                    "original_name": "source-art-1.pptx",
                    "file_size_bytes": 1024,
                },
            )
        self.assertEqual(
            raised.exception.detail["error"],
            "explicit_file_contract_required",
        )

    def test_valid_job_table_batch_report(self):
        c = validate_launch_contract(
            {
                "mode": "job",
                "result_surface": "table_batch_report",
                "runner_scope": "case",
                "accepts_file_types": ["xlsx", "xls", "csv"],
            }
        )
        self.assertIsNotNone(c)
        assert c is not None
        self.assertEqual(c["contract_schema_version"], "v2")
        self.assertEqual(c["result_surface"], "table_batch_report")
        self.assertEqual(c["runner_scope"], "case")
        self.assertEqual(c["accepts_file_types"], ["xlsx", "xls", "csv"])

    def test_valid_chat(self):
        c = validate_launch_contract({"mode": "chat", "result_surface": "chat_session"})
        self.assertIsNotNone(c)
        self.assertEqual(c["mode"], "chat")
        self.assertEqual(c["history_mode"], "session")
        self.assertFalse(c["supports_inline_edit"])

    def test_valid_workspace(self):
        c = validate_launch_contract({"mode": "workspace", "result_surface": "workspace_editor"})
        self.assertIsNotNone(c)
        self.assertTrue(c["supports_inline_edit"])
        self.assertEqual(c["history_mode"], "session")

    def test_invalid_job_chat_session(self):
        """job + chat_session is not a valid combination."""
        c = validate_launch_contract({"mode": "job", "result_surface": "chat_session"})
        self.assertIsNone(c)

    def test_invalid_chat_review_detail(self):
        c = validate_launch_contract({"mode": "chat", "result_surface": "review_detail"})
        self.assertIsNone(c)

    def test_invalid_unknown_mode(self):
        c = validate_launch_contract({"mode": "unknown", "result_surface": "review_detail"})
        self.assertIsNone(c)

    def test_invalid_empty(self):
        c = validate_launch_contract({})
        self.assertIsNone(c)

    def test_preserves_entry_label(self):
        c = validate_launch_contract({
            "mode": "job",
            "result_surface": "review_detail",
            "entry_label": "自定义标签",
        })
        self.assertEqual(c["entry_label"], "自定义标签")

    def test_preserves_export_formats(self):
        c = validate_launch_contract({
            "mode": "workspace",
            "result_surface": "workspace_editor",
            "export_formats": ["pdf", "docx"],
        })
        self.assertEqual(c["export_formats"], ["pdf", "docx"])

    def test_invalid_v2_file_fields(self):
        c = validate_launch_contract({
            "mode": "job",
            "result_surface": "review_detail",
            "accepts_file_types": "pdf",
        })
        self.assertIsNone(c)


class TestInferLaunchContract(unittest.TestCase):
    """D0/D9: inference from skill/version fields."""

    def _skill(self, **kw):
        base = {"skill_id": "s1", "skill_name": "test"}
        base.update(kw)
        return base

    def _version(self, **kw):
        base = {"skill_version_id": "v1", "runtime_mode": "default"}
        base.update(kw)
        return base

    def test_default_is_job_review_detail(self):
        c = infer_launch_contract(skill=self._skill(), version=self._version())
        self.assertEqual(c["mode"], "job")
        self.assertEqual(c["result_surface"], "review_detail")

    def test_chat_runtime_mode(self):
        c = infer_launch_contract(
            skill=self._skill(),
            version=self._version(runtime_mode="chat"),
        )
        self.assertEqual(c["mode"], "chat")
        self.assertEqual(c["result_surface"], "chat_session")

    def test_deep_agent_workspace_runtime_mode(self):
        c = infer_launch_contract(
            skill=self._skill(),
            version=self._version(runtime_mode="deep_agent_workspace"),
        )
        self.assertEqual(c["mode"], "workspace")

    def test_reasoning_schema_with_summary_unit(self):
        schema = {
            "reasoning_units": [
                {"unit_type": "summary", "unit_name": "用药概况"},
                {"unit_type": "review", "unit_name": "检查"},
            ]
        }
        c = infer_launch_contract(
            skill=self._skill(),
            version=self._version(),
            reasoning_schema=schema,
        )
        self.assertEqual(c["mode"], "job")
        self.assertEqual(c["result_surface"], "artifact_preview")

    def test_reasoning_schema_review_only(self):
        schema = {
            "reasoning_units": [
                {"unit_type": "review", "unit_name": "检查"},
            ]
        }
        c = infer_launch_contract(
            skill=self._skill(),
            version=self._version(),
            reasoning_schema=schema,
        )
        self.assertEqual(c["result_surface"], "review_detail")

    def test_explicit_contract_on_version(self):
        """Explicit contract stored as JSON on version takes priority."""
        import json
        explicit = json.dumps({
            "mode": "workspace",
            "result_surface": "workspace_editor",
            "entry_label": "工作台",
        })
        c = infer_launch_contract(
            skill=self._skill(),
            version=self._version(launch_contract_json=explicit),
        )
        self.assertEqual(c["mode"], "workspace")
        self.assertEqual(c["entry_label"], "工作台")

    def test_invalid_explicit_contract_falls_back(self):
        """Invalid explicit contract falls back to inference."""
        import json
        bad = json.dumps({"mode": "job", "result_surface": "chat_session"})
        c = infer_launch_contract(
            skill=self._skill(),
            version=self._version(launch_contract_json=bad, runtime_mode="chat"),
        )
        # Should fall back to chat inference
        self.assertEqual(c["mode"], "chat")

    def test_explicit_table_batch_report_on_non_table_batch_runtime_is_downgraded(self):
        import json
        explicit = json.dumps(
            {
                "mode": "job",
                "result_surface": "table_batch_report",
                "runner_scope": "case",
                "accepts_file_types": ["xlsx", "xls", "csv"],
            }
        )
        c = infer_launch_contract(
            skill=self._skill(execution_profile="medical_strict"),
            version=self._version(runtime_adapter="clinical_case", launch_contract_json=explicit),
        )

        self.assertEqual(c["mode"], "job")
        self.assertEqual(c["result_surface"], "review_detail")

    def test_no_version(self):
        c = infer_launch_contract(skill=self._skill(), version=None)
        self.assertEqual(c["mode"], "job")
        self.assertEqual(c["result_surface"], "review_detail")

    def test_general_flexible_without_reasoning_schema_is_chat(self):
        """general_flexible skill without reasoning_schema → chat mode."""
        c = infer_launch_contract(
            skill=self._skill(execution_profile="general_flexible"),
            version=self._version(),
        )
        self.assertEqual(c["mode"], "chat")
        self.assertEqual(c["result_surface"], "chat_session")

    def test_general_flexible_ignores_generic_legacy_job_launch_contract(self):
        """General skills stay chat-first when only a generic legacy job contract is stored."""
        c = infer_launch_contract(
            skill=self._skill(execution_profile="general_flexible"),
            version=self._version(
                launch_contract_json='{"mode":"job","result_surface":"review_detail"}',
            ),
        )
        self.assertEqual(c["mode"], "chat")
        self.assertEqual(c["result_surface"], "chat_session")

    def test_general_flexible_honors_explicit_general_file_job_contract(self):
        """General file skills can opt into the run form with an explicit contract."""
        c = infer_launch_contract(
            skill=self._skill(execution_profile="general_flexible"),
            version=self._version(
                launch_contract_json=(
                    '{"mode":"job","result_surface":"artifact_preview",'
                    '"runner_scope":"general","accepts_file_types":["sqlite","txt"],'
                    '"requires_upload":true,"max_files_per_run":2}'
                ),
            ),
        )
        self.assertEqual(c["mode"], "job")
        self.assertEqual(c["result_surface"], "artifact_preview")
        self.assertEqual(c["runner_scope"], "general")
        self.assertEqual(c["accepts_file_types"], ["sqlite", "txt"])
        self.assertTrue(c["requires_upload"])
        self.assertEqual(c["max_files_per_run"], 2)

    def test_general_flexible_with_reasoning_schema_is_chat(self):
        """Non-case skills stay chat-first even when reasoning_schema is present."""
        schema = {"reasoning_units": [{"unit_type": "review", "unit_name": "检查"}]}
        c = infer_launch_contract(
            skill=self._skill(execution_profile="general_flexible"),
            version=self._version(),
            reasoning_schema=schema,
        )
        self.assertEqual(c["mode"], "chat")
        self.assertEqual(c["result_surface"], "chat_session")

    def test_medical_strict_without_reasoning_schema_is_job(self):
        """medical_strict skill without reasoning_schema → still job."""
        c = infer_launch_contract(
            skill=self._skill(execution_profile="medical_strict"),
            version=self._version(),
        )
        self.assertEqual(c["mode"], "job")
        self.assertEqual(c["result_surface"], "review_detail")

    def test_clinical_event_runtime_adapter_is_chat(self):
        c = infer_launch_contract(
            skill=self._skill(execution_profile="medical_strict"),
            version=self._version(runtime_adapter="clinical_event"),
        )
        self.assertEqual(c["mode"], "chat")
        self.assertEqual(c["result_surface"], "chat_session")

    def test_prescription_json_runtime_adapter_is_case_json_job(self):
        c = infer_launch_contract(
            skill=self._skill(execution_profile="medical_strict"),
            version=self._version(runtime_adapter="clinical_prescription_json"),
        )

        self.assertEqual(c["mode"], "job")
        self.assertEqual(c["runner_scope"], "case")
        self.assertEqual(c["result_surface"], "table_batch_report")
        self.assertEqual(c["accepts_file_types"], [])
        self.assertFalse(c["requires_upload"])
        self.assertFalse(c["needs_case_pdf"])
        self.assertEqual(c["input_mode"], "json_text")
        self.assertEqual(c["inline_input_key"], "prescription_json")

    def test_education_unit_triggers_artifact_preview(self):
        schema = {
            "reasoning_units": [
                {"unit_type": "education", "unit_name": "患教"},
            ]
        }
        c = infer_launch_contract(
            skill=self._skill(),
            version=self._version(),
            reasoning_schema=schema,
        )
        self.assertEqual(c["result_surface"], "artifact_preview")

    def test_clinical_table_batch_derives_v2_contract(self):
        c = infer_launch_contract(
            skill=self._skill(execution_profile="medical_strict"),
            version=self._version(runtime_adapter="clinical_table_batch"),
        )

        self.assertEqual(c["mode"], "job")
        self.assertEqual(c["contract_schema_version"], "v2")
        self.assertEqual(c["runner_scope"], "case")
        self.assertEqual(c["result_surface"], "table_batch_report")
        self.assertEqual(c["accepts_file_types"], ["xlsx", "xls", "csv"])
        self.assertTrue(c["requires_upload"])
        self.assertEqual(c["max_files_per_run"], 1)
        self.assertEqual(c["max_file_size_mb"], 50)
        self.assertTrue(c["needs_kb_docs"])
        self.assertTrue(c["needs_rule_assets"])
        self.assertFalse(c["generates_rule_assets"])
        self.assertFalse(c["uses_legacy_rule_reasoner"])
        self.assertFalse(c["needs_case_pdf"])


class TestLaunchContractInListContext(unittest.TestCase):
    """Verifies contract inference works with version row dicts from batch queries."""

    def test_version_row_with_reasoning_schema_json(self):
        """Simulates the dict shape from list_skills batch query."""
        import json
        skill = {"skill_id": "s1", "skill_name": "test"}
        version_row = {
            "skill_version_id": "v1",
            "runtime_mode": "default",
            "reasoning_schema_json": json.dumps({
                "reasoning_units": [
                    {"unit_type": "summary", "unit_name": "overview"},
                ]
            }),
        }
        c = infer_launch_contract(skill=skill, version=version_row)
        self.assertEqual(c["mode"], "job")
        self.assertEqual(c["result_surface"], "artifact_preview")

    def test_chat_runtime_mode_from_row(self):
        skill = {"skill_id": "s2"}
        version_row = {
            "skill_version_id": "v2",
            "runtime_mode": "chat",
            "reasoning_schema_json": None,
        }
        c = infer_launch_contract(skill=skill, version=version_row)
        self.assertEqual(c["mode"], "chat")

    def test_no_version_row(self):
        skill = {"skill_id": "s3"}
        c = infer_launch_contract(skill=skill, version=None)
        self.assertEqual(c["mode"], "job")
        self.assertEqual(c["result_surface"], "review_detail")


class TestPreferredEntryShell(unittest.TestCase):
    def test_general_job_contract_uses_run_page_fallback(self):
        shell = resolve_preferred_entry_shell(
            {"skill_id": "s1", "execution_profile": "general_flexible", "skill_scope": "general"},
            {"skill_version_id": "v1", "runtime_adapter": "deep_agent"},
            launch_contract={
                "mode": "job",
                "runner_scope": "general",
                "result_surface": "artifact_preview",
            },
        )
        self.assertIsNone(shell)

    def test_general_chat_contract_prefers_chat(self):
        shell = resolve_preferred_entry_shell(
            {"skill_id": "s1", "execution_profile": "general_flexible", "skill_scope": "general"},
            {"skill_version_id": "v1", "runtime_adapter": "deep_agent"},
            launch_contract={"mode": "chat", "runner_scope": "general", "result_surface": "chat_session"},
        )
        self.assertEqual(shell, "chat")


if __name__ == "__main__":
    unittest.main()
