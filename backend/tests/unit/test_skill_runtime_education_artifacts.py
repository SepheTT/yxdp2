from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class EducationArtifactHelperTests(unittest.TestCase):
    def test_is_education_artifact_recognizes_canonical_pair(self) -> None:
        from app.skill_runtime.education_artifacts import is_education_artifact

        self.assertTrue(is_education_artifact(artifact_kind="pharma_education_card"))
        self.assertTrue(is_education_artifact(unit_type="education"))
        self.assertTrue(
            is_education_artifact(artifact_kind="pharma_education_card", unit_type="education")
        )
        self.assertFalse(is_education_artifact(artifact_kind="case_summary"))
        self.assertFalse(is_education_artifact(unit_type="summary"))
        self.assertFalse(is_education_artifact())

    def test_unit_type_for_artifact_kind_round_trip(self) -> None:
        from app.skill_runtime.education_artifacts import (
            EDUCATION_ARTIFACT_KIND,
            EDUCATION_UNIT_TYPE,
            SUMMARY_UNIT_TYPE,
            unit_type_for_artifact_kind,
        )

        self.assertEqual(unit_type_for_artifact_kind(EDUCATION_ARTIFACT_KIND), EDUCATION_UNIT_TYPE)
        self.assertEqual(unit_type_for_artifact_kind("case_summary"), SUMMARY_UNIT_TYPE)
        self.assertEqual(unit_type_for_artifact_kind("review_artifact"), SUMMARY_UNIT_TYPE)
        self.assertEqual(unit_type_for_artifact_kind(None), SUMMARY_UNIT_TYPE)

    def test_artifact_kind_for_unit_type_uses_default(self) -> None:
        from app.skill_runtime.education_artifacts import artifact_kind_for_unit_type

        self.assertEqual(artifact_kind_for_unit_type("education"), "pharma_education_card")
        self.assertEqual(artifact_kind_for_unit_type("summary"), "case_summary")
        self.assertEqual(artifact_kind_for_unit_type("unknown", default="fallback"), "fallback")
        self.assertEqual(artifact_kind_for_unit_type(None, default="fallback"), "fallback")
        self.assertEqual(artifact_kind_for_unit_type(""), "")


class SingleSourceOfTruthTests(unittest.TestCase):
    """Adding a new education artifact kind should only require editing one place."""

    def test_extending_education_kinds_propagates_to_runtime_capability_routing(self) -> None:
        """Both helpers and runtime artifact persistence read the same set."""
        from app.skill_runtime import artifacts as runtime_artifacts
        from app.skill_runtime import education_artifacts

        new_kinds = frozenset(
            education_artifacts.EDUCATION_ARTIFACT_KINDS | {"pharma_education_card_v2"}
        )

        with patch.object(education_artifacts, "EDUCATION_ARTIFACT_KINDS", new_kinds):
            self.assertTrue(
                education_artifacts.is_education_artifact(artifact_kind="pharma_education_card_v2")
            )
            capability = runtime_artifacts._capability_for_output(
                {"artifact_kind": "pharma_education_card_v2"}, None
            )
            self.assertEqual(capability, education_artifacts.EDUCATION_CAPABILITY_TYPE)

    def test_extending_education_kinds_propagates_to_skill_version_unit_type(self) -> None:
        from app.skill_runtime import education_artifacts

        new_kinds = frozenset(
            education_artifacts.EDUCATION_ARTIFACT_KINDS | {"pharma_education_card_v2"}
        )

        with patch.object(education_artifacts, "EDUCATION_ARTIFACT_KINDS", new_kinds):
            self.assertEqual(
                education_artifacts.unit_type_for_artifact_kind("pharma_education_card_v2"),
                education_artifacts.EDUCATION_UNIT_TYPE,
            )

    def test_runtime_and_skill_version_share_helper_module(self) -> None:
        """Guard against future drift: both call sites must import from the helper."""
        import app.graph.nodes.load_skill_version as load_module
        import app.skill_runtime.artifacts as artifacts_module
        from app.skill_runtime import education_artifacts

        self.assertIs(
            artifacts_module.is_education_artifact, education_artifacts.is_education_artifact
        )
        self.assertIs(
            artifacts_module.artifact_kind_for_unit_type,
            education_artifacts.artifact_kind_for_unit_type,
        )
        self.assertIs(
            load_module.unit_type_for_artifact_kind,
            education_artifacts.unit_type_for_artifact_kind,
        )
        self.assertIs(load_module.EDUCATION_UNIT_TYPE, education_artifacts.EDUCATION_UNIT_TYPE)


if __name__ == "__main__":
    unittest.main()
