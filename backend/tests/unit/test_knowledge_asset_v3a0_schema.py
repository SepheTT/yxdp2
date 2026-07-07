from __future__ import annotations

import copy
import unittest
from pathlib import Path

from app.services.knowledge_asset_v3a0 import load_json, validate_knowledge_item_fixture


ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = ROOT / "tasks" / "knowledge-asset-v3a0-fixtures"


class KnowledgeAssetV3a0SchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.items = load_json(FIXTURE_DIR / "knowledge_items.json")
        self.ddi_item = self.items[0]

    def test_fixture_items_validate(self) -> None:
        results = [validate_knowledge_item_fixture(item) for item in self.items]

        self.assertEqual([result.errors for result in results], [[], [], [], []])

    def test_ddi_validator_requires_engine_drug_field(self) -> None:
        item = copy.deepcopy(self.ddi_item)
        item["normalized_payload"]["engine_projection"].pop("drug")

        result = validate_knowledge_item_fixture(item)

        self.assertIn("ddi_engine_drug_missing:ppi_ddi_clopidogrel_omeprazole_v3a0", result.errors)

    def test_hard_validator_requires_source_ref_with_matching_quote_hash(self) -> None:
        item = copy.deepcopy(self.ddi_item)
        item["source_refs"][0]["quote_hash"] = "sha256:not-the-real-quote"

        result = validate_knowledge_item_fixture(item)

        self.assertIn("source_refs_incomplete:ppi_ddi_clopidogrel_omeprazole_v3a0", result.errors)

    def test_support_only_source_rag_requires_matching_quote_hash(self) -> None:
        item = copy.deepcopy(self.items[2])
        item["source_refs"][0]["quote_hash"] = "sha256:not-the-real-quote"

        result = validate_knowledge_item_fixture(item)

        self.assertIn("source_refs_incomplete:ppi_long_term_reassessment_v3a0", result.errors)

    def test_rejects_non_plan_max_execution_class(self) -> None:
        item = copy.deepcopy(self.ddi_item)
        item["max_execution_class"] = "hard_validator"

        result = validate_knowledge_item_fixture(item)

        self.assertIn("max_execution_class_unsupported:ppi_ddi_clopidogrel_omeprazole_v3a0:hard_validator", result.errors)

    def test_deferred_numeric_op_cannot_be_v3a0_validator(self) -> None:
        item = copy.deepcopy(self.items[1])
        item["usage_tags"] = ["validator"]
        item["max_execution_class"] = "executable"
        item["condition_expression"]["signals"][0]["op"] = "lt"
        item["condition_expression"]["signals"][0]["fact_ref"] = "patient.labs.egfr"

        result = validate_knowledge_item_fixture(item)

        self.assertIn("condition_signal_op_not_v3a0_validator:ppi_conditional_bleeding_risk_v3a0:lt", result.errors)


if __name__ == "__main__":
    unittest.main()
