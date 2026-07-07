from __future__ import annotations

import unittest
import uuid

import psycopg

from app.core.database import get_conn, init_db, utc_now_iso
from app.core.database_pg import init_pg_tables
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


class TestKnowledgeItemDDL(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        set_up_temp_pg_schema(cls, prefix="test_knowledge_item_ddl")

    @classmethod
    def tearDownClass(cls) -> None:
        tear_down_temp_pg_schema(cls)

    def setUp(self) -> None:
        self.collection_id = f"knowledge-ddl-collection-{uuid.uuid4().hex}"

    def _columns_for(self, conn, table_name: str) -> set[str]:
        rows = conn.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = %s
            """,
            (table_name,),
        ).fetchall()
        return {str(row["column_name"]) for row in rows}

    def _indexes_for(self, conn, table_name: str) -> set[str]:
        rows = conn.execute(
            """
            SELECT indexname
            FROM pg_indexes
            WHERE schemaname = current_schema()
              AND tablename = %s
            """,
            (table_name,),
        ).fetchall()
        return {str(row["indexname"]) for row in rows}

    def _insert_collection(self, conn, *, status: str = "draft") -> None:
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO knowledge_item_collections(
              collection_id, collection_name, domain, knowledge_scope,
              status, stale, owner_user_id, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                self.collection_id,
                "Knowledge item DDL test",
                "pharmacy",
                "ppi_medication_review",
                status,
                False,
                "system",
                now,
                now,
            ),
        )

    def test_new_knowledge_tables_and_columns_exist(self) -> None:
        with get_conn() as conn:
            self.assertTrue(
                {
                    "collection_id",
                    "collection_name",
                    "domain",
                    "knowledge_scope",
                    "source_batch_id",
                    "source_summary_json",
                    "status",
                    "version",
                    "content_hash",
                    "signed_by",
                    "signed_at",
                    "stale",
                    "owner_user_id",
                    "created_at",
                    "updated_at",
                }
                <= self._columns_for(conn, "knowledge_item_collections")
            )
            self.assertTrue(
                {
                    "capsule_id",
                    "collection_id",
                    "source_doc_id",
                    "source_doc_type",
                    "source_title",
                    "page_no",
                    "section",
                    "source_chunk_id",
                    "quote_text",
                    "quote_hash",
                    "owner_type",
                    "owner_id",
                    "paragraph_id",
                    "source_type",
                    "retrieval_score",
                    "evidence_grade",
                    "detected_topics_json",
                    "extraction_status",
                    "review_status",
                    "reviewer_user_id",
                    "reviewed_at",
                    "review_note",
                    "review_decision_json",
                    "quality_flags_json",
                    "created_at",
                    "updated_at",
                }
                <= self._columns_for(conn, "evidence_capsules")
            )
            self.assertTrue(
                {
                    "item_id",
                    "collection_id",
                    "source_doc_id",
                    "source_authority",
                    "source_manifest_id",
                    "source_record_id",
                    "stable_item_key",
                    "identity_quality",
                    "domain",
                    "knowledge_scope",
                    "source_doc_type",
                    "evidence_capsule_ids_json",
                    "item_type",
                    "subject_json",
                    "claim_text",
                    "normalized_payload_json",
                    "condition_expression_json",
                    "required_facts_json",
                    "source_refs_json",
                    "source_refs_hash",
                    "item_hash",
                    "max_execution_class",
                    "usage_tags_json",
                    "runtime_projection_json",
                    "capability_match_json",
                    "review_status",
                    "reviewer_user_id",
                    "reviewed_at",
                    "review_note",
                    "review_decision_json",
                    "quality_flags_json",
                    "normalization_status",
                    "stale",
                }
                <= self._columns_for(conn, "knowledge_items")
            )
            self.assertTrue(
                {
                    "idx_knowledge_items_stable_identity",
                    "idx_knowledge_items_source_record",
                    "idx_knowledge_items_source_manifest",
                    "idx_knowledge_items_reviewed_at",
                }
                <= self._indexes_for(conn, "knowledge_items")
            )
            self.assertTrue(
                {
                    "idx_evidence_capsules_owner",
                    "idx_evidence_capsules_source_type",
                    "idx_evidence_capsules_reviewed_at",
                }
                <= self._indexes_for(conn, "evidence_capsules")
            )

    def test_knowledge_collection_status_rejects_published(self) -> None:
        now = utc_now_iso()
        with get_conn() as conn:
            try:
                with self.assertRaises(psycopg.errors.CheckViolation) as ctx:
                    conn.execute(
                        """
                        INSERT INTO knowledge_item_collections(
                          collection_id, collection_name, domain, knowledge_scope,
                          status, stale, owner_user_id, created_at, updated_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            self.collection_id,
                            "Knowledge item DDL bad status",
                            "pharmacy",
                            "ppi_medication_review",
                            "published",
                            False,
                            "system",
                            now,
                            now,
                        ),
                    )
                self.assertEqual(ctx.exception.diag.constraint_name, "ck_knowledge_item_collections_status")
            finally:
                conn.rollback()

    def test_evidence_capsule_review_status_check_named_constraint(self) -> None:
        now = utc_now_iso()
        with get_conn() as conn:
            self._insert_collection(conn)
            conn.commit()

        with get_conn() as conn:
            try:
                with self.assertRaises(psycopg.errors.CheckViolation) as ctx:
                    conn.execute(
                        """
                        INSERT INTO evidence_capsules(
                          capsule_id, collection_id, source_doc_id, source_doc_type,
                          quote_text, quote_hash, extraction_status, review_status,
                          created_at, updated_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            f"capsule-{uuid.uuid4().hex}",
                            self.collection_id,
                            "doc-1",
                            "drug_label",
                            "quote",
                            "sha256:test",
                            "ok",
                            "bogus",
                            now,
                            now,
                        ),
                    )
                self.assertEqual(ctx.exception.diag.constraint_name, "ck_evidence_capsules_review_status")
            finally:
                conn.rollback()

    def test_knowledge_item_max_execution_class_rejects_legacy_value(self) -> None:
        now = utc_now_iso()
        with get_conn() as conn:
            self._insert_collection(conn)
            conn.commit()

        with get_conn() as conn:
            try:
                with self.assertRaises(psycopg.errors.CheckViolation) as ctx:
                    conn.execute(
                        """
                        INSERT INTO knowledge_items(
                          item_id, collection_id, item_type, claim_text,
                          max_execution_class, review_status, normalization_status,
                          created_at, updated_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            f"item-{uuid.uuid4().hex}",
                            self.collection_id,
                            "ddi",
                            "bad execution class",
                            "hard_validator",
                            "pending",
                            "complete",
                            now,
                            now,
                        ),
                    )
                self.assertEqual(ctx.exception.diag.constraint_name, "ck_knowledge_items_max_execution_class")
            finally:
                conn.rollback()

    def test_knowledge_item_identity_quality_rejects_unknown_value(self) -> None:
        now = utc_now_iso()
        with get_conn() as conn:
            self._insert_collection(conn)
            conn.commit()

        with get_conn() as conn:
            try:
                with self.assertRaises(psycopg.errors.CheckViolation) as ctx:
                    conn.execute(
                        """
                        INSERT INTO knowledge_items(
                          item_id, collection_id, item_type, claim_text,
                          max_execution_class, review_status, normalization_status,
                          identity_quality, created_at, updated_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            f"item-{uuid.uuid4().hex}",
                            self.collection_id,
                            "ddi",
                            "bad identity quality",
                            "support_only",
                            "pending",
                            "partial",
                            "position_index",
                            now,
                            now,
                        ),
                    )
                self.assertEqual(ctx.exception.diag.constraint_name, "ck_knowledge_items_identity_quality")
            finally:
                conn.rollback()

    def test_init_pg_tables_reruns_idempotently(self) -> None:
        init_db()
        init_pg_tables()
        init_pg_tables()


if __name__ == "__main__":
    unittest.main()
