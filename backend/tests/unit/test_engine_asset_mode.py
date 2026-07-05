from __future__ import annotations

import copy
import unittest
from unittest.mock import patch

from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
from app.skills_runtime.prescription_review_engine.facts import load_builtin_clinical_dictionaries
from backend.tests.support.asset_v1a_utils import (
    PPI_REVIEW_TYPE,
    builtin_dictionaries_with_virtual_ppi_alias,
    canonical_asset_content_hash,
    minimal_asset_rule,
    ppi_patient_state,
)


def _asset_source(rules: dict[str, dict], dictionaries: dict) -> dict:
    return {
        "collection_id": "asset-engine-collection",
        "version": "1",
        "content_hash": canonical_asset_content_hash(rules=rules, dictionaries=dictionaries),
        "rules": rules,
        "dictionaries": dictionaries,
        "warnings": [],
    }


class EngineAssetModeTests(unittest.TestCase):
    def test_asset_mode_uses_asset_rules_only_with_warning(self) -> None:
        dictionaries = copy.deepcopy(load_builtin_clinical_dictionaries())
        asset_rule = minimal_asset_rule("asset_engine_only_v1")
        legacy_rule = minimal_asset_rule("legacy_should_be_ignored_v1")
        state = ppi_patient_state()
        state["asset_rule_source"] = _asset_source({"asset_engine_only_v1": asset_rule}, dictionaries)
        state["skill_dsl_bundle"] = {PPI_REVIEW_TYPE: {"rules": [legacy_rule]}}

        findings, _summary = run_ppi_rule_engine(state)

        self.assertEqual([item["rule_id"] for item in findings], ["asset_engine_only_v1"])
        self.assertTrue(
            any(item.get("type") == "asset_mode_ignored_dsl_overrides" for item in state.get("warnings", []))
        )

    def test_asset_mode_ignores_authoring_dictionaries(self) -> None:
        asset_dictionaries = builtin_dictionaries_with_virtual_ppi_alias("虚拟PPI")
        authoring_dictionaries = copy.deepcopy(load_builtin_clinical_dictionaries())
        asset_rule = minimal_asset_rule("asset_dictionary_only_v1")
        state = ppi_patient_state(raw_name="虚拟PPI")
        state["asset_rule_source"] = _asset_source({"asset_dictionary_only_v1": asset_rule}, asset_dictionaries)
        state["skill_authoring_bundle"] = {
            PPI_REVIEW_TYPE: {
                "clinical_dictionaries": authoring_dictionaries,
            }
        }

        findings, _summary = run_ppi_rule_engine(state)

        self.assertEqual([item["rule_id"] for item in findings], ["asset_dictionary_only_v1"])
        self.assertTrue(
            any(item.get("type") == "asset_mode_ignored_authoring_overrides" for item in state.get("warnings", []))
        )

    def test_legacy_mode_unchanged(self) -> None:
        state = ppi_patient_state()
        rule = minimal_asset_rule("legacy_mode_rule_v1")
        state["skill_dsl_bundle"] = {PPI_REVIEW_TYPE: {"rules": [rule]}}

        expected, expected_summary = run_ppi_rule_engine(copy.deepcopy(state))
        actual, actual_summary = run_ppi_rule_engine(copy.deepcopy(state))

        self.assertEqual(actual, expected)
        self.assertEqual(actual_summary, expected_summary)

    def test_node_fail_closed_no_silent_fallback(self) -> None:
        from app.graph.nodes.run_prescription_review_engine import run_prescription_review_engine
        from app.skills_runtime.prescription_review_engine.asset_loader import AssetLoadError

        state = ppi_patient_state()
        state["skill_meta_bundle"] = {
            PPI_REVIEW_TYPE: {
                "skill_id": "asset-skill-missing",
                "asset_source_mode": "asset",
            }
        }
        with patch(
            "app.graph.nodes.run_prescription_review_engine.load_published_asset_for_skill",
            side_effect=AssetLoadError("boom"),
        ), patch(
            "app.graph.nodes.run_prescription_review_engine.run_ppi_rule_engine",
            side_effect=AssertionError("engine must not be called"),
        ):
            result = run_prescription_review_engine(state, conn=object())

        self.assertTrue(result["flags"]["blocked"])
        self.assertEqual(result["errors"][-1]["error_stage"], "asset_load")


if __name__ == "__main__":
    unittest.main()
