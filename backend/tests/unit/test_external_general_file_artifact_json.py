from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from pydantic import ValidationError


def _artifact_contract() -> dict:
    return {
        "schema_version": "external-interface/v1",
        "accepts_text": True,
        "accepts_files": True,
        "files_required": True,
        "file_count": {"min": 1, "max": 2},
        "file_policy": {"allowed_content_types": ["application/vnd.sqlite3"], "max_file_size_bytes": 1024},
        "domain_shape": "general_task",
        "runtime_file_purpose": "task_materials",
        "result_shape": "artifact_json",
        "result_artifact_path": "yibao_appeal_result.json",
        "result_schema_version": "yibao_appeal_result/v1",
        "caller_supplied_fields": ["input.input_text", "files"],
        "admin_fixed_fields": ["skill_id", "skill_version_id"],
    }


def _run_row(output_schema: dict | None = None) -> dict:
    return {
        "internal_run_ref_json": json.dumps({"kind": "general_run", "run_id": "general-run-1"}),
        "output_schema_json": json.dumps(output_schema or {}),
    }


class ExternalArtifactJsonSchemaTests(unittest.TestCase):
    def test_artifact_json_contract_is_valid_and_preserves_metadata(self):
        from app.schemas.external_interface import ExternalInterfaceV1

        contract = ExternalInterfaceV1.model_validate(_artifact_contract())

        self.assertEqual(contract.result_shape, "artifact_json")
        self.assertEqual(contract.result_artifact_path, "yibao_appeal_result.json")
        self.assertEqual(contract.result_schema_version, "yibao_appeal_result/v1")
        self.assertIn("result_artifact_path", contract.public_contract())

    def test_artifact_json_requires_relative_json_artifact_path_and_schema_version(self):
        from app.schemas.external_interface import ExternalInterfaceV1

        for patch_payload in (
            {"result_artifact_path": None},
            {"result_artifact_path": "/tmp/result.json"},
            {"result_artifact_path": "../result.json"},
            {"result_artifact_path": "..\\result.json"},
            {"result_artifact_path": "nested\\result.json"},
            {"result_artifact_path": "result.txt"},
            {"result_schema_version": None},
        ):
            payload = _artifact_contract()
            payload.update(patch_payload)
            with self.subTest(patch_payload=patch_payload):
                with self.assertRaises(ValidationError):
                    ExternalInterfaceV1.model_validate(payload)

    def test_projection_preserves_artifact_json_contract_metadata(self):
        from app.external.projection import external_output_schema_for_result_shape, normalize_external_output_schema

        schema = external_output_schema_for_result_shape(
            "artifact_json",
            adapter_kind="general_file_skill",
            result_artifact_path="yibao_appeal_result.json",
            result_schema_version="yibao_appeal_result/v1",
        )

        self.assertEqual(schema["result_shape"], "artifact_json")
        self.assertEqual(schema["result_artifact_path"], "yibao_appeal_result.json")
        self.assertEqual(schema["result_schema_version"], "yibao_appeal_result/v1")
        normalized = normalize_external_output_schema({**schema, "x-extra": True}, adapter_kind="general_file_skill")
        self.assertEqual(normalized["result_artifact_path"], "yibao_appeal_result.json")
        self.assertTrue(normalized["x-extra"])


