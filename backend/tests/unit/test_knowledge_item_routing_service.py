from __future__ import annotations

import json
import unittest
import uuid
from pathlib import Path

from app.core.database import execute, fetch_one, get_conn
from app.services.knowledge_item_service import (
    dumps_json,
    import_v3a0_fixtures_to_db,
    load_capsules_for_item,
    load_collection_items,
    load_json,
    route_collection_for_consumer,
    route_item_for_consumer,
)
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = ROOT / "tasks" / "knowledge-asset-v3a0-fixtures"
CONSUMER_INVENTORY = FIXTURE_DIR / "ppi_consumer_facts_inventory.json"


class KnowledgeItemRoutingServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        set_up_temp_pg_schema(cls, prefix="test_knowledge_item_routing")

    @classmethod
    def tearDownClass(cls) -> None:
        tear_down_temp_pg_schema(cls)

    def setUp(self) -> None:
        self.collection_id = f"knowledge-routing-{uuid.uuid4().hex}"
        with get_conn() as conn:
            import_v3a0_fixtures_to_db(conn, FIXTURE_DIR, collection_id=self.collection_id)
            conn.commit()
        self.inventory = load_json(CONSUMER_INVENTORY)

    def tearDown(self) -> None:
        with get_conn() as conn:
            conn.execute("DELETE FROM knowledge_items")
            conn.execute("DELETE FROM evidence_capsules")
            conn.execute("DELETE FROM knowledge_item_collections")
            conn.commit()

    def test_routes_fixture_items_to_expected_surfaces(self) -> None:
        with get_conn() as conn:
            decisions = route_collection_for_consumer(conn, self.collection_id, self.inventory)
            conn.commit()

        by_item = {decision["item_id"]: decision for decision in decisions}
        self.assertEqual(
            by_item["ppi_ddi_clopidogrel_omeprazole_v3a0"]["consumer_execution"],
            "hard_rule_candidate",
        )
        self.assertTrue(by_item["ppi_ddi_clopidogrel_omeprazole_v3a0"]["can_emit_hard_finding"])
        self.assertEqual(by_item["ppi_conditional_bleeding_risk_v3a0"]["consumer_execution"], "fact_gap")
        self.assertEqual(
            by_item["ppi_conditional_bleeding_risk_v3a0"]["missing_facts"],
            ["patient.diagnoses", "patient.gi_bleeding_history"],
        )
        self.assertEqual(by_item["ppi_long_term_reassessment_v3a0"]["consumer_execution"], "source_rag_candidate")
        self.assertEqual(by_item["ppi_high_risk_factor_definition_v3a0"]["consumer_execution"], "source_rag_candidate")

        with get_conn() as conn:
            routed_items = load_collection_items(conn, self.collection_id)
        for item in routed_items:
            self.assertTrue(json.loads(item["runtime_projection_json"])["consumer_execution"])
            self.assertTrue(json.loads(item["capability_match_json"])["consumer_execution"])

    def test_numeric_condition_ops_are_fact_gap_not_hard_rule(self) -> None:
        with get_conn() as conn:
            item = next(
                row for row in load_collection_items(conn, self.collection_id)
                if row["item_id"] == "ppi_conditional_bleeding_risk_v3a0"
            )
            capsules = load_capsules_for_item(conn, item)
            expression = json.loads(item["condition_expression_json"])
            expression["signals"].append(
                {"fact_ref": "patient.labs.egfr", "op": "lt", "value": 30, "negate": False}
            )
            item["condition_expression_json"] = dumps_json(expression)
            decision = route_item_for_consumer(
                item,
                {"available_facts": ["patient.diagnoses", "patient.gi_bleeding_history", "patient.labs.egfr"]},
                capsules,
            )

        self.assertEqual(decision["consumer_execution"], "fact_gap")
        self.assertEqual(decision["unsupported_ops"], ["lt"])
        self.assertFalse(decision["can_emit_hard_finding"])

    def test_unresolved_subject_blocks_executable_projection(self) -> None:
        item_id = "ppi_ddi_clopidogrel_omeprazole_v3a0"
        with get_conn() as conn:
            item = next(row for row in load_collection_items(conn, self.collection_id) if row["item_id"] == item_id)
            subject = json.loads(item["subject_json"])
            subject["unresolved_terms"] = ["unknown interaction drug"]
            execute(
                conn,
                "UPDATE knowledge_items SET subject_json = %s WHERE item_id = %s",
                (dumps_json(subject), item_id),
            )
            conn.commit()

        with get_conn() as conn:
            item = next(row for row in load_collection_items(conn, self.collection_id) if row["item_id"] == item_id)
            capsules = load_capsules_for_item(conn, item)
            decision = route_item_for_consumer(item, self.inventory, capsules)

        self.assertEqual(decision["consumer_execution"], "fact_gap")
        self.assertIn("subject_unresolved", decision["failure_reasons"])
        self.assertFalse(decision["can_emit_hard_finding"])

    def test_reroute_for_different_consumer_does_not_change_item_or_collection_hash(self) -> None:
        item_id = "ppi_ddi_clopidogrel_omeprazole_v3a0"
        with get_conn() as conn:
            route_collection_for_consumer(conn, self.collection_id, self.inventory)
            first_item = fetch_one(conn, "SELECT item_hash FROM knowledge_items WHERE item_id = %s", (item_id,))
            first_collection = fetch_one(
                conn,
                "SELECT content_hash FROM knowledge_item_collections WHERE collection_id = %s",
                (self.collection_id,),
            )
            route_collection_for_consumer(
                conn,
                self.collection_id,
                {"consumer_id": "thin_consumer", "available_facts": []},
            )
            second_item = fetch_one(conn, "SELECT item_hash, runtime_projection_json FROM knowledge_items WHERE item_id = %s", (item_id,))
            second_collection = fetch_one(
                conn,
                "SELECT content_hash FROM knowledge_item_collections WHERE collection_id = %s",
                (self.collection_id,),
            )
            conn.commit()

        self.assertEqual(first_item["item_hash"], second_item["item_hash"])
        self.assertEqual(first_collection["content_hash"], second_collection["content_hash"])
        self.assertEqual(json.loads(second_item["runtime_projection_json"])["consumer_execution"], "fact_gap")


if __name__ == "__main__":
    unittest.main()
