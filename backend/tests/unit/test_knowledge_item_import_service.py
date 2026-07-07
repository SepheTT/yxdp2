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
    dry_run_497_source,
    import_clinical_dictionary_source_to_knowledge_staging,
    import_v3a0_fixtures_to_db,
    load_collection_capsules,
    load_collection_items,
    source_ref_provenance_complete,
    source_ref_complete,
)
from app.skills_runtime.structured_asset_provenance import quote_hash
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = ROOT / "tasks" / "knowledge-asset-v3a0-fixtures"
CLINICAL_DICT_DIR = ROOT / "backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries"
NORMALIZATION_MAP = ROOT / "tasks/knowledge-asset-v3a1b-normalization-map-2026-07-07.json"


class KnowledgeItemImportServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        set_up_temp_pg_schema(cls, prefix="test_knowledge_item_import")

    @classmethod
    def tearDownClass(cls) -> None:
        tear_down_temp_pg_schema(cls)

    def tearDown(self) -> None:
        with get_conn() as conn:
            conn.execute("DELETE FROM knowledge_items")
            conn.execute("DELETE FROM evidence_capsules")
            conn.execute("DELETE FROM knowledge_item_collections")
            conn.commit()

    def test_imports_v3a0_fixtures_into_knowledge_tables(self) -> None:
        collection_id = f"knowledge-import-{uuid.uuid4().hex}"
        with get_conn() as conn:
            result = import_v3a0_fixtures_to_db(conn, FIXTURE_DIR, collection_id=collection_id)
            conn.commit()

        self.assertEqual(result.item_count, 4)
        self.assertEqual(result.capsule_count, 4)
        self.assertTrue(result.content_hash.startswith("sha256:"))
        with get_conn() as conn:
            collection = fetch_one(
                conn,
                "SELECT status, content_hash, stale FROM knowledge_item_collections WHERE collection_id = %s",
                (collection_id,),
            )
            items = load_collection_items(conn, collection_id)
            capsules = load_collection_capsules(conn, collection_id)

        self.assertEqual(collection["status"], "signed")
        self.assertEqual(collection["content_hash"], result.content_hash)
        self.assertFalse(collection["stale"])
        self.assertEqual(len(items), 4)
        self.assertEqual(len(capsules), 4)
        self.assertEqual({item["review_status"] for item in items}, {"approved"})
        self.assertEqual({capsule["review_status"] for capsule in capsules}, {"approved"})
        for item in items:
            self.assertTrue(str(item["item_hash"]).startswith("sha256:"))
            self.assertTrue(str(item["source_refs_hash"]).startswith("sha256:"))

    def test_import_derives_complete_source_refs_from_capsules(self) -> None:
        collection_id = f"knowledge-import-{uuid.uuid4().hex}"
        with get_conn() as conn:
            import_v3a0_fixtures_to_db(conn, FIXTURE_DIR, collection_id=collection_id)
            items = load_collection_items(conn, collection_id)
            conn.commit()

        for item in items:
            refs = __import__("json").loads(item["source_refs_json"])
            self.assertTrue(refs)
            self.assertTrue(all(source_ref_complete(ref) for ref in refs))

    def test_497_dry_run_never_writes_knowledge_or_rule_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            markdown_source = Path(tmpdir) / "distilled-content.md"
            markdown_source.write_text("# distilled attempt\n\nnot a confirmed source schema\n", encoding="utf-8")

            with get_conn() as conn:
                before_items = fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"]
                before_rules = fetch_one(conn, "SELECT count(*) AS count FROM rule_assets")["count"]
                dry_run = dry_run_497_source(markdown_source)
                after_items = fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"]
                after_rules = fetch_one(conn, "SELECT count(*) AS count FROM rule_assets")["count"]

        self.assertEqual(dry_run["writes_db"], False)
        self.assertEqual(dry_run["status"], "source_schema_not_confirmed")
        self.assertEqual(after_items, before_items)
        self.assertEqual(after_rules, before_rules)

    def test_import_rejects_bad_quote_hash_before_item_insert(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            shutil.copyfile(FIXTURE_DIR / "source_docs.json", tmp_path / "source_docs.json")
            items = json.loads((FIXTURE_DIR / "knowledge_items.json").read_text(encoding="utf-8"))
            items[0]["source_refs"][0]["quote_hash"] = "sha256:bad"
            (tmp_path / "knowledge_items.json").write_text(
                json.dumps(items, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            with get_conn() as conn:
                with self.assertRaisesRegex(ValueError, "source_refs_incomplete"):
                    import_v3a0_fixtures_to_db(
                        conn,
                        tmp_path,
                        collection_id=f"knowledge-import-bad-hash-{uuid.uuid4().hex}",
                    )
                conn.rollback()

            with get_conn() as conn:
                self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"], 0)

    def test_import_clinical_dictionary_source_to_pending_staging(self) -> None:
        collection_id = f"knowledge-v3a1b1-{uuid.uuid4().hex}"
        with get_conn() as conn:
            before_rules = fetch_one(conn, "SELECT count(*) AS count FROM rule_assets")["count"]
            before_rule_collections = fetch_one(conn, "SELECT count(*) AS count FROM rule_collections")["count"]
            report = import_clinical_dictionary_source_to_knowledge_staging(
                conn,
                CLINICAL_DICT_DIR,
                NORMALIZATION_MAP,
                collection_id=collection_id,
            )
            conn.commit()

        self.assertEqual(report["canonical_record_count"], 186)
        self.assertEqual(report["importable_record_count"], 95)
        self.assertEqual(report["skipped_unimportable_count"], 91)
        self.assertEqual(report["item_count"], 95)
        self.assertEqual(report["capsule_count"], 269)
        self.assertEqual(report["rule_assets_inserted"], 0)
        self.assertEqual(report["rule_collections_inserted"], 0)
        self.assertTrue(report["content_hash"].startswith("sha256:"))
        self.assertEqual(
            report["source_manifest"]["stable_identity_scheme_version"],
            "stable_item_key_v1_source_authority_record_type_nfkc",
        )

        with get_conn() as conn:
            collection = fetch_one(
                conn,
                "SELECT status, knowledge_scope, source_summary_json, content_hash FROM knowledge_item_collections WHERE collection_id = %s",
                (collection_id,),
            )
            items = load_collection_items(conn, collection_id)
            capsules = load_collection_capsules(conn, collection_id)
            after_rules = fetch_one(conn, "SELECT count(*) AS count FROM rule_assets")["count"]
            after_rule_collections = fetch_one(conn, "SELECT count(*) AS count FROM rule_collections")["count"]

        self.assertEqual(collection["status"], "in_review")
        self.assertEqual(collection["knowledge_scope"], "ppi_medication_review")
        self.assertEqual(collection["content_hash"], report["content_hash"])
        summary = json.loads(collection["source_summary_json"])
        self.assertEqual(summary["imported_item_count"], 95)
        self.assertEqual(summary["skipped_unimportable_count"], 91)
        self.assertEqual({item["review_status"] for item in items}, {"pending"})
        self.assertEqual({item["max_execution_class"] for item in items}, {"support_only"})
        self.assertNotIn("executable", {item["max_execution_class"] for item in items})
        self.assertEqual({capsule["review_status"] for capsule in capsules}, {"pending"})
        self.assertEqual({capsule["extraction_status"] for capsule in capsules}, {"ok"})
        self.assertEqual(after_rules, before_rules)
        self.assertEqual(after_rule_collections, before_rule_collections)
        self.assertTrue(all(capsule["owner_type"] for capsule in capsules))
        self.assertTrue(all(capsule["owner_id"] for capsule in capsules))
        self.assertTrue(all(capsule["paragraph_id"] for capsule in capsules))
        self.assertTrue(all(capsule["source_type"] for capsule in capsules))
        refs = json.loads(items[0]["source_refs_json"])
        self.assertTrue(refs)
        self.assertTrue(all(source_ref_provenance_complete(ref) for ref in refs))

    def test_clinical_dictionary_import_manifest_mismatch_writes_nothing(self) -> None:
        collection_id = f"knowledge-v3a1b1-{uuid.uuid4().hex}"
        with get_conn() as conn:
            before_items = fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"]
            with self.assertRaisesRegex(ValueError, "source_manifest_mismatch"):
                import_clinical_dictionary_source_to_knowledge_staging(
                    conn,
                    CLINICAL_DICT_DIR,
                    NORMALIZATION_MAP,
                    collection_id=collection_id,
                    expected_source_manifest_id="sha256:not-the-current-manifest",
                )
            conn.rollback()

        with get_conn() as conn:
            after_items = fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"]
            collection = fetch_one(
                conn,
                "SELECT collection_id FROM knowledge_item_collections WHERE collection_id = %s",
                (collection_id,),
            )
        self.assertEqual(after_items, before_items)
        self.assertIsNone(collection)

    def test_clinical_dictionary_import_skips_records_with_incomplete_provenance(self) -> None:
        adapter_result = _single_record_adapter_result()
        adapter_result["canonical_records"][0]["source_refs"][0]["source_type"] = ""
        with patch(
            "app.services.knowledge_item_service.adapt_clinical_dictionaries_json_dir",
            return_value=adapter_result,
        ):
            with get_conn() as conn:
                report = import_clinical_dictionary_source_to_knowledge_staging(
                    conn,
                    CLINICAL_DICT_DIR,
                    collection_id=f"knowledge-v3a1b1-{uuid.uuid4().hex}",
                )
                conn.commit()
        self.assertEqual(report["importable_record_count"], 0)
        self.assertEqual(report["skipped_unimportable_count"], 1)
        self.assertEqual(report["source_ref_failures"][0]["reason"], "source_ref_incomplete")

    def test_clinical_dictionary_import_skips_bad_quote_hash_without_partial_rows(self) -> None:
        collection_id = f"knowledge-v3a1b1-{uuid.uuid4().hex}"
        adapter_result = _single_record_adapter_result()
        adapter_result["canonical_records"][0]["source_refs"][0]["quote_hash"] = "sha256:bad"
        with patch(
            "app.services.knowledge_item_service.adapt_clinical_dictionaries_json_dir",
            return_value=adapter_result,
        ):
            with get_conn() as conn:
                report = import_clinical_dictionary_source_to_knowledge_staging(
                    conn,
                    CLINICAL_DICT_DIR,
                    collection_id=collection_id,
                )
                conn.commit()

        self.assertEqual(report["importable_record_count"], 0)
        self.assertEqual(report["skipped_unimportable_count"], 1)
        self.assertEqual(report["source_ref_failures"][0]["reason"], "source_ref_incomplete")
        self.assertIn("quote_hash_mismatch", report["source_ref_failures"][0]["bad_refs"][0]["missing_fields"])
        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"], 0)
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM evidence_capsules")["count"], 0)

    def test_clinical_dictionary_reimport_preserves_manual_review_status(self) -> None:
        collection_id = f"knowledge-v3a1b1-{uuid.uuid4().hex}"
        with get_conn() as conn:
            first = import_clinical_dictionary_source_to_knowledge_staging(
                conn,
                CLINICAL_DICT_DIR,
                NORMALIZATION_MAP,
                collection_id=collection_id,
            )
            item_id = first["inserted_items"][0]
            conn.execute(
                "UPDATE knowledge_items SET review_status = 'needs_revision' WHERE item_id = %s",
                (item_id,),
            )
            second = import_clinical_dictionary_source_to_knowledge_staging(
                conn,
                CLINICAL_DICT_DIR,
                NORMALIZATION_MAP,
                collection_id=collection_id,
            )
            conn.commit()

        self.assertIn({"item_id": item_id, "review_status": "needs_revision"}, second["preserved_review_status"])
        with get_conn() as conn:
            item = fetch_one(conn, "SELECT review_status FROM knowledge_items WHERE item_id = %s", (item_id,))
        self.assertEqual(item["review_status"], "needs_revision")

    def test_clinical_dictionary_reimport_marks_item_stale_when_source_ref_changes(self) -> None:
        collection_id = f"knowledge-v3a1b1-{uuid.uuid4().hex}"
        initial = _single_record_adapter_result()
        changed = _single_record_adapter_result()
        changed_ref = changed["canonical_records"][0]["source_refs"][0]
        changed_ref["quote_text"] = changed_ref["quote_text"] + "（订正版）"
        changed_ref["quote_hash"] = quote_hash(changed_ref["quote_text"])

        with get_conn() as conn:
            with patch(
                "app.services.knowledge_item_service.adapt_clinical_dictionaries_json_dir",
                return_value=initial,
            ):
                first = import_clinical_dictionary_source_to_knowledge_staging(
                    conn,
                    CLINICAL_DICT_DIR,
                    collection_id=collection_id,
                )
            item_id = first["inserted_items"][0]

            with patch(
                "app.services.knowledge_item_service.adapt_clinical_dictionaries_json_dir",
                return_value=changed,
            ):
                second = import_clinical_dictionary_source_to_knowledge_staging(
                    conn,
                    CLINICAL_DICT_DIR,
                    collection_id=collection_id,
                )
            conn.commit()

        self.assertIn(item_id, second["stale_due_to_quote_change"])
        with get_conn() as conn:
            item = fetch_one(
                conn,
                "SELECT stale, source_refs_hash FROM knowledge_items WHERE item_id = %s",
                (item_id,),
            )
        self.assertTrue(item["stale"])
        self.assertNotEqual(first["content_hash"], second["content_hash"])

    def test_clinical_dictionary_import_rolls_back_on_write_failure(self) -> None:
        collection_id = f"knowledge-v3a1b1-{uuid.uuid4().hex}"
        with get_conn() as conn:
            with self.assertRaisesRegex(ValueError, "forced import failure"):
                with patch("app.services.knowledge_item_service._upsert_item", side_effect=ValueError("forced import failure")):
                    import_clinical_dictionary_source_to_knowledge_staging(
                        conn,
                        CLINICAL_DICT_DIR,
                        NORMALIZATION_MAP,
                        collection_id=collection_id,
                    )
            conn.rollback()

        with get_conn() as conn:
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM knowledge_items")["count"], 0)
            self.assertEqual(fetch_one(conn, "SELECT count(*) AS count FROM evidence_capsules")["count"], 0)
            self.assertIsNone(
                fetch_one(
                    conn,
                    "SELECT collection_id FROM knowledge_item_collections WHERE collection_id = %s",
                    (collection_id,),
                )
            )


def _single_record_adapter_result() -> dict:
    # Use the real adapter shape, then trim to one importable record so patched tests
    # exercise importer gates without copying the full source directory.
    from app.services.knowledge_item_source_adapters import adapt_clinical_dictionaries_json_dir

    result = adapt_clinical_dictionaries_json_dir(CLINICAL_DICT_DIR)
    record = next(row for row in result["canonical_records"] if row.get("source_refs"))
    result = dict(result)
    result["canonical_records"] = [record]
    result["canonical_record_count"] = 1
    result["per_file_canonical_record_counts"] = {"patched.json": 1}
    result["source_manifest"] = dict(result["source_manifest"])
    result["source_manifest"]["raw_record_count"] = 1
    return result


if __name__ == "__main__":
    unittest.main()