class ExternalArtifactJsonAdapterTests(unittest.TestCase):
    def _output_schema(self) -> dict:
        return {
            "schema_version": "external-output/v1",
            "result_shape": "artifact_json",
            "result_artifact_path": "yibao_appeal_result.json",
            "result_schema_version": "yibao_appeal_result/v1",
        }

    def _general_row(self, artifact_path: Path, *, artifact: dict | None = None) -> dict:
        artifact_row = artifact or {"path": "yibao_appeal_result.json", "stored_path": str(artifact_path)}
        return {
            "run_id": "general-run-1",
            "status": "success",
            "output": "truncated markdown",
            "output_object_json": None,
            "output_artifacts_json": json.dumps([artifact_row]),
            "ended_at": "done-at",
        }

    @patch("app.external.adapters.fetch_one")
    def test_artifact_json_success_reads_artifact_and_strips_internal_keys(self, mock_fetch_one):
        from app.external.adapters import GeneralFileSkillAdapter

        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_path = Path(tmpdir) / "yibao_appeal_result.json"
            artifact_path.write_text(
                json.dumps(
                    {
                        "schema_version": "yibao_appeal_result/v1",
                        "report_markdown": "# full report",
                        "stored_path": "/private/path",
                        "nested": {"storage_key": "secret", "visible": True},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            mock_fetch_one.return_value = self._general_row(artifact_path)

            result = GeneralFileSkillAdapter().sync_status(MagicMock(), _run_row(self._output_schema()))

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.result_json["report_markdown"], "# full report")
        self.assertNotIn("stored_path", result.result_json)
        self.assertEqual(result.result_json["nested"], {"visible": True})

    @patch("app.external.adapters.fetch_one")
    def test_general_result_path_stays_unchanged_without_artifact_contract(self, mock_fetch_one):
        from app.external.adapters import GeneralFileSkillAdapter

        mock_fetch_one.return_value = {
            "run_id": "general-run-1",
            "status": "success",
            "output": "",
            "output_object_json": json.dumps({"answer": "ok", "general_run_id": "hidden"}),
            "output_artifacts_json": None,
            "ended_at": "done-at",
        }

        result = GeneralFileSkillAdapter().sync_status(MagicMock(), _run_row({"result_shape": "general_result"}))

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.result_json, {"answer": "ok"})

    @patch("app.external.adapters.fetch_one")
    def test_artifact_json_fail_closed_errors(self, mock_fetch_one):
        from app.external.adapters import GeneralFileSkillAdapter

        cases: list[tuple[str, str, bytes]] = [
            ("RESULT_ARTIFACT_INVALID_JSON", "not json", b"{not-json"),
            ("RESULT_ARTIFACT_NOT_OBJECT", "array", b"[]"),
            ("RESULT_ARTIFACT_EMPTY", "empty", b"{}"),
            (
                "RESULT_ARTIFACT_SCHEMA_MISMATCH",
                "schema mismatch",
                json.dumps({"schema_version": "other/v1", "report_markdown": "x"}).encode("utf-8"),
            ),
        ]
        for expected_code, label, payload in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmpdir:
                artifact_path = Path(tmpdir) / "yibao_appeal_result.json"
                artifact_path.write_bytes(payload)
                mock_fetch_one.return_value = self._general_row(artifact_path)

                result = GeneralFileSkillAdapter().sync_status(MagicMock(), _run_row(self._output_schema()))

                self.assertEqual(result.status, "failed")
                self.assertEqual(result.error_json["code"], expected_code)

    @patch("app.external.adapters.fetch_one")
    def test_artifact_json_missing_and_too_large_fail_closed(self, mock_fetch_one):
        from app.external.adapters import ARTIFACT_JSON_MAX_BYTES, GeneralFileSkillAdapter

        mock_fetch_one.return_value = {
            "run_id": "general-run-1",
            "status": "success",
            "output": "",
            "output_object_json": None,
            "output_artifacts_json": json.dumps([]),
            "ended_at": "done-at",
        }
        missing = GeneralFileSkillAdapter().sync_status(MagicMock(), _run_row(self._output_schema()))
        self.assertEqual(missing.status, "failed")
        self.assertEqual(missing.error_json["code"], "RESULT_ARTIFACT_MISSING")

        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_path = Path(tmpdir) / "yibao_appeal_result.json"
            artifact_path.write_bytes(b" " * (ARTIFACT_JSON_MAX_BYTES + 1))
            mock_fetch_one.return_value = self._general_row(artifact_path)

            too_large = GeneralFileSkillAdapter().sync_status(MagicMock(), _run_row(self._output_schema()))

        self.assertEqual(too_large.status, "failed")
        self.assertEqual(too_large.error_json["code"], "RESULT_ARTIFACT_TOO_LARGE")

    @patch("app.external.adapters.fetch_one")
    def test_artifact_json_reconstructs_path_when_stored_path_is_missing(self, mock_fetch_one):
        from app.external.adapters import GeneralFileSkillAdapter

        with tempfile.TemporaryDirectory() as tmpdir:
            artifacts_root = Path(tmpdir) / "artifacts"
            artifact_path = artifacts_root / "general-run-1" / "yibao_appeal_result.json"
            artifact_path.parent.mkdir(parents=True)
            artifact_path.write_text(
                json.dumps({"schema_version": "yibao_appeal_result/v1", "report_markdown": "# report"}),
                encoding="utf-8",
            )
            mock_fetch_one.return_value = self._general_row(
                artifact_path,
                artifact={"path": "yibao_appeal_result.json"},
            )
            with patch(
                "app.services.general_agent_runtime_service.get_settings",
                return_value=SimpleNamespace(storage_root=tmpdir),
            ):
                result = GeneralFileSkillAdapter().sync_status(MagicMock(), _run_row(self._output_schema()))

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.result_json["report_markdown"], "# report")


class ExternalArtifactJsonWorkerTests(unittest.TestCase):
    @patch("app.external.worker.fetch_one")
    def test_worker_loads_output_schema_json_for_adapter_contract(self, mock_fetch_one):
        from app.external.worker import load_external_run_for_worker

        mock_fetch_one.return_value = {"external_run_id": "ext-1", "output_schema_json": "{}"}

        row = load_external_run_for_worker(MagicMock(), "ext-1")

        self.assertEqual(row["output_schema_json"], "{}")
        self.assertIn("e.output_schema_json", mock_fetch_one.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
