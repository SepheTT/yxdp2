from __future__ import annotations

import json
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path

from app.core.database import fetch_one, get_conn
from app.services.knowledge_item_service import (
    dry_run_497_source,
    import_v3a0_fixtures_to_db,
    load_collection_capsules,
    load_collection_items,
    source_ref_complete,
)
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


ROOT = Path(__file__).resolve().parents[3]
FIXTURE_DIR = ROOT / "tasks" / "knowledge-asset-v3a0-fixtures"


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


if __name__ == "__main__":
    unittest.main()
