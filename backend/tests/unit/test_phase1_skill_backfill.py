from __future__ import annotations

import json
import unittest

from app.services.phase1_skill_backfill_service import (
    infer_skill_canonical_patch,
    infer_skill_version_canonical_patch,
)


class TestPhase1SkillBackfill(unittest.TestCase):
    def test_infer_skill_patch_defaults_medical_to_package_evaluate(self):
        patch = infer_skill_canonical_patch(
            {
                "execution_profile": "medical_strict",
                "capability_type": None,
                "skill_kind": None,
                "domain_engine": None,
                "capability_family": None,
            },
            latest_version={"runtime_mode": "default"},
        )
        self.assertEqual(patch["skill_kind"], "package")
        self.assertEqual(patch["domain_engine"], "clinical")
        self.assertEqual(patch["capability_family"], "evaluate")

    def test_infer_skill_patch_marks_workflow_as_automate(self):
        patch = infer_skill_canonical_patch(
            {
                "execution_profile": "general_flexible",
                "capability_type": None,
                "skill_kind": None,
                "domain_engine": None,
                "capability_family": None,
            },
            latest_version={"runtime_mode": "workflow"},
        )
        self.assertEqual(patch["skill_kind"], "workflow")
        self.assertEqual(patch["domain_engine"], "general")
        self.assertEqual(patch["capability_family"], "automate")

    def test_infer_version_patch_sets_clinical_defaults(self):
        patch = infer_skill_version_canonical_patch(
            {"execution_profile": "medical_strict"},
            {
                "runtime_mode": "default",
                "runtime_adapter": None,
                "launch_contract_json": None,
                "output_object_types_json": None,
                "reasoning_schema_json": None,
            },
        )
        self.assertEqual(patch["runtime_adapter"], "clinical_case")
        self.assertEqual(json.loads(patch["output_object_types_json"]), ["finding"])
        self.assertEqual(json.loads(patch["launch_contract_json"])["result_surface"], "review_detail")

    def test_infer_version_patch_sets_workflow_runtime_and_artifacts(self):
        patch = infer_skill_version_canonical_patch(
            {"execution_profile": "general_flexible"},
            {
                "runtime_mode": "workflow",
                "runtime_adapter": None,
                "launch_contract_json": None,
                "output_object_types_json": None,
                "reasoning_schema_json": json.dumps(
                    {
                        "reasoning_units": [
                            {"unit_type": "summary", "unit_name": "Summary"},
                        ]
                    }
                ),
            },
        )
        self.assertEqual(patch["runtime_adapter"], "workflow")
        self.assertEqual(json.loads(patch["output_object_types_json"]), ["artifact"])
        self.assertEqual(json.loads(patch["launch_contract_json"])["result_surface"], "artifact_preview")
