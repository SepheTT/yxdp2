from __future__ import annotations

import copy
import unittest
from pathlib import Path

from app.services.knowledge_asset_v3a0 import load_json, route_item_for_consumer


ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = ROOT / "tasks" / "knowledge-asset-v3a0-fixtures"


class KnowledgeAssetV3a0RoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.items = load_json(FIXTURE_DIR / "knowledge_items.json")
        self.inventory = load_json(FIXTURE_DIR / "ppi_consumer_facts_inventory.json")

    def test_ddi_item_routes_to_hard_rule_when_required_facts_available(self) -> None:
        routed = route_item_for_consumer(self.items[0], self.inventory)

        self.assertEqual(routed["consumer_execution"], "hard_rule")
        self.assertEqual(routed["result_surface"], "hard_finding")
        self.assertTrue(routed["can_emit_hard_finding"])

    def test_conditional_item_routes_to_fact_gap_for_missing_patient_facts(self) -> None:
        routed = route_item_for_consumer(self.items[1], self.inventory)

        self.assertEqual(routed["consumer_execution"], "fact_gap")
        self.assertEqual(routed["result_surface"], "checklist_or_insufficient_info")
        self.assertEqual(
            routed["missing_facts"],
            ["patient.diagnoses", "patient.gi_bleeding_history"],
        )
        self.assertFalse(routed["can_emit_hard_finding"])

    def test_numeric_threshold_op_routes_to_fact_gap_in_v3a0(self) -> None:
        item = copy.deepcopy(self.items[1])
        item["condition_expression"]["signals"].append(
            {
                "fact_ref": "patient.labs.egfr",
                "op": "lt",
                "value": 30,
                "normalized_ref": "lab_id",
                "negate": False,
            }
        )

        routed = route_item_for_consumer(item, self.inventory)

        self.assertEqual(routed["consumer_execution"], "fact_gap")
        self.assertIn("lt", routed["unsupported_ops"])

    def test_structured_rag_item_routes_to_source_rag(self) -> None:
        routed = route_item_for_consumer(self.items[2], self.inventory)

        self.assertEqual(routed["consumer_execution"], "source_rag")
        self.assertEqual(routed["result_surface"], "grounded_answer")
        self.assertFalse(routed["can_emit_hard_finding"])


if __name__ == "__main__":
    unittest.main()
