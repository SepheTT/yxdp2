from __future__ import annotations

import importlib.util
import sys
import unittest
import uuid
from pathlib import Path

from app.core.database import close_pool, execute, get_conn, utc_now_iso
from app.core.database_pg import init_pg_tables
from backend.tests.support.asset_v1a_utils import AssetV1aDbFixture, minimal_asset_rule


REPO_ROOT = Path(__file__).resolve().parents[3]
RUNTIME_SEED_PATH = REPO_ROOT / "scripts" / "runtime_seed_lib.py"
spec = importlib.util.spec_from_file_location("runtime_seed_lib", str(RUNTIME_SEED_PATH))
runtime_seed_lib = importlib.util.module_from_spec(spec)
assert spec and spec.loader
sys.modules["runtime_seed_lib"] = runtime_seed_lib
spec.loader.exec_module(runtime_seed_lib)


class RuntimeSeedAssetFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_pg_tables()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def setUp(self) -> None:
        self.fixture = AssetV1aDbFixture()

    def tearDown(self) -> None:
        with get_conn() as conn:
            self.fixture.cleanup(conn)
            conn.commit()

    def _export_rows(self, conn):
        options = runtime_seed_lib.ExportOptions(
            output_dir=Path("/tmp"),
            package_name=None,
            external_key_mode="metadata_only",
            llm_key_mode="skeleton",
            include_all_published_versions=False,
            strict_assets=False,
            kb_scope="system-bound",
            include_deleted_kb=False,
        )
        return runtime_seed_lib._load_runtime_rows(conn, options)

    def test_seed_legacy_domain_unchanged_asset_domain_signed_only(self) -> None:
        with get_conn() as conn:
            self.fixture.seed_skill(conn)
            published_collection = self.fixture.seed_asset(
                conn,
                collection_id=f"asset-seed-published-{uuid.uuid4().hex}",
                rules={"asset-seed-published-rule-v1": minimal_asset_rule("asset-seed-published-rule-v1")},
                collection_status="published",
                signed=True,
            )
            signed_collection = self.fixture.seed_asset(
                conn,
                collection_id=f"asset-seed-signed-{uuid.uuid4().hex}",
                rules={"asset-seed-signed-rule-v1": minimal_asset_rule("asset-seed-signed-rule-v1")},
                collection_status="signed",
                signed=True,
                bind_to_skill=False,
            )
            draft_collection = self.fixture.seed_asset(
                conn,
                collection_id=f"asset-seed-draft-{uuid.uuid4().hex}",
                rules={"asset-seed-draft-rule-v1": minimal_asset_rule("asset-seed-draft-rule-v1")},
                collection_status="draft",
                signed=False,
            )
            legacy_collection = f"legacy-seed-{uuid.uuid4().hex}"
            now = utc_now_iso()
            execute(
                conn,
                """
                INSERT INTO rule_collections(
                  collection_id, collection_name, capability_type, scope, description,
                  status, owner_user_id, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    legacy_collection,
                    "Legacy rule asset collection",
                    "medication_analysis",
                    "case",
                    None,
                    "draft",
                    self.fixture.user_id,
                    now,
                    now,
                ),
            )
            execute(
                conn,
                """
                INSERT INTO rule_assets(
                  rule_id, collection_id, rule_code, rule_name, capability_type,
                  scope, severity, rule_card_json, status, owner_user_id, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    f"legacy-rule-{uuid.uuid4().hex}",
                    legacy_collection,
                    "LEGACY",
                    "Legacy draft rule",
                    "medication_analysis",
                    "case",
                    "low",
                    "{}",
                    "draft",
                    self.fixture.user_id,
                    now,
                    now,
                ),
            )
            self.fixture.collection_ids.add(legacy_collection)
            conn.commit()

        with get_conn() as conn:
            rows, _stats = self._export_rows(conn)

        exported_collection_ids = {row["collection_id"] for row in rows["rule_collections"]}
        self.assertIn(published_collection, exported_collection_ids)
        self.assertIn(signed_collection, exported_collection_ids)
        self.assertIn(legacy_collection, exported_collection_ids)
        self.assertNotIn(draft_collection, exported_collection_ids)

        exported_rule_collection_ids = {row["collection_id"] for row in rows["rule_assets"]}
        self.assertIn(legacy_collection, exported_rule_collection_ids)
        self.assertIn(published_collection, exported_rule_collection_ids)
        self.assertIn(signed_collection, exported_rule_collection_ids)
        self.assertNotIn(draft_collection, exported_rule_collection_ids)

        exported_asset_doc_ids = {
            row["asset_doc_id"]
            for row in rows["rule_collections"]
            if str(row.get("collection_id") or "").startswith("asset-seed-")
        }
        exported_kb_doc_ids = {row["doc_id"] for row in rows["kb_documents"]}
        self.assertTrue(exported_asset_doc_ids)
        self.assertTrue(exported_asset_doc_ids.issubset(exported_kb_doc_ids))

        draft_doc_ids = {
            row["doc_id"]
            for row in rows["kb_documents"]
            if str(row.get("doc_title") or "").endswith(draft_collection)
        }
        self.assertEqual(draft_doc_ids, set())

    def test_seed_exports_asset_doc_identity_and_reference_check(self) -> None:
        with get_conn() as conn:
            self.fixture.seed_skill(conn)
            collection_id = self.fixture.seed_asset(
                conn,
                collection_id=f"asset-seed-reference-{uuid.uuid4().hex}",
                rules={"asset-seed-reference-rule-v1": minimal_asset_rule("asset-seed-reference-rule-v1")},
                collection_status="published",
                signed=True,
            )
            conn.commit()

        with get_conn() as conn:
            rows, _stats = self._export_rows(conn)

        exported_collection = next(row for row in rows["rule_collections"] if row["collection_id"] == collection_id)
        asset_doc_id = exported_collection["asset_doc_id"]
        self.assertTrue(asset_doc_id)
        kb_docs = [row for row in rows["kb_documents"] if row["doc_id"] == asset_doc_id]
        self.assertEqual(len(kb_docs), 1)
        self.assertEqual(kb_docs[0]["doc_type"], "distilled_asset")

        tables = {table: [] for table in runtime_seed_lib.TABLE_ORDER}
        tables["skills"] = [row for row in rows["skills"] if row.get("skill_id") == self.fixture.skill_id]
        tables["skill_versions"] = [row for row in rows["skill_versions"] if row.get("skill_id") == self.fixture.skill_id]
        tables["rule_collections"] = [exported_collection]
        tables["rule_assets"] = [row for row in rows["rule_assets"] if row.get("collection_id") == collection_id]
        tables["kb_documents"] = kb_docs
        tables["files"] = [row for row in rows["files"] if row.get("file_id") == kb_docs[0].get("source_file_id")]
        tables["skill_kb_bindings"] = [
            row
            for row in rows["skill_kb_bindings"]
            if row.get("skill_id") == self.fixture.skill_id and row.get("doc_id") == asset_doc_id
        ]
        self.assertFalse(runtime_seed_lib._runtime_reference_errors({"tables": tables}))


if __name__ == "__main__":
    unittest.main()
