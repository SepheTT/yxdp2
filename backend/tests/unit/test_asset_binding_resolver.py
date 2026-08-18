from __future__ import annotations

import uuid
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.core.database import close_pool, execute, fetch_one, get_conn, utc_now_iso
from app.core.database_pg import init_pg_tables


class TestAssetBindingResolver(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_pg_tables()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def setUp(self) -> None:
        self.suffix = uuid.uuid4().hex
        self.user_id = f"asset-user-{self.suffix}"
        self.skill_id = f"asset-skill-{self.suffix}"
        self.collection_id = f"asset-collection-{self.suffix}"
        self.created_doc_ids: set[str] = set()
        self.created_file_ids: set[str] = set()
        self._seed_skill_and_collection()

    def tearDown(self) -> None:
        with get_conn() as conn:
            execute(conn, "DELETE FROM skill_kb_bindings WHERE skill_id = %s", (self.skill_id,))
            execute(conn, "DELETE FROM rule_collections WHERE collection_id = %s", (self.collection_id,))
            for doc_id in self.created_doc_ids:
                execute(conn, "DELETE FROM kb_documents WHERE doc_id = %s", (doc_id,))
            for file_id in self.created_file_ids:
                execute(conn, "DELETE FROM files WHERE file_id = %s", (file_id,))
            execute(conn, "DELETE FROM skills WHERE skill_id = %s", (self.skill_id,))
            conn.commit()

    def _seed_skill_and_collection(self) -> None:
        now = utc_now_iso()
        with get_conn() as conn:
            execute(
                conn,
                """
                INSERT INTO skills(
                  skill_id, skill_name, skill_code, skill_category,
                  applicable_review_type, status, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    self.skill_id,
                    "Asset resolver test skill",
                    f"asset_resolver_{self.suffix}",
                    "test",
                    "ppi_medication_review",
                    "published",
                    now,
                    now,
                ),
            )
            execute(
                conn,
                """
                INSERT INTO rule_collections(
                  collection_id, collection_name, capability_type, scope, description,
                  status, owner_user_id, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    self.collection_id,
                    "Asset resolver collection",
                    "medication_analysis",
                    "case",
                    None,
                    "draft",
                    self.user_id,
                    now,
                    now,
                ),
            )
            conn.commit()

    def _seed_doc(
        self,
        *,
        doc_type: str,
        is_searchable: bool,
        source_file: bool = False,
        kb_tier: str = "system",
    ) -> str:
        now = utc_now_iso()
        doc_id = f"asset-doc-{uuid.uuid4().hex}"
        source_file_id = None
        with get_conn() as conn:
            if source_file:
                source_file_id = f"asset-file-{uuid.uuid4().hex}"
                self.created_file_ids.add(source_file_id)
                execute(
                    conn,
                    """
                    INSERT INTO files(
                      file_id, original_name, storage_backend, storage_key, storage_status,
                      file_sha256, file_size_bytes, uploaded_by, created_at,
                      visibility_scope, owner_user_id, source_channel, lifecycle_status
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        source_file_id,
                        "asset-test.txt",
                        "virtual",
                        None,
                        "available",
                        uuid.uuid4().hex,
                        0,
                        self.user_id,
                        now,
                        "system",
                        self.user_id,
                        "test",
                        "active",
                    ),
                )
            execute(
                conn,
                """
                INSERT INTO kb_documents(
                  doc_id, doc_title, doc_type, version_label, source_file_id,
                  upload_status, parse_status, index_status, created_at,
                  visibility_scope, owner_user_id, source_channel, is_searchable, kb_tier
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    doc_id,
                    f"{doc_type} test document",
                    doc_type,
                    "test",
                    source_file_id,
                    "success",
                    "success",
                    "success",
                    now,
                    "system",
                    self.user_id,
                    "test",
                    is_searchable,
                    kb_tier,
                ),
            )
            conn.commit()
        self.created_doc_ids.add(doc_id)
        return doc_id

    def _bind(self, doc_id: str, role: str | None) -> None:
        now = utc_now_iso()
        with get_conn() as conn:
            execute(
                conn,
                """
                INSERT INTO skill_kb_bindings(
                  binding_id, skill_id, doc_id, binding_scope, enabled, priority, binding_role, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    f"asset-binding-{uuid.uuid4().hex}",
                    self.skill_id,
                    doc_id,
                    "specific_skill",
                    True,
                    0,
                    role,
                    now,
                ),
            )
            conn.commit()

    def test_asset_resolver_returns_bound_asset_doc(self) -> None:
        from app.services.knowledge_asset_service import bind_asset_to_skill, register_asset_identity
        from app.services.library_access_service import resolve_asset_doc_ids_for_skill

        with get_conn() as conn:
            asset_doc_id = register_asset_identity(
                conn,
                collection_id=self.collection_id,
                title="PPI distilled asset",
                kb_tier="system",
                owner_user_id=self.user_id,
            )
            bind_asset_to_skill(conn, skill_id=self.skill_id, asset_doc_id=asset_doc_id)
            conn.commit()
        self.created_doc_ids.add(asset_doc_id)
        with get_conn() as conn:
            source_file_id = fetch_one(
                conn,
                "SELECT source_file_id FROM kb_documents WHERE doc_id = %s",
                (asset_doc_id,),
            )["source_file_id"]
            self.created_file_ids.add(source_file_id)
            self.assertEqual(
                {asset_doc_id},
                resolve_asset_doc_ids_for_skill(
                    conn,
                    self.skill_id,
                    user_id=self.user_id,
                    is_admin=False,
                ),
            )

    def test_asset_doc_excluded_from_readable_resolvers(self) -> None:
        from app.services.knowledge_asset_service import bind_asset_to_skill, register_asset_identity
        from app.services.library_access_service import (
            resolve_readable_doc_ids_for_skill,
            resolve_readable_reference_doc_options_for_skill,
        )

        with get_conn() as conn:
            asset_doc_id = register_asset_identity(
                conn,
                collection_id=self.collection_id,
                title="PPI distilled asset",
                kb_tier="system",
                owner_user_id=self.user_id,
            )
            bind_asset_to_skill(conn, skill_id=self.skill_id, asset_doc_id=asset_doc_id)
            conn.commit()
        self.created_doc_ids.add(asset_doc_id)

        with get_conn() as conn:
            source_file_id = fetch_one(
                conn,
                "SELECT source_file_id FROM kb_documents WHERE doc_id = %s",
                (asset_doc_id,),
            )["source_file_id"]
            self.created_file_ids.add(source_file_id)
            self.assertNotIn(
                asset_doc_id,
                resolve_readable_doc_ids_for_skill(
                    conn,
                    user_id=self.user_id,
                    is_admin=False,
                    skill_id=self.skill_id,
                ),
            )
            self.assertFalse(
                [
                    item for item in resolve_readable_reference_doc_options_for_skill(
                        conn,
                        user_id=self.user_id,
                        is_admin=False,
                        skill_id=self.skill_id,
                    )
                    if item["doc_id"] == asset_doc_id
                ]
            )

    def test_asset_role_binding_excluded_even_when_doc_is_searchable(self) -> None:
        from app.services.library_access_service import resolve_readable_doc_ids_for_skill

        doc_id = self._seed_doc(doc_type="guideline", is_searchable=True, source_file=True)
        self._bind(doc_id, "asset")

        with get_conn() as conn:
            self.assertNotIn(
                doc_id,
                resolve_readable_doc_ids_for_skill(
                    conn,
                    user_id=self.user_id,
                    is_admin=False,
                    skill_id=self.skill_id,
                ),
            )

    def test_reference_binding_not_visible_to_asset_resolver(self) -> None:
        from app.services.library_access_service import resolve_asset_doc_ids_for_skill

        doc_id = self._seed_doc(doc_type="guideline", is_searchable=True)
        self._bind(doc_id, "reference")

        with get_conn() as conn:
            self.assertEqual(
                set(),
                resolve_asset_doc_ids_for_skill(
                    conn,
                    self.skill_id,
                    user_id=self.user_id,
                    is_admin=False,
                ),
            )

    def test_recommend_dedupe_excludes_asset_binding(self) -> None:
        from app.services.kb_service import recommend_kb_docs_for_skill

        asset_doc_id = self._seed_doc(doc_type="distilled_asset", is_searchable=False)
        reference_doc_id = self._seed_doc(doc_type="guideline", is_searchable=True)
        self._bind(asset_doc_id, "asset")
        self._bind(reference_doc_id, "reference")

        with patch("app.services.skill_service.get_skill_detail", return_value={"skill_id": self.skill_id}), patch(
            "app.services.skill_service.list_skill_versions",
            return_value=[{"clinical_intent": "PPI", "rule_templates": [{"condition": "PPI"}]}],
        ), patch(
            "app.services.document_retrieval_gateway.search",
            return_value=SimpleNamespace(candidates=(
                {"doc_id": asset_doc_id, "doc_title": "asset", "_lexical_score": 3.0},
                {"doc_id": reference_doc_id, "doc_title": "reference", "_lexical_score": 2.0},
            ), trace={
                "retrieval_contract_version": "document_retrieval_gateway/v3",
                "authorization_scope_hash": "sha256:test-scope",
            }),
        ):
            with get_conn() as conn:
                results = recommend_kb_docs_for_skill(
                    conn, self.skill_id, user_id=self.user_id, is_admin=False
                )

        by_doc = {item["doc_id"]: item for item in results}
        self.assertFalse(by_doc[asset_doc_id]["already_bound"])
        self.assertTrue(by_doc[reference_doc_id]["already_bound"])

    def test_list_skill_bindings_still_returns_asset_unchanged(self) -> None:
        from app.services.kb_service import list_skill_bindings

        asset_doc_id = self._seed_doc(doc_type="distilled_asset", is_searchable=False)
        self._bind(asset_doc_id, "asset")

        with get_conn() as conn:
            rows = list_skill_bindings(conn, self.skill_id)

        matching = [row for row in rows if row["doc_id"] == asset_doc_id]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0]["binding_role"], "asset")

    def test_bind_asset_rejects_non_asset_doc(self) -> None:
        from app.services.knowledge_asset_service import bind_asset_to_skill

        doc_id = self._seed_doc(doc_type="guideline", is_searchable=True)
        with get_conn() as conn:
            with self.assertRaisesRegex(ValueError, "doc is not a distilled asset"):
                bind_asset_to_skill(conn, skill_id=self.skill_id, asset_doc_id=doc_id)

    def test_register_identity_fills_required_virtual_file_columns(self) -> None:
        from app.services.knowledge_asset_service import register_asset_identity

        with get_conn() as conn:
            asset_doc_id = register_asset_identity(
                conn,
                collection_id=self.collection_id,
                title="PPI distilled asset",
                kb_tier="system",
                owner_user_id=self.user_id,
            )
            conn.commit()
        self.created_doc_ids.add(asset_doc_id)

        with get_conn() as conn:
            doc = fetch_one(conn, "SELECT * FROM kb_documents WHERE doc_id = %s", (asset_doc_id,))
            source_file_id = doc["source_file_id"]
            self.created_file_ids.add(source_file_id)
            file_row = fetch_one(conn, "SELECT * FROM files WHERE file_id = %s", (source_file_id,))
            collection = fetch_one(
                conn,
                "SELECT asset_doc_id FROM rule_collections WHERE collection_id = %s",
                (self.collection_id,),
            )

        self.assertEqual(collection["asset_doc_id"], asset_doc_id)
        self.assertEqual(doc["doc_type"], "distilled_asset")
        self.assertFalse(doc["is_searchable"])
        self.assertEqual(doc["source_channel"], "distillation")
        self.assertEqual(file_row["storage_backend"], "virtual")
        self.assertIsNone(file_row["storage_key"])
        self.assertEqual(file_row["file_size_bytes"], 0)
        self.assertTrue(file_row["file_sha256"])


if __name__ == "__main__":
    unittest.main()
