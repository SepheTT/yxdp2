from __future__ import annotations

import os
import sys
import unittest
import json
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi import HTTPException

from app.api.v1.skill_platform import SkillPlanDryRunRequest, dry_run_skill_platform_plan
from app.core.config import get_settings
from app.services.skill_normalizer.product_intent_resolver import ProductIntentResolution


class ProductRegistryRealDemandValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        fixture_path = (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "product_registry"
            / "real_demand_cases.json"
        )
        raw = json.loads(fixture_path.read_text(encoding="utf-8"))
        cls.cases = list(raw["cases"])

    @contextmanager
    def _creator_flags(self, *, table_batch: bool = True):
        original_registry = os.environ.get("FEATURE_PRODUCT_REGISTRY_V1")
        original_intent = os.environ.get("FEATURE_PRODUCT_REGISTRY_LLM_INTENT")
        original_table_batch = os.environ.get("FEATURE_CLINICAL_TABLE_BATCH")
        os.environ["FEATURE_PRODUCT_REGISTRY_V1"] = "true"
        os.environ["FEATURE_PRODUCT_REGISTRY_LLM_INTENT"] = "true"
        os.environ["FEATURE_CLINICAL_TABLE_BATCH"] = "true" if table_batch else "false"
        get_settings.cache_clear()
        try:
            yield
        finally:
            if original_registry is None:
                os.environ.pop("FEATURE_PRODUCT_REGISTRY_V1", None)
            else:
                os.environ["FEATURE_PRODUCT_REGISTRY_V1"] = original_registry
            if original_intent is None:
                os.environ.pop("FEATURE_PRODUCT_REGISTRY_LLM_INTENT", None)
            else:
                os.environ["FEATURE_PRODUCT_REGISTRY_LLM_INTENT"] = original_intent
            if original_table_batch is None:
                os.environ.pop("FEATURE_CLINICAL_TABLE_BATCH", None)
            else:
                os.environ["FEATURE_CLINICAL_TABLE_BATCH"] = original_table_batch
            get_settings.cache_clear()

    def _dry_run_with_resolution(
        self,
        *,
        intent: str,
        resolution: ProductIntentResolution,
    ) -> dict:
        with (
            self._creator_flags(),
            patch(
                "app.services.skill_normalizer.product_intent_resolver.resolve_product_intent",
                return_value=resolution,
            ),
        ):
            return dry_run_skill_platform_plan(
                SkillPlanDryRunRequest(intent=intent),
                current_user={},  # type: ignore[arg-type]
            )["data"]["plan"]

    def _case(self, case_id: str) -> dict:
        for item in self.cases:
            if item["id"] == case_id:
                return item
        raise AssertionError(f"missing fixture case {case_id}")

    def test_real_demand_ppi_excel_batch_routes_to_table_batch_with_confirmations(self) -> None:
        case = self._case("ppi_excel_batch")
        plan = self._dry_run_with_resolution(
            intent=case["intent"],
            resolution=ProductIntentResolution.model_validate(case["mock_resolution"]),
        )

        self.assertEqual(plan["recommendation"]["product_id"], case["expected_product_id"])
        self.assertGreaterEqual(plan["recommendation"]["confidence"], case["min_confidence"])
        self.assertEqual(plan["recommendation"]["runtime_adapter"], case["expected_runtime_adapter"])
        self.assertEqual(plan["missing_capabilities"], [])
        question_ids = {str(item.get("id")) for item in plan["confirmation_questions"]}
        for expected_question_id in case["expected_confirmation_question_ids"]:
            self.assertIn(expected_question_id, question_ids)
        self.assertTrue(all(item.get("required") is True for item in plan["confirmation_questions"]))

    def test_real_demand_anticoag_chart_review_routes_to_chart_qc(self) -> None:
        case = self._case("anticoag_chart_review")
        plan = self._dry_run_with_resolution(
            intent=case["intent"],
            resolution=ProductIntentResolution.model_validate(case["mock_resolution"]),
        )

        self.assertEqual(plan["recommendation"]["product_id"], case["expected_product_id"])
        self.assertEqual(plan["recommendation"]["review_type"], case["expected_review_type"])
        self.assertEqual(plan["recommendation"]["runtime_adapter"], case["expected_runtime_adapter"])
        self.assertGreaterEqual(plan["recommendation"]["confidence"], case["min_confidence"])
        self.assertEqual(plan["missing_capabilities"], [])
        self.assertEqual(plan["confirmation_questions"], [])

    def test_real_demand_unavailable_products_fail_closed_with_gap_hints(self) -> None:
        cases = [item for item in self.cases if item["expected_outcome"] == "unresolved"]
        self.assertEqual(len(cases), 3)
        for case in cases:
            with self.subTest(intent=case["intent"]):
                with (
                    self._creator_flags(),
                    patch(
                        "app.services.skill_normalizer.product_intent_resolver.resolve_product_intent",
                        return_value=ProductIntentResolution.model_validate(case["mock_resolution"]),
                    ),
                ):
                    with self.assertRaises(HTTPException) as ctx:
                        dry_run_skill_platform_plan(
                            SkillPlanDryRunRequest(intent=case["intent"]),
                            current_user={},  # type: ignore[arg-type]
                        )

                self.assertEqual(ctx.exception.status_code, 422)
                detail = ctx.exception.detail
                self.assertIsInstance(detail, dict)
                assert isinstance(detail, dict)
                self.assertEqual(detail["code"], "product_intent_unresolved")
                self.assertEqual(
                    [str(item.get("text")) for item in detail["unsupported_segments"]],
                    case["expected_unsupported_segments"],
                )


if __name__ == "__main__":
    unittest.main()
