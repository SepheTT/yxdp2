from __future__ import annotations

import unittest
import uuid
from pathlib import Path

from app.core.database import fetch_one, get_conn
from app.services.knowledge_item_service import (
    import_v3a0_fixtures_to_db,
    load_capsules_for_item,
    load_collection_items,
    load_json,
    mark_capsule_quote_updated,
    project_db_ddi_item_to_asset,
    route_collection_for_consumer,
    route_item_for_consumer,
    set_capsule_review_status,
    validate_knowledge_item_row,
)
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = ROOT / "tasks" / "knowledge-asset-v3a0-fixtures"
CONSUMER_INVENTORY = FIXTURE_DIR / "ppi_consumer_facts_inventory.json"
DDI_ITEM_ID = "ppi_ddi_clopidogrel_omeprazole_v3a0"


class KnowledgeItemStalePropagationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        set_up_temp_pg_schema(cls, prefix="test_knowledge_item_stale")

    @classmethod
    def tearDownClass(cls) -> None:
        tear_down_temp_pg_schema(cls)

    def setUp(self) -> None:
        self.collection_id = f"knowledge-stale-{uuid.uuid4().hex}"
        with get_conn() as conn:
            import_v3a0_fixtures_to_db(conn, FIXTURE_DIR, collection_id=self.collection_id)
            route_collection_for_consumer(conn, self.collection_id, load_json(CONSUMER_INVENTORY))
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            conn.execute("DELETE FROM knowledge_items")
            conn.execute("DELETE FROM evidence_capsules")
            conn.execute("DELETE FROM knowledge_item_collections")
            conn.commit()

    def _ddi_item_and_capsule(self):
        with get_conn() as conn:
            item = next(row for row in load_collection_items(conn, self.collection_id) if row["item_id"] == DDI_ITEM_ID)
            capsules = load_capsules_for_item(conn, item)
        return item, capsules[0]

    def test_quote_update_marks_capsule_item_and_collection_stale(self) -> None:
        item, capsule = self._ddi_item_and_capsule()
        with get_conn() as conn:
            update = mark_capsule_quote_updated(conn, capsule["capsule_id"], capsule["quote_text"] + " Updated.")
            conn.commit()

        self.assertEqual(update["stale_item_count"], 1)
        with get_conn() as conn:
            changed_capsule = fetch_one(conn, "SELECT * FROM evidence_capsules WHERE capsule_id = %s", (capsule["capsule_id"],))
            changed_item = fetch_one(conn, "SELECT stale FROM knowledge_items WHERE item_id = %s", (item["item_id"],))
            collection = fetch_one(
                conn,
                "SELECT stale FROM knowledge_item_collections WHERE collection_id = %s",
                (self.collection_id,),
            )

        self.assertEqual(changed_capsule["review_status"], "pending")
        self.assertTrue(changed_capsule["quote_hash"].startswith("sha256:"))
        self.assertTrue(changed_item["stale"])
        self.assertTrue(collection["stale"])
        with get_conn() as conn:
            with self.assertRaisesRegex(ValueError, "knowledge_item_stale"):
                project_db_ddi_item_to_asset(conn, DDI_ITEM_ID)

    def test_rejected_capsule_fail_closed_for_approved_executable_item(self) -> None:
        item, capsule = self._ddi_item_and_capsule()
        with get_conn() as conn:
            set_capsule_review_status(conn, capsule["capsule_id"], "rejected")
            item = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id = %s", (DDI_ITEM_ID,))
            capsules = load_capsules_for_item(conn, item)
            validation = validate_knowledge_item_row(item, capsules)
            decision = route_item_for_consumer(item, load_json(CONSUMER_INVENTORY), capsules)
            conn.commit()

        self.assertIn(f"capsules_not_approved:{DDI_ITEM_ID}", validation.errors)
        self.assertIn(f"capsule_status_blocks_item:{DDI_ITEM_ID}", validation.errors)
        self.assertEqual(decision["consumer_execution"], "fail_closed_no_executable")
        self.assertFalse(decision["can_emit_hard_finding"])
        with get_conn() as conn:
            with self.assertRaisesRegex(ValueError, "capsules_not_approved"):
                project_db_ddi_item_to_asset(conn, DDI_ITEM_ID)

    def test_pending_capsule_cannot_support_approved_executable_item(self) -> None:
        item, capsule = self._ddi_item_and_capsule()
        with get_conn() as conn:
            set_capsule_review_status(conn, capsule["capsule_id"], "pending")
            item = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id = %s", (DDI_ITEM_ID,))
            capsules = load_capsules_for_item(conn, item)
            validation = validate_knowledge_item_row(item, capsules)

        self.assertIn(f"capsules_not_approved:{DDI_ITEM_ID}", validation.errors)
        self.assertIn(f"capsule_status_blocks_item:{DDI_ITEM_ID}", validation.errors)


if __name__ == "__main__":
    unittest.main()
