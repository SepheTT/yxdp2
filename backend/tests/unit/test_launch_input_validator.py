from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services.launch_input_validator import (
    LaunchInputValidationError,
    validate_launch_input_files,
    validate_retry_launch_input_files,
)


class LaunchInputValidatorTests(unittest.TestCase):
    @patch("app.services.launch_input_validator.get_settings")
    def test_strict_implicit_file_contract_fails_even_when_legacy_flag_is_disabled(self, mock_settings) -> None:
        mock_settings.return_value.feature_launch_input_validator = False

        with self.assertRaises(LaunchInputValidationError) as raised:
            validate_launch_input_files(
                object(),
                file_ids=["file-1"],
                launch_contract_snapshot={},
                require_explicit_contract_when_files=True,
            )

        self.assertEqual(raised.exception.detail["error"], "explicit_file_contract_required")

    def test_feature_disabled_is_noop(self) -> None:
        with patch("app.services.launch_input_validator.fetch_all") as fetch_all:
            result = validate_launch_input_files(
                object(),
                skill_ids=["skill-1"],
                file_ids=["file-1"],
                enabled=False,
            )

        self.assertFalse(result.checked)
        fetch_all.assert_not_called()

    def test_non_table_batch_skill_does_not_validate_files(self) -> None:
        with patch(
            "app.services.launch_input_validator.fetch_all",
            return_value=[{"skill_id": "skill-1", "runtime_adapter": "clinical_case"}],
        ) as fetch_all:
            result = validate_launch_input_files(
                object(),
                skill_ids=["skill-1"],
                file_ids=["file-1"],
                enabled=True,
            )

        self.assertFalse(result.checked)
        self.assertEqual(fetch_all.call_count, 1)

    def test_launch_contract_without_file_requirement_is_noop(self) -> None:
        with patch("app.services.launch_input_validator.fetch_all") as fetch_all:
            result = validate_launch_input_files(
                object(),
                launch_contract_snapshot={
                    "launch_contract": {
                        "mode": "chat",
                        "result_surface": "chat_session",
                        "runner_scope": "general",
                        "requires_upload": False,
                        "accepts_file_types": [],
                        "max_files_per_run": 1,
                        "max_file_size_mb": 50,
                    }
                },
                enabled=True,
            )

        self.assertFalse(result.checked)
        fetch_all.assert_not_called()

    def test_launch_contract_requires_upload_before_run(self) -> None:
        with self.assertRaises(LaunchInputValidationError) as ctx:
            validate_launch_input_files(
                object(),
                launch_contract_snapshot={
                    "launch_contract": {
                        "mode": "job",
                        "result_surface": "artifact_preview",
                        "runner_scope": "general",
                        "requires_upload": True,
                        "accepts_file_types": ["xlsx"],
                        "max_files_per_run": 1,
                        "max_file_size_mb": 50,
                        "needs_case_pdf": False,
                    }
                },
                enabled=True,
            )

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.detail["error"], "files_required")
        self.assertEqual(ctx.exception.detail["accepted_file_types"], ["xlsx"])

    def test_launch_contract_rejects_wrong_file_type(self) -> None:
        with patch(
            "app.services.launch_input_validator.fetch_all",
            return_value=[{"file_id": "file-1", "original_name": "notes.pdf", "file_size_bytes": 10}],
        ):
            with self.assertRaises(LaunchInputValidationError) as ctx:
                validate_launch_input_files(
                    object(),
                    file_ids=["file-1"],
                    launch_contract_snapshot={
                        "launch_contract": {
                            "mode": "job",
                            "result_surface": "artifact_preview",
                            "runner_scope": "general",
                            "requires_upload": True,
                            "accepts_file_types": ["xlsx", "csv"],
                            "max_files_per_run": 1,
                            "max_file_size_mb": 50,
                        }
                    },
                    enabled=True,
                )

        self.assertEqual(ctx.exception.detail["error"], "invalid_file_type")
        self.assertEqual(ctx.exception.detail["actual_extension"], "pdf")
        self.assertEqual(ctx.exception.detail["accepted_file_types"], ["csv", "xlsx"])

    def test_launch_contract_accepts_declared_runtime_file(self) -> None:
        with patch(
            "app.services.launch_input_validator.fetch_all",
            return_value=[{"file_id": "file-1", "original_name": "sheet.xlsx", "file_size_bytes": 10}],
        ):
            result = validate_launch_input_files(
                object(),
                file_ids=["file-1"],
                launch_contract_snapshot={
                    "launch_contract": {
                        "mode": "job",
                        "result_surface": "artifact_preview",
                        "runner_scope": "general",
                        "requires_upload": True,
                        "accepts_file_types": ["xlsx"],
                        "max_files_per_run": 1,
                        "max_file_size_mb": 50,
                        "needs_case_pdf": False,
                    }
                },
                enabled=True,
            )

        self.assertTrue(result.checked)
        self.assertEqual(result.runtime_adapter, "launch_contract")
        self.assertEqual(result.file_count, 1)

    def test_launch_contract_accepts_declared_sqlite_runtime_file(self) -> None:
        with patch(
            "app.services.launch_input_validator.fetch_all",
            return_value=[{"file_id": "file-1", "original_name": "encounter.sqlite", "file_size_bytes": 10}],
        ):
            result = validate_launch_input_files(
                object(),
                file_ids=["file-1"],
                launch_contract_snapshot={
                    "launch_contract": {
                        "mode": "job",
                        "result_surface": "artifact_preview",
                        "runner_scope": "general",
                        "requires_upload": True,
                        "accepts_file_types": ["sqlite", "db"],
                        "max_files_per_run": 1,
                        "max_file_size_mb": 100,
                    }
                },
                enabled=True,
            )

        self.assertTrue(result.checked)
        self.assertEqual(result.runtime_adapter, "launch_contract")
        self.assertEqual(result.file_count, 1)

    def test_table_batch_rejects_pdf_file(self) -> None:
        with patch(
            "app.services.launch_input_validator.fetch_all",
            side_effect=[
                [{"skill_id": "skill-1", "runtime_adapter": "clinical_table_batch"}],
                [{"file_id": "file-1", "original_name": "case.pdf", "file_size_bytes": 10}],
            ],
        ):
            with self.assertRaises(LaunchInputValidationError) as ctx:
                validate_launch_input_files(
                    object(),
                    skill_ids=["skill-1"],
                    file_ids=["file-1"],
                    enabled=True,
                )

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.detail["error"], "invalid_file_type")
        self.assertEqual(ctx.exception.detail["actual_extension"], "pdf")

    def test_table_batch_rejects_multiple_files(self) -> None:
        with patch(
            "app.services.launch_input_validator.fetch_all",
            side_effect=[
                [{"skill_id": "skill-1", "runtime_adapter": "clinical_table_batch"}],
                [
                    {"file_id": "file-1", "original_name": "a.xlsx", "file_size_bytes": 10},
                    {"file_id": "file-2", "original_name": "b.xlsx", "file_size_bytes": 10},
                ],
            ],
        ):
            with self.assertRaises(LaunchInputValidationError) as ctx:
                validate_launch_input_files(
                    object(),
                    skill_ids=["skill-1"],
                    file_ids=["file-1", "file-2"],
                    enabled=True,
                )

        self.assertEqual(ctx.exception.detail["error"], "too_many_files")
        self.assertEqual(ctx.exception.detail["max_files"], 1)

    def test_table_batch_accepts_case_xlsx_file(self) -> None:
        with patch(
            "app.services.launch_input_validator.fetch_all",
            side_effect=[
                [{"skill_id": "skill-1", "runtime_adapter": "clinical_table_batch"}],
                [{"file_id": "file-1", "original_name": "ppi.xlsx", "file_size_bytes": 10}],
            ],
        ):
            result = validate_launch_input_files(
                object(),
                skill_ids=["skill-1"],
                case_id="case-1",
                enabled=True,
            )

        self.assertTrue(result.checked)
        self.assertEqual(result.runtime_adapter, "clinical_table_batch")
        self.assertEqual(result.file_count, 1)

    def test_launch_contract_snapshot_can_drive_table_batch_validation(self) -> None:
        with patch(
            "app.services.launch_input_validator.fetch_all",
            return_value=[{"file_id": "file-1", "original_name": "case.pdf", "file_size_bytes": 10}],
        ):
            with self.assertRaises(LaunchInputValidationError) as ctx:
                validate_launch_input_files(
                    object(),
                    skill_ids=[],
                    file_ids=["file-1"],
                    launch_contract_snapshot={"runtime_adapter": "clinical_table_batch"},
                    enabled=True,
                )

        self.assertEqual(ctx.exception.detail["error"], "invalid_file_type")

    def test_retry_revalidates_original_case_files(self) -> None:
        with (
            patch(
                "app.services.launch_input_validator.fetch_one",
                return_value={
                    "run_id": "run-1",
                    "case_id": "case-1",
                    "skill_ids_json": '["skill-1"]',
                    "review_types_json": '["ppi_medication_review"]',
                    "selected_skills_json": "[]",
                },
            ),
            patch(
                "app.services.launch_input_validator.fetch_all",
                side_effect=[
                    [{"skill_id": "skill-1", "runtime_adapter": "clinical_table_batch"}],
                    [{"file_id": "file-1", "original_name": "ppi.csv", "file_size_bytes": 10}],
                ],
            ),
        ):
            result = validate_retry_launch_input_files(object(), "run-1", enabled=True)

        self.assertTrue(result.checked)
        self.assertEqual(result.file_count, 1)


if __name__ == "__main__":
    unittest.main()
