from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services.launch_input_validator import (
    LaunchInputValidationError,
    validate_launch_input_files,
    validate_retry_launch_input_files,
)


class LaunchInputValidatorTests(unittest.TestCase):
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
