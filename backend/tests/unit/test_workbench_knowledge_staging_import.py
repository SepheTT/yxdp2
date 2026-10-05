from __future__ import annotations

import json
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app.core.database import fetch_one, get_conn
from app.services.knowledge_item_service import (
    compute_workbench_source_manifest_id,
    import_workbench_run_to_knowledge_staging,
    load_collection_capsules,
    load_collection_items,
)
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


ROOT = Path(__file__).resolve().parents[3]
PPI_RUN_DIR = ROOT / "tasks" / "document-distillation-distillation0-real-run-local-only"
ANTI_SEIZURE_RUN_DIR = ROOT / "tasks" / "document-distillation-distillation0-anti-seizure-adr-real-run-local-only"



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

class WorkbenchKnowledgeStagingImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        set_up_temp_pg_schema(cls, prefix="test_workbench_staging")

    @classmethod
    def tearDownClass(cls) -> None:
        tear_down_temp_pg_schema(cls)

    def tearDown(self) -> None:
        with get_conn() as conn:
            conn.execute("DELETE FROM knowledge_items")
            conn.execute("DELETE FROM evidence_capsules")
            conn.execute("DELETE FROM knowledge_item_collections")
            conn.commit()

    def test_imports_non_ppi_workbench_run_to_pending_support_only_staging(self) -> None:
        collection_id = f"workbench-v3b1b-{uuid.uuid4().hex}"
        with get_conn() as conn:
            before_rules = fetch_one(conn, "SELECT count(*) AS count FROM rule_assets")["count"]
            before_rule_collections = fetch_one(conn, "SELECT count(*) AS count FROM rule_collections")["count"]
            report = import_workbench_run_to_knowledge_staging(
                conn,
                ANTI_SEIZURE_RUN_DIR,
                collection_id=collection_id,
            )
            conn.commit()

        self.assertEqual(report["canonical_item_count"], 10)
        self.assertEqual(report["importable_item_count"], 10)
        self.assertEqual(report["source_doc_type"], "guideline")
        self.assertEqual(report["workbench_source_doc_type"], "guideline")
        self.assertEqual(report["items_by_execution_class"], {"support_only": 10})
        self.assertEqual(report["items_by_review_status"], {"pending": 10})
        self.assertEqual(report["rule_assets_inserted"], 0)
        self.assertEqual(report["rule_collections_inserted"], 0)

        with get_conn() as conn:
            collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id = %s", (collection_id,))
            items = load_collection_items(conn, collection_id)
            capsules = load_collection_capsules(conn, collection_id)
            after_rules = fetch_one(conn, "SELECT count(*) AS count FROM rule_assets")["count"]
            after_rule_collections = fetch_one(conn, "SELECT count(*) AS count FROM rule_collections")["count"]

        self.assertEqual(collection["status"], "in_review")
        self.assertEqual(collection["domain"], "clinical")
        self.assertEqual(collection["knowledge_scope"], "document_distillation")
        source_summary = json.loads(collection["source_summary_json"])
        self.assertEqual(source_summary["source_doc_type"], "guideline")
        self.assertEqual(source_summary["source_doc_type_db"], "guideline")
        self.assertTrue(source_summary["go_qualified"])
        self.assertEqual(source_summary["cross_document_generality"], False)
        self.assertEqual(source_summary["raw_pdf_ingestion_proven"], False)

        self.assertEqual(len(items), 10)
        self.assertEqual(len(capsules), 10)
        self.assertEqual({item["review_status"] for item in items}, {"pending"})
        self.assertEqual({item["max_execution_class"] for item in items}, {"support_only"})
        self.assertEqual({capsule["review_status"] for capsule in capsules}, {"pending"})
        self.assertEqual({capsule["extraction_status"] for capsule in capsules}, {"ok"})
        self.assertEqual(after_rules, before_rules)
        self.assertEqual(after_rule_collections, before_rule_collections)
        self.assertIn("recommendation", {item["item_type"] for item in items})
        self.assertIn("other", {item["item_type"] for item in items})
        for item in items:
            self.assertEqual(json.loads(item["runtime_projection_json"]), {})
            self.assertEqual(json.loads(item["capability_match_json"]), {})
            self.assertTrue(item["review_decision_json"])
            payload = json.loads(item["normalized_payload_json"])
            self.assertIn("workbench_item_type", payload["_workbench"])

    def test_imports_ppi_with_source_doc_type_and_item_type_mapping(self) -> None:
        collection_id = f"workbench-v3b1b-{uuid.uuid4().hex}"
        with get_conn() as conn:
            report = import_workbench_run_to_knowledge_staging(conn, PPI_RUN_DIR, collection_id=collection_id)
            conn.commit()

        self.assertEqual(report["workbench_source_doc_type"], "expert_consensus")
        self.assertEqual(report["source_doc_type"], "review_consensus")
        with get_conn() as conn:
            items = load_collection_items(conn, collection_id)
            collection = fetch_one(conn, "SELECT source_summary_json FROM knowledge_item_collections WHERE collection_id = %s", (collection_id,))

        source_summary = json.loads(collection["source_summary_json"])
        self.assertEqual(source_summary["source_doc_type"], "expert_consensus")
        self.assertEqual(source_summary["source_doc_type_db"], "review_consensus")
        item_types = {item["item_type"] for item in items}
        self.assertIn("admin", item_types)
        self.assertIn("conditional_indication", item_types)
        self.assertNotIn("administration", item_types)
        self.assertNotIn("contraindication", item_types)

    def test_source_manifest_id_formula_uses_workbench_provenance(self) -> None:
        collection_id = f"workbench-v3b1b-{uuid.uuid4().hex}"
        manifest = _json(ANTI_SEIZURE_RUN_DIR / "source_manifest.json")
        receipt = _json(ANTI_SEIZURE_RUN_DIR / "raw_model_outputs" / f"{manifest['source_id']}.receipt.json")
        expected = compute_workbench_source_manifest_id(
            source_authority=manifest["source_authority"],
            source_packet_hash=manifest["source_packet_hash"],
            prompt_hash=manifest["prompt_hash"],
            raw_output_hash=receipt["raw_output_hash"],
            source_doc_type_db="guideline",
        )
        with get_conn() as conn:
            report = import_workbench_run_to_knowledge_staging(conn, ANTI_SEIZURE_RUN_DIR, collection_id=collection_id)
            conn.commit()

        self.assertEqual(report["source_manifest_id"], expected)

    def test_dry_run_rolls_back_without_rows(self) -> None:
        with get_conn() as conn:
            report = import_workbench_run_to_knowledge_staging(conn, ANTI_SEIZURE_RUN_DIR, dry_run=True)
            before_commit_items = fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"]
            conn.commit()

        self.assertFalse(report["writes_db"])
        self.assertEqual(before_commit_items, 0)

    def test_not_go_qualified_workbench_pack_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(ANTI_SEIZURE_RUN_DIR, copied)
            routes_path = copied / "usage_routing_report.json"
            routes = _json(routes_path)
            routes["routes"][0]["hard_finding_allowed"] = True
            routes_path.write_text(json.dumps(routes, ensure_ascii=False, indent=2), encoding="utf-8")
            with get_conn() as conn:
                with self.assertRaisesRegex(ValueError, "workbench_pack_not_go_qualified"):
                    import_workbench_run_to_knowledge_staging(conn, copied)
                conn.rollback()

        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"], 0)
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM evidence_capsules")["count"], 0)

    def test_receipt_hash_mismatch_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(ANTI_SEIZURE_RUN_DIR, copied)
            manifest = _json(copied / "source_manifest.json")
            receipt_path = copied / "raw_model_outputs" / f"{manifest['source_id']}.receipt.json"
            receipt = _json(receipt_path)
            receipt["raw_output_hash"] = "sha256:bad"
            receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
            with get_conn() as conn:
                with self.assertRaisesRegex(AssertionError, "raw_output_hash mismatch"):
                    import_workbench_run_to_knowledge_staging(conn, copied)
                conn.rollback()

        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"], 0)
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM evidence_capsules")["count"], 0)

    def test_same_session_review_fails_before_import_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(ANTI_SEIZURE_RUN_DIR, copied)
            manifest = _json(copied / "source_manifest.json")
            receipt = _json(copied / "raw_model_outputs" / f"{manifest['source_id']}.receipt.json")
            decisions_path = copied / "reviewer_decisions" / f"{manifest['source_id']}.reviewer_decisions.json"
            decisions = _json(decisions_path)
            decisions["reviewer_session_id"] = receipt["distiller_session_id"]
            decisions_path.write_text(json.dumps(decisions, ensure_ascii=False, indent=2), encoding="utf-8")

            with get_conn() as conn:
                with self.assertRaisesRegex(AssertionError, "reviewer session must differ"):
                    import_workbench_run_to_knowledge_staging(conn, copied)
                conn.rollback()

        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"], 0)
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM evidence_capsules")["count"], 0)

    def test_bad_item_quote_hash_fails_before_import_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(ANTI_SEIZURE_RUN_DIR, copied)
            items_path = copied / "knowledge_item_drafts.json"
            items = _json(items_path)
            items["items"][0]["source_refs"][0]["quote_hash"] = "sha256:bad"
            items_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")

            with get_conn() as conn:
                with self.assertRaisesRegex(AssertionError, "accepted item bad quote hash"):
                    import_workbench_run_to_knowledge_staging(conn, copied)
                conn.rollback()

        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"], 0)
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM evidence_capsules")["count"], 0)

    def test_tracked_local_only_artifacts_fail_before_import_rows(self) -> None:
        with get_conn() as conn:
            with patch(
                "app.services.knowledge_item_service._git_tracked_files_under",
                return_value=["tasks/document-distillation-distillation0-anti-seizure-adr-real-run-local-only/source_manifest.json"],
            ):
                with self.assertRaisesRegex(ValueError, "local_only_artifacts_tracked"):
                    import_workbench_run_to_knowledge_staging(conn, ANTI_SEIZURE_RUN_DIR)
                conn.rollback()

        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"], 0)
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM evidence_capsules")["count"], 0)

    def test_reimport_preserves_manual_review_status_and_is_idempotent(self) -> None:
        collection_id = f"workbench-v3b1b-{uuid.uuid4().hex}"
        with get_conn() as conn:
            first = import_workbench_run_to_knowledge_staging(conn, ANTI_SEIZURE_RUN_DIR, collection_id=collection_id)
            item_id = first["inserted_items"][0]
            conn.execute("UPDATE knowledge_items SET review_status = 'needs_revision' WHERE item_id = %s", (item_id,))
            second = import_workbench_run_to_knowledge_staging(conn, ANTI_SEIZURE_RUN_DIR, collection_id=collection_id)
            conn.commit()

        self.assertEqual(first["item_count"], second["item_count"])
        self.assertIn({"item_id": item_id, "review_status": "needs_revision"}, second["preserved_review_status"])
        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"], 10)
            item = fetch_one(conn, "SELECT review_status FROM knowledge_items WHERE item_id = %s", (item_id,))
        self.assertEqual(item["review_status"], "needs_revision")

    def test_same_collection_source_refs_hash_change_fails_closed(self) -> None:
        collection_id = f"workbench-v3b1b-{uuid.uuid4().hex}"
        with get_conn() as conn:
            first = import_workbench_run_to_knowledge_staging(conn, ANTI_SEIZURE_RUN_DIR, collection_id=collection_id)
            item_id = first["inserted_items"][0]
            conn.execute("UPDATE knowledge_items SET source_refs_hash = 'sha256:changed' WHERE item_id = %s", (item_id,))
            conn.commit()

        with get_conn() as conn:
            with self.assertRaisesRegex(ValueError, "source_refs_hash_changed_same_collection"):
                import_workbench_run_to_knowledge_staging(conn, ANTI_SEIZURE_RUN_DIR, collection_id=collection_id)
            conn.rollback()

    def test_rejected_workbench_decisions_are_skipped_not_imported_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(ANTI_SEIZURE_RUN_DIR, copied)
            manifest = _json(copied / "source_manifest.json")
            decisions_path = copied / "reviewer_decisions" / f"{manifest['source_id']}.reviewer_decisions.json"
            decisions = _json(decisions_path)
            rejected_item_id = decisions["decisions"][0]["item_id"]
            decisions["decisions"][0]["action"] = "reject"
            decisions["decisions"][0]["evidence_support"] = "wrong"
            decisions_path.write_text(json.dumps(decisions, ensure_ascii=False, indent=2), encoding="utf-8")

            collection_id = f"workbench-v3b1b-{uuid.uuid4().hex}"
            with get_conn() as conn:
                report = import_workbench_run_to_knowledge_staging(conn, copied, collection_id=collection_id)
                conn.commit()

        self.assertEqual(report["skipped_workbench_rejected_count"], 1)
        self.assertEqual(report["item_count"], 9)
        with get_conn() as conn:
            items = load_collection_items(conn, collection_id)
        workbench_ids = [
            json.loads(item["normalized_payload_json"])["_workbench"]["workbench_item_id"]
            for item in items
        ]
        self.assertNotIn(rejected_item_id, workbench_ids)

    def test_merge_workbench_decisions_are_skipped_not_imported_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            copied = Path(tmpdir) / "run"
            shutil.copytree(ANTI_SEIZURE_RUN_DIR, copied)
            manifest = _json(copied / "source_manifest.json")
            decisions_path = copied / "reviewer_decisions" / f"{manifest['source_id']}.reviewer_decisions.json"
            decisions = _json(decisions_path)
            merged_item_id = decisions["decisions"][0]["item_id"]
            decisions["decisions"][0]["action"] = "merge"
            decisions_path.write_text(json.dumps(decisions, ensure_ascii=False, indent=2), encoding="utf-8")

            collection_id = f"workbench-v3b1b-{uuid.uuid4().hex}"
            with get_conn() as conn:
                report = import_workbench_run_to_knowledge_staging(conn, copied, collection_id=collection_id)
                conn.commit()

        self.assertEqual(report["skipped_workbench_merge_count"], 1)
        self.assertEqual(report["item_count"], 9)
        with get_conn() as conn:
            items = load_collection_items(conn, collection_id)
        workbench_ids = [
            json.loads(item["normalized_payload_json"])["_workbench"]["workbench_item_id"]
            for item in items
        ]
        self.assertNotIn(merged_item_id, workbench_ids)


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
