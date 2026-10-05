from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
import uuid
from pathlib import Path

from app.core.database import fetch_one, get_conn
from app.services.knowledge_item_service import (
    apply_knowledge_item_review_decisions,
    build_approved_source_grounding_candidates,
    canonical_hash,
    dumps_json,
    export_knowledge_item_reviewer_pack,
    import_workbench_run_to_knowledge_staging,
    load_collection_items,
)
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


ROOT = Path(__file__).resolve().parents[3]
ANTI_SEIZURE_RUN_DIR = ROOT / "tasks" / "document-distillation-distillation0-anti-seizure-adr-real-run-local-only"
QUERY_SCRIPT = ROOT / "scripts" / "query_approved_knowledge_source_grounding.py"



_fixture_root = None

def setUpModule():
    global _fixture_root, PPI_RUN_DIR, ANTI_SEIZURE_RUN_DIR
    from tests.support.workbench_fixture import build_run
    _fixture_root = tempfile.TemporaryDirectory(prefix="testdebt-workbench-")
    root = Path(_fixture_root.name)
    PPI_RUN_DIR = build_run(root / "ppi", doc_type="expert_consensus")
    ANTI_SEIZURE_RUN_DIR = build_run(root / "guideline", doc_type="guideline")

def tearDownModule():
    if _fixture_root is not None:
        _fixture_root.cleanup()

class ApprovedSourceGroundingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        set_up_temp_pg_schema(cls, prefix="test_approved_source_grounding")

    @classmethod
    def tearDownClass(cls) -> None:
        tear_down_temp_pg_schema(cls)

    def tearDown(self) -> None:
        with get_conn() as conn:
            conn.execute("DELETE FROM knowledge_items")
            conn.execute("DELETE FROM evidence_capsules")
            conn.execute("DELETE FROM knowledge_item_collections")
            conn.commit()

    def test_only_approved_support_items_are_consumable(self) -> None:
        collection_id, approved_ids = _import_and_approve(approve_count=3)
        with get_conn() as conn:
            results = build_approved_source_grounding_candidates(conn, collection_id, query="", limit=10)

        self.assertEqual({item["item_id"] for item in results}, set(approved_ids))
        self.assertTrue(results)
        for result in results:
            self.assertEqual(result["review_status"], "approved")
            self.assertEqual(result["max_execution_class"], "support_only")
            self.assertFalse(result["can_emit_hard_finding"])
            self.assertEqual(result["consumer_surface"], "source_grounding")
            self.assertTrue(result["source_refs"])

    def test_rejected_or_needs_revision_items_are_not_consumable(self) -> None:
        collection_id, approved_ids = _import_and_approve(approve_count=1)
        item_id = approved_ids[0]
        with get_conn() as conn:
            conn.execute("UPDATE knowledge_items SET review_status = 'needs_revision' WHERE item_id = %s", (item_id,))
            self.assertEqual(build_approved_source_grounding_candidates(conn, collection_id), [])
            conn.execute("UPDATE knowledge_items SET review_status = 'rejected' WHERE item_id = %s", (item_id,))
            self.assertEqual(build_approved_source_grounding_candidates(conn, collection_id), [])

    def test_collection_stale_or_archived_is_not_consumable(self) -> None:
        collection_id, _approved_ids = _import_and_approve(approve_count=1)
        with get_conn() as conn:
            conn.execute("UPDATE knowledge_item_collections SET stale = true WHERE collection_id = %s", (collection_id,))
            self.assertEqual(build_approved_source_grounding_candidates(conn, collection_id), [])
            conn.execute(
                "UPDATE knowledge_item_collections SET stale = false, status = 'archived' WHERE collection_id = %s",
                (collection_id,),
            )
            self.assertEqual(build_approved_source_grounding_candidates(conn, collection_id), [])

    def test_stale_or_source_ref_hash_changed_item_is_not_consumable(self) -> None:
        collection_id, approved_ids = _import_and_approve(approve_count=1)
        item_id = approved_ids[0]
        with get_conn() as conn:
            conn.execute("UPDATE knowledge_items SET stale = true WHERE item_id = %s", (item_id,))
            self.assertEqual(build_approved_source_grounding_candidates(conn, collection_id), [])
            conn.execute(
                "UPDATE knowledge_items SET stale = false, source_refs_hash = 'sha256:changed' WHERE item_id = %s",
                (item_id,),
            )
            self.assertEqual(build_approved_source_grounding_candidates(conn, collection_id), [])

    def test_non_approved_or_bad_quote_capsule_is_not_consumable(self) -> None:
        collection_id, approved_ids = _import_and_approve(approve_count=1)
        item_id = approved_ids[0]
        with get_conn() as conn:
            item = fetch_one(conn, "SELECT evidence_capsule_ids_json FROM knowledge_items WHERE item_id = %s", (item_id,))
            capsule_id = json.loads(item["evidence_capsule_ids_json"])[0]
            conn.execute("UPDATE evidence_capsules SET review_status = 'pending' WHERE capsule_id = %s", (capsule_id,))
            self.assertEqual(build_approved_source_grounding_candidates(conn, collection_id), [])
            conn.execute(
                "UPDATE evidence_capsules SET review_status = 'approved', quote_hash = 'sha256:bad' WHERE capsule_id = %s",
                (capsule_id,),
            )
            self.assertEqual(build_approved_source_grounding_candidates(conn, collection_id), [])

    def test_source_refs_must_be_backed_by_referenced_capsules(self) -> None:
        collection_id, approved_ids = _import_and_approve(approve_count=1)
        item_id = approved_ids[0]
        with get_conn() as conn:
            item = fetch_one(conn, "SELECT source_refs_json FROM knowledge_items WHERE item_id = %s", (item_id,))
            source_refs = json.loads(item["source_refs_json"])
            source_refs[0]["source_chunk_id"] = "not-backed-by-capsule"
            conn.execute(
                "UPDATE knowledge_items SET source_refs_json = %s, source_refs_hash = %s WHERE item_id = %s",
                (dumps_json(source_refs), canonical_hash(source_refs), item_id),
            )
            self.assertEqual(build_approved_source_grounding_candidates(conn, collection_id), [])

    def test_runtime_projection_hard_finding_flag_blocks_consumption(self) -> None:
        collection_id, approved_ids = _import_and_approve(approve_count=1)
        item_id = approved_ids[0]
        with get_conn() as conn:
            conn.execute(
                "UPDATE knowledge_items SET runtime_projection_json = %s WHERE item_id = %s",
                (dumps_json({"can_emit_hard_finding": True}), item_id),
            )
            self.assertEqual(build_approved_source_grounding_candidates(conn, collection_id), [])

    def test_query_script_is_read_only_and_redacted(self) -> None:
        collection_id, _approved_ids = _import_and_approve(approve_count=2)
        source = QUERY_SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("INSERT", source)
        self.assertNotIn("UPDATE", source)
        self.assertNotIn("DELETE", source)
        self.assertNotIn("DDL", source)

        module = _load_query_script_module()
        report = module.build_report(collection_id, "", 5)
        encoded = json.dumps(report, ensure_ascii=False)
        self.assertFalse(report["writes_db"])
        self.assertEqual(report["hard_findings_emitted"], 0)
        self.assertEqual(report["rule_assets_written"], 0)
        self.assertEqual(report["rule_collections_written"], 0)
        self.assertNotIn("quote_text", encoded)
        self.assertNotIn("quote_excerpt", encoded)
        self.assertNotIn("claim_text", encoded)
        self.assertNotIn("claim_excerpt", encoded)
        self.assertNotIn("妊娠期血药浓度监测", encoded)
        for result in report["results"]:
            self.assertIn("claim_hash", result)
            self.assertNotIn("claim_excerpt", result)
            for ref in result["source_refs"]:
                self.assertIn("quote_hash", ref)
                self.assertNotIn("quote_excerpt", ref)
                self.assertIn("section_hash", ref)
                self.assertNotIn("section", ref)


