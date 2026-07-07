from __future__ import annotations

import unittest
import uuid
from pathlib import Path

from app.core.database import fetch_one, get_conn
from app.services.knowledge_item_service import (
    apply_knowledge_item_review_decisions,
    build_evidence_repair_pack,
    export_knowledge_item_reviewer_pack,
    import_clinical_dictionary_source_to_knowledge_staging,
    load_capsules_for_item,
    load_collection_items,
    render_evidence_repair_pack_markdown,
    render_reviewer_pack_markdown,
)
from app.services.knowledge_item_source_adapters import adapt_clinical_dictionaries_json_dir
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


ROOT = Path(__file__).resolve().parents[3]
CLINICAL_DICT_DIR = ROOT / "backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries"
NORMALIZATION_MAP = ROOT / "tasks/knowledge-asset-v3a1b-normalization-map-2026-07-07.json"


class KnowledgeItemReviewServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        set_up_temp_pg_schema(cls, prefix="test_knowledge_item_review")

    @classmethod
    def tearDownClass(cls) -> None:
        tear_down_temp_pg_schema(cls)

    def tearDown(self) -> None:
        with get_conn() as conn:
            conn.execute("DELETE FROM knowledge_items")
            conn.execute("DELETE FROM evidence_capsules")
            conn.execute("DELETE FROM knowledge_item_collections")
            conn.commit()

    def test_export_reviewer_pack_contains_review_and_drift_fields(self) -> None:
        collection_id = self._seed_collection()
        with get_conn() as conn:
            pack = export_knowledge_item_reviewer_pack(conn, collection_id)
        self.assertEqual(pack["collection"]["item_count"], 95)
        self.assertEqual(pack["collection"]["capsule_count"], 269)
        self.assertEqual(pack["collection"]["items_by_review_status"], {"pending": 95})
        self.assertIn("candidate_rule_review", pack["grouped_item_counts"])
        item = pack["items"][0]
        self.assertIn("normalization_status", item)
        self.assertIn("unresolved_terms", item)
        self.assertIn("item_hash", item["drift_guard"])
        self.assertIn("source_refs_hash", item["drift_guard"])
        self.assertTrue(item["source_refs"])
        self.assertTrue(item["capsules"])
        markdown = render_reviewer_pack_markdown(pack)
        self.assertIn("Support-only approval does not require normalization", markdown)

    def test_apply_approved_decision_updates_pending_capsules_and_item(self) -> None:
        collection_id = self._seed_collection()
        with get_conn() as conn:
            before_rules = fetch_one(conn, "SELECT count(*) AS count FROM rule_assets")["count"]
            before_rule_collections = fetch_one(conn, "SELECT count(*) AS count FROM rule_collections")["count"]
            pack = export_knowledge_item_reviewer_pack(conn, collection_id)
            item = pack["items"][0]
            report = apply_knowledge_item_review_decisions(
                conn,
                self._decision_pack(pack, item, "approved"),
                dry_run=False,
            )
            conn.commit()

        self.assertEqual(report["applied_count"], 1)
        self.assertEqual(report["blocked_count"], 0)
        with get_conn() as conn:
            row = fetch_one(
                conn,
                "SELECT review_status, reviewer_user_id, max_execution_class FROM knowledge_items WHERE item_id = %s",
                (item["item_id"],),
            )
            capsule_rows = conn.execute(
                "SELECT review_status, reviewer_user_id FROM evidence_capsules WHERE capsule_id = ANY(%s)",
                ([capsule["capsule_id"] for capsule in item["capsules"]],),
            ).fetchall()
            after_rules = fetch_one(conn, "SELECT count(*) AS count FROM rule_assets")["count"]
            after_rule_collections = fetch_one(conn, "SELECT count(*) AS count FROM rule_collections")["count"]
        self.assertEqual(row["review_status"], "approved")
        self.assertEqual(row["reviewer_user_id"], "reviewer-a")
        self.assertEqual(row["max_execution_class"], "support_only")
        self.assertEqual({capsule["review_status"] for capsule in capsule_rows}, {"approved"})
        self.assertEqual({capsule["reviewer_user_id"] for capsule in capsule_rows}, {"reviewer-a"})
        self.assertEqual(after_rules, before_rules)
        self.assertEqual(after_rule_collections, before_rule_collections)

    def test_apply_approved_decision_blocks_rejected_capsule_without_overwrite(self) -> None:
        collection_id = self._seed_collection()
        with get_conn() as conn:
            pack = export_knowledge_item_reviewer_pack(conn, collection_id)
            item = pack["items"][0]
            rejected_capsule_id = item["capsules"][0]["capsule_id"]
            conn.execute(
                "UPDATE evidence_capsules SET review_status = 'rejected' WHERE capsule_id = %s",
                (rejected_capsule_id,),
            )
            report = apply_knowledge_item_review_decisions(
                conn,
                self._decision_pack(pack, item, "approved"),
                dry_run=False,
            )
            conn.commit()

        self.assertEqual(report["applied_count"], 0)
        self.assertEqual(report["blocked_count"], 1)
        self.assertIn("capsule_status_blocks_item", report["blocked"][0]["reason"])
        with get_conn() as conn:
            item_row = fetch_one(conn, "SELECT review_status FROM knowledge_items WHERE item_id = %s", (item["item_id"],))
            capsule = fetch_one(
                conn,
                "SELECT review_status FROM evidence_capsules WHERE capsule_id = %s",
                (rejected_capsule_id,),
            )
        self.assertEqual(item_row["review_status"], "pending")
        self.assertEqual(capsule["review_status"], "rejected")

    def test_apply_rejected_decision_does_not_require_capsules_approved(self) -> None:
        collection_id = self._seed_collection()
        with get_conn() as conn:
            pack = export_knowledge_item_reviewer_pack(conn, collection_id)
            item = pack["items"][0]
            report = apply_knowledge_item_review_decisions(
                conn,
                self._decision_pack(pack, item, "needs_revision"),
                dry_run=False,
            )
            conn.commit()

        self.assertEqual(report["applied_count"], 1)
        with get_conn() as conn:
            item_row = fetch_one(conn, "SELECT review_status FROM knowledge_items WHERE item_id = %s", (item["item_id"],))
            capsule_rows = conn.execute(
                "SELECT review_status FROM evidence_capsules WHERE capsule_id = ANY(%s)",
                ([capsule["capsule_id"] for capsule in item["capsules"]],),
            ).fetchall()
        self.assertEqual(item_row["review_status"], "needs_revision")
        self.assertEqual({capsule["review_status"] for capsule in capsule_rows}, {"pending"})

    def test_review_dry_run_and_drift_guards_write_nothing(self) -> None:
        collection_id = self._seed_collection()
        with get_conn() as conn:
            pack = export_knowledge_item_reviewer_pack(conn, collection_id)
            item = pack["items"][0]
            dry_run = apply_knowledge_item_review_decisions(
                conn,
                self._decision_pack(pack, item, "approved"),
                dry_run=True,
            )
            conn.rollback()

        self.assertEqual(dry_run["would_apply_count"], 1)
        with get_conn() as conn:
            row = fetch_one(conn, "SELECT review_status FROM knowledge_items WHERE item_id = %s", (item["item_id"],))
        self.assertEqual(row["review_status"], "pending")

        with get_conn() as conn:
            stale_pack = export_knowledge_item_reviewer_pack(conn, collection_id)
            stale_item = stale_pack["items"][0]
            conn.execute("UPDATE knowledge_items SET stale = TRUE WHERE item_id = %s", (stale_item["item_id"],))
            stale_report = apply_knowledge_item_review_decisions(
                conn,
                self._decision_pack(stale_pack, stale_item, "approved"),
                dry_run=False,
            )
            conn.rollback()
        self.assertEqual(stale_report["blocked"][0]["reason"], "item_stale")

        with get_conn() as conn:
            hash_pack = export_knowledge_item_reviewer_pack(conn, collection_id)
            hash_item = hash_pack["items"][0]
            decision_pack = self._decision_pack(hash_pack, hash_item, "approved")
            decision_pack["decisions"][0]["expected_source_refs_hash"] = "sha256:not-current"
            hash_report = apply_knowledge_item_review_decisions(conn, decision_pack, dry_run=False)
            conn.rollback()
        self.assertEqual(hash_report["blocked"][0]["reason"], "source_refs_hash_mismatch")

    def test_evidence_repair_pack_groups_unimportable_records_and_keeps_raw_payload(self) -> None:
        with get_conn() as conn:
            report = import_clinical_dictionary_source_to_knowledge_staging(
                conn,
                CLINICAL_DICT_DIR,
                NORMALIZATION_MAP,
                collection_id=f"knowledge-v3a1b1-{uuid.uuid4().hex}",
                dry_run=True,
            )
            conn.rollback()
        adapter_result = adapt_clinical_dictionaries_json_dir(CLINICAL_DICT_DIR)
        repair_pack = build_evidence_repair_pack(
            report["unimportable_records"],
            canonical_records=adapter_result["canonical_records"],
        )
        self.assertEqual(repair_pack["record_count"], 91)
        self.assertEqual(repair_pack["items_by_type"]["definition"], 80)
        self.assertEqual(repair_pack["items_by_type"]["dose"], 7)
        self.assertEqual(repair_pack["items_by_type"]["conditional_indication"], 4)
        self.assertTrue(all(item["raw_payload_available"] for item in repair_pack["items"]))
        higher = [item for item in repair_pack["items"] if item["priority"] == "higher"]
        self.assertEqual(len(higher), 11)
        markdown = render_evidence_repair_pack_markdown(repair_pack)
        self.assertIn("Knowledge Asset v3a-1b2 Evidence Repair Pack", markdown)

    def _seed_collection(self) -> str:
        collection_id = f"knowledge-v3a1b1-{uuid.uuid4().hex}"
        with get_conn() as conn:
            import_clinical_dictionary_source_to_knowledge_staging(
                conn,
                CLINICAL_DICT_DIR,
                NORMALIZATION_MAP,
                collection_id=collection_id,
            )
            conn.commit()
        return collection_id

    def _decision_pack(self, pack: dict, item: dict, decision: str) -> dict:
        return {
            "collection_id": pack["collection"]["collection_id"],
            "source_manifest_id": pack["collection"]["source_manifest_id"],
            "reviewer_user_id": "reviewer-a",
            "decisions": [
                {
                    "item_id": item["item_id"],
                    "expected_item_hash": item["drift_guard"]["item_hash"],
                    "expected_source_refs_hash": item["drift_guard"]["source_refs_hash"],
                    "decision": decision,
                    "review_note": f"{decision} in test",
                }
            ],
        }


if __name__ == "__main__":
    unittest.main()
