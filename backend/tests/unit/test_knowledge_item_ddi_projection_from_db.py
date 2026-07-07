from __future__ import annotations

import unittest
import uuid
from pathlib import Path

from app.core.database import get_conn
from app.graph.nodes.load_skill_version import load_skill_version
from app.graph.nodes.run_prescription_review_engine import run_prescription_review_engine
from app.services.knowledge_item_service import (
    build_ppi_clopidogrel_state,
    import_v3a0_fixtures_to_db,
    load_json,
    project_db_ddi_item_to_asset,
    route_collection_for_consumer,
)
from app.skills_runtime.prescription_review_engine.asset_loader import compute_asset_content_hash
from app.skills_runtime.prescription_review_engine.facts import CLINICAL_DICTIONARY_FILES
from backend.tests.support.asset_v1a_utils import AssetV1aDbFixture
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = ROOT / "tasks" / "knowledge-asset-v3a0-fixtures"
CONSUMER_INVENTORY = FIXTURE_DIR / "ppi_consumer_facts_inventory.json"
DDI_ITEM_ID = "ppi_ddi_clopidogrel_omeprazole_v3a0"


class KnowledgeItemDdiProjectionFromDbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        set_up_temp_pg_schema(cls, prefix="test_knowledge_item_ddi")

    @classmethod
    def tearDownClass(cls) -> None:
        tear_down_temp_pg_schema(cls)

    def setUp(self) -> None:
        self.collection_id = f"knowledge-ddi-{uuid.uuid4().hex}"
        self.asset_fixture = AssetV1aDbFixture()
        with get_conn() as conn:
            import_v3a0_fixtures_to_db(conn, FIXTURE_DIR, collection_id=self.collection_id)
            route_collection_for_consumer(conn, self.collection_id, load_json(CONSUMER_INVENTORY))
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            self.asset_fixture.cleanup(conn)
            conn.execute("DELETE FROM knowledge_items")
            conn.execute("DELETE FROM evidence_capsules")
            conn.execute("DELETE FROM knowledge_item_collections")
            conn.commit()

    def test_projected_ddi_asset_uses_v1a_hash_and_complete_dictionary_keyset(self) -> None:
        with get_conn() as conn:
            projection = project_db_ddi_item_to_asset(conn, DDI_ITEM_ID)

        self.assertEqual(set(projection.dictionaries), set(CLINICAL_DICTIONARY_FILES))
        self.assertEqual(
            projection.content_hash,
            compute_asset_content_hash(rules=projection.rules, dictionaries=projection.dictionaries),
        )
        self.assertIn(f"v3a1_{DDI_ITEM_ID}_rule", projection.rules)
        entries = projection.dictionaries["ddi_catalog"]["interacting_drugs"]
        self.assertTrue(any(entry.get("drug") == "clopidogrel" for entry in entries))

    def test_projection_requires_db_routing_match(self) -> None:
        with get_conn() as conn:
            conn.execute(
                "UPDATE knowledge_items SET runtime_projection_json = '{}', capability_match_json = '{}' WHERE item_id = %s",
                (DDI_ITEM_ID,),
            )
            conn.commit()

        with get_conn() as conn:
            with self.assertRaisesRegex(ValueError, "knowledge_item_not_hard_rule_candidate"):
                project_db_ddi_item_to_asset(conn, DDI_ITEM_ID)

    def test_projected_ddi_asset_runs_through_db_backed_v1a_loader_and_engine(self) -> None:
        with get_conn() as conn:
            projection = project_db_ddi_item_to_asset(conn, DDI_ITEM_ID)
            self.asset_fixture.seed_skill(conn, asset_source_mode="asset", compiled_dsl={"rules": []})
            collection_id = self.asset_fixture.seed_asset(
                conn,
                rules=projection.rules,
                dictionaries=projection.dictionaries,
            )
            conn.commit()

        state = build_ppi_clopidogrel_state()
        state["runtime_options"] = {"selected_skill_ids": [self.asset_fixture.skill_id]}
        with get_conn() as conn:
            loaded = load_skill_version(state, conn)
            result = run_prescription_review_engine(loaded, conn=conn)

        self.assertFalse((loaded.get("flags") or {}).get("blocked"), loaded.get("errors"))
        self.assertFalse((result.get("flags") or {}).get("blocked"), result.get("errors"))
        self.assertEqual(result["asset_rule_source"]["collection_id"], collection_id)
        self.assertEqual(result["asset_rule_source"]["content_hash"], projection.content_hash)
        self.assertEqual(
            [finding["rule_id"] for finding in result.get("findings") or []],
            [f"v3a1_{DDI_ITEM_ID}_rule"],
        )


if __name__ == "__main__":
    unittest.main()