def _import_and_approve(*, approve_count: int) -> tuple[str, list[str]]:
    collection_id = f"workbench-v3b1c-{uuid.uuid4().hex}"
    with get_conn() as conn:
        import_workbench_run_to_knowledge_staging(conn, ANTI_SEIZURE_RUN_DIR, collection_id=collection_id)
        pack = export_knowledge_item_reviewer_pack(conn, collection_id)
        items = load_collection_items(conn, collection_id)
        accepted_items = [
            item
            for item in items
            if json.loads(item["review_decision_json"]).get("action") == "accept"
        ][:approve_count]
        decisions = [
            {
                "item_id": item["item_id"],
                "decision": "approved",
                "expected_item_hash": item["item_hash"],
                "expected_source_refs_hash": item["source_refs_hash"],
                "review_note": "v3b-1c source-grounding approval test",
            }
            for item in accepted_items
        ]
        apply_report = apply_knowledge_item_review_decisions(
            conn,
            {
                "collection_id": collection_id,
                "source_manifest_id": pack["collection"]["source_manifest_id"],
                "reviewer_user_id": "codex-v3b1c-test",
                "decisions": decisions,
            },
            dry_run=False,
        )
        conn.commit()
    if apply_report["blocked_count"]:
        raise AssertionError(f"unexpected blocked review decisions: {apply_report['blocked']}")
    return collection_id, [item["item_id"] for item in accepted_items]


def _load_query_script_module():
    spec = importlib.util.spec_from_file_location("query_approved_knowledge_source_grounding", QUERY_SCRIPT)
    if spec is None or spec.loader is None:
        raise AssertionError("query script could not be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    unittest.main()
