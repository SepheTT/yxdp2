from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "docs" / "skill-authoring" / "validator"))

from evaluate_weak_llm_readiness import evaluate_weak_llm_readiness

from app.services.launch_contract_service import infer_launch_contract, validate_launch_contract
from app.services.skill_service import resolve_preferred_entry_shell


ROOT = Path(__file__).resolve().parents[3]
PPI_DIR = ROOT / "storage" / "skill-templates" / "ppi-prescription-table-review-v1"


def _manifest() -> dict:
    return json.loads((PPI_DIR / "skill.pkg.json").read_text(encoding="utf-8"))


class TestPpiPrescriptionTableReviewBundle(unittest.TestCase):
    def test_manifest_declares_executable_runtime_file_launch_contract(self):
        manifest = _manifest()
        contract = manifest["launch_contract"]

        self.assertEqual(
            manifest["authoring_contract"]["data_sources"],
            ["runtime_files.xlsx", "runtime_files.csv"],
        )
        self.assertTrue(contract["requires_upload"])
        self.assertEqual(contract["accepts_file_types"], [".xlsx", ".csv"])

        validated = validate_launch_contract(contract)

        self.assertIsNotNone(validated)
        assert validated is not None
        self.assertEqual(validated["mode"], "job")
        self.assertEqual(validated["runner_scope"], "general")
        self.assertEqual(validated["result_surface"], "artifact_preview")
        self.assertTrue(validated["requires_upload"])
        self.assertEqual(validated["accepts_file_types"], ["xlsx", "csv"])
        self.assertEqual(validated["max_files_per_run"], 1)
        self.assertEqual(validated["max_file_size_mb"], 50)
        self.assertFalse(validated["needs_case_pdf"])

    def test_infer_honors_ppi_explicit_file_job_contract(self):
        manifest = _manifest()
        skill = {
            "skill_id": "sk-ppi",
            "skill_code": manifest["skill"]["skill_code"],
            "skill_name": manifest["skill"]["skill_name"],
            "execution_profile": "general_flexible",
            "skill_scope": "general",
        }
        before_version = {
            "skill_version_id": "v-ppi-before",
            "runtime_mode": manifest["suggested_runtime_mode"],
            "runtime_adapter": manifest["suggested_runtime_mode"],
            "launch_contract_json": None,
        }
        version = {
            "skill_version_id": "v-ppi",
            "runtime_mode": manifest["suggested_runtime_mode"],
            "runtime_adapter": manifest["suggested_runtime_mode"],
            "launch_contract_json": json.dumps(manifest["launch_contract"], ensure_ascii=False),
        }

        before = infer_launch_contract(skill=skill, version=before_version)
        before_shell = resolve_preferred_entry_shell(skill, before_version, launch_contract=before)
        inferred = infer_launch_contract(skill=skill, version=version)
        shell = resolve_preferred_entry_shell(skill, version, launch_contract=inferred)

        self.assertEqual(before["mode"], "chat")
        self.assertEqual(before["result_surface"], "chat_session")
        self.assertFalse(before["requires_upload"])
        self.assertEqual(before["accepts_file_types"], [])
        self.assertEqual(before_shell, "chat")

        self.assertEqual(inferred["mode"], "job")
        self.assertEqual(inferred["runner_scope"], "general")
        self.assertEqual(inferred["result_surface"], "artifact_preview")
        self.assertTrue(inferred["requires_upload"])
        self.assertEqual(inferred["accepts_file_types"], ["xlsx", "csv"])
        self.assertEqual(inferred["max_files_per_run"], 1)
        self.assertEqual(inferred["max_file_size_mb"], 50)
        self.assertFalse(inferred["needs_case_pdf"])
        self.assertIsNone(shell)

    def test_ppi_launch_contract_runtime_file_preflight_when_enabled(self):
        from app.services.general_task_service import _validate_launch_contract_runtime_files
        from app.services.launch_input_validator import LaunchInputValidationError

        manifest = _manifest()
        version = {"launch_contract_json": json.dumps(manifest["launch_contract"], ensure_ascii=False)}

        with patch(
            "app.services.launch_input_validator.get_settings",
            return_value=SimpleNamespace(feature_launch_input_validator=True),
        ):
            with self.assertRaises(LaunchInputValidationError) as ctx:
                _validate_launch_contract_runtime_files(MagicMock(), version, [])

            self.assertEqual(ctx.exception.status_code, 422)
            self.assertEqual(ctx.exception.detail["error"], "files_required")

            with patch(
                "app.services.launch_input_validator.fetch_all",
                return_value=[{
                    "file_id": "file-ppi-xlsx",
                    "original_name": "ppi-prescriptions.xlsx",
                    "file_size_bytes": 1024,
                }],
            ) as mock_fetch_all:
                _validate_launch_contract_runtime_files(MagicMock(), version, ["file-ppi-xlsx"])

            mock_fetch_all.assert_called_once()

    def test_static_weak_readiness_accepts_ppi_upload_contract(self):
        result = evaluate_weak_llm_readiness(PPI_DIR)

        self.assertTrue(result["ok"], result)
        facts = result["facts"]["weak_llm_readiness"]
        self.assertTrue(facts["has_input_path_guidance"])
        self.assertTrue(facts["has_script_guidance"])
        self.assertNotIn(
            "weak_missing_input_path_guidance",
            {item["code"] for item in result["errors"]},
        )


if __name__ == "__main__":
    unittest.main()
