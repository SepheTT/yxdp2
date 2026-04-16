from __future__ import annotations

import unittest

from app.services.clinical_method_bundle_service import (
    build_clinical_method_bundle,
    normalize_reasoning_schema_execution_mode,
)


class TestClinicalMethodBundleService(unittest.TestCase):
    def _authoring_bundle(self) -> dict:
        return {
            "facts_contract": {
                "outputs": [
                    {
                        "checklist_category": "病案首页",
                        "checklist": {
                            "items": [
                                {
                                    "id": "SD-001",
                                    "field": "出院时间",
                                    "check": "出院时间是否完整",
                                }
                            ]
                        },
                    }
                ]
            }
        }

    def _reasoning_schema(self) -> dict:
        return {
            "schema_version": "reasoning_schema_v0",
            "reasoning_units": [
                {
                    "unit_id": "sd_homepage",
                    "unit_name": "病案首页",
                    "unit_type": "review",
                    "checkpoints": [
                        {
                            "id": "SD-001",
                            "check": "出院时间是否完整",
                            "severity": "严重缺陷",
                            "source": "shandong_checklist",
                        }
                    ],
                }
            ],
        }

    def test_normalize_reasoning_schema_auto_enables_hybrid_mode(self) -> None:
        normalized = normalize_reasoning_schema_execution_mode(
            self._reasoning_schema(),
            authoring_bundle=self._authoring_bundle(),
        )

        self.assertEqual(normalized.get("execution_mode"), "hybrid_deterministic_first")
        self.assertEqual(
            (normalized.get("deterministic_hint_policy") or {}).get("fail_confidence_min"),
            "high",
        )

    def test_explicit_execution_mode_is_preserved(self) -> None:
        explicit = self._reasoning_schema()
        explicit["execution_mode"] = "platform_prompt"

        normalized = normalize_reasoning_schema_execution_mode(
            explicit,
            authoring_bundle=self._authoring_bundle(),
        )

        self.assertEqual(normalized.get("execution_mode"), "platform_prompt")
        self.assertIsNone(normalized.get("deterministic_hint_policy"))

    def test_build_bundle_persists_inferred_hybrid_mode(self) -> None:
        bundle = build_clinical_method_bundle(
            review_type="chart_qc_case_review",
            capability_type="chart_qc",
            clinical_intent="山东 chart QC",
            logic_notes="",
            facts_contract=self._authoring_bundle()["facts_contract"],
            reasoning_schema=self._reasoning_schema(),
        )

        reasoning_schema = bundle.get("reasoning_schema") or {}
        self.assertEqual(reasoning_schema.get("execution_mode"), "hybrid_deterministic_first")
        self.assertEqual(
            (reasoning_schema.get("deterministic_hint_policy") or {}).get("unresolved_action"),
            "fallback_to_llm",
        )


if __name__ == "__main__":
    unittest.main()
