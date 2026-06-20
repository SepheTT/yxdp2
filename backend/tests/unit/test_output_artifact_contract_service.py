from __future__ import annotations

import json
import unittest


class TestOutputArtifactContractService(unittest.TestCase):
    def test_normalizes_output_prefixed_required_path(self) -> None:
        from app.services.output_artifact_contract_service import normalize_output_artifact_contract

        self.assertEqual(
            normalize_output_artifact_contract({
                "schema_version": "output_artifact_contract_v1",
                "required_artifacts": [{"path": "/output/result.json"}],
            }),
            {
                "schema_version": "output_artifact_contract_v1",
                "required_artifacts": [{"path": "result.json"}],
            },
        )

    def test_missing_required_artifacts_matches_name_or_path(self) -> None:
        from app.services.output_artifact_contract_service import missing_required_artifacts

        contract = {
            "schema_version": "output_artifact_contract_v1",
            "required_artifacts": [{"path": "result.json"}],
        }

        self.assertEqual(missing_required_artifacts(contract, [{"name": "result.json"}]), [])
        self.assertEqual(missing_required_artifacts(contract, [{"path": "/output/result.json"}]), [])
        self.assertEqual(missing_required_artifacts(contract, []), ["result.json"])

    def test_runtime_helper_fail_closes_missing_required_artifact(self) -> None:
        from app.services.general_task_service import _assert_required_output_artifacts
        from app.services.output_artifact_contract_service import OutputArtifactContractError

        version = {
            "output_schema_json": json.dumps({
                "output_artifact_contract": {
                    "schema_version": "output_artifact_contract_v1",
                    "required_artifacts": [{"path": "result.json"}],
                }
            })
        }

        with self.assertRaises(OutputArtifactContractError) as ctx:
            _assert_required_output_artifacts(version, [])

        self.assertEqual(ctx.exception.error_stage, "output_artifact_contract")
        self.assertIn("required_output_artifacts_missing: result.json", str(ctx.exception))

    def test_runtime_helper_noops_without_contract(self) -> None:
        from app.services.general_task_service import _assert_required_output_artifacts

        _assert_required_output_artifacts({"output_schema_json": "{}"}, [])


if __name__ == "__main__":
    unittest.main()
