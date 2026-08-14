from __future__ import annotations

import uuid
import unittest

import psycopg

from app.core.database import close_pool, get_conn, utc_now_iso
from app.core.database_pg import init_pg_tables


class TestKnowledgeAssetDDL(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_pg_tables()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def setUp(self) -> None:
        self.suffix = uuid.uuid4().hex
        self.collection_id = f"asset-ddl-collection-{self.suffix}"
        self.rule_id = f"asset-ddl-rule-{self.suffix}"

    def tearDown(self) -> None:
        with get_conn() as conn:
            conn.execute("DELETE FROM rule_asset_sources WHERE rule_id = %s", (self.rule_id,))
            conn.execute("DELETE FROM rule_assets WHERE rule_id LIKE %s", (f"{self.rule_id}%",))
            conn.execute(
                "DELETE FROM rule_asset_candidate_rows WHERE collection_id = %s",
                (self.collection_id,),
            )
            conn.execute("DELETE FROM rule_collections WHERE collection_id = %s", (self.collection_id,))
            conn.commit()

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

    def test_new_columns_exist(self) -> None:
        with get_conn() as conn:
            self.assertIn("asset_source_mode", self._columns_for(conn, "skill_versions"))
            self.assertTrue(
                {
                    "asset_doc_id",
                    "version",
                    "content_hash",
                    "signed_by",
                    "signed_at",
                    "stale",
                    "clinical_dictionaries_json",
                    "draft_dictionaries_json",
                }
                <= self._columns_for(conn, "rule_collections")
            )
            self.assertTrue(
                {"evidence_grade", "alert_level"} <= self._columns_for(conn, "rule_assets")
            )
            self.assertTrue(
                {"reviewer_user_id", "reviewed_at"}
                <= self._columns_for(conn, "rule_asset_candidate_rows")
            )

    def test_rule_assets_status_check_named_constraint(self) -> None:
        now = utc_now_iso()
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO rule_collections(
                  collection_id, collection_name, capability_type, scope, description,
                  status, owner_user_id, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    self.collection_id,
                    "Knowledge asset DDL test",
                    "medication_analysis",
                    "case",
                    None,
                    "draft",
                    "system",
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO rule_assets(
                  rule_id, collection_id, rule_code, rule_name, capability_type, scope,
                  severity, rule_card_json, status, owner_user_id, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    self.rule_id,
                    self.collection_id,
                    "DDL-OK",
                    "DDL legal rule",
                    "medication_analysis",
                    "case",
                    "medium",
                    "{}",
                    "published",
                    "system",
                    now,
                    now,
                ),
            )
            conn.commit()

        invalid_rule_id = f"{self.rule_id}-invalid"
        with get_conn() as conn:
            try:
                with self.assertRaises(psycopg.errors.CheckViolation) as ctx:
                    conn.execute(
                        """
                        INSERT INTO rule_assets(
                          rule_id, collection_id, rule_code, rule_name, capability_type, scope,
                          severity, rule_card_json, status, owner_user_id, created_at, updated_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            invalid_rule_id,
                            self.collection_id,
                            "DDL-BAD",
                            "DDL illegal rule",
                            "medication_analysis",
                            "case",
                            "medium",
                            "{}",
                            "bogus_status",
                            "system",
                            now,
                            now,
                        ),
                    )
                self.assertEqual(ctx.exception.diag.constraint_name, "ck_rule_assets_status")
            finally:
                conn.rollback()
                conn.execute("DELETE FROM rule_assets WHERE rule_id = %s", (invalid_rule_id,))
                conn.commit()

    def test_rule_collections_status_check_named_constraint(self) -> None:
        now = utc_now_iso()
        with get_conn() as conn:
            try:
                with self.assertRaises(psycopg.errors.CheckViolation) as ctx:
                    conn.execute(
                        """
                        INSERT INTO rule_collections(
                          collection_id, collection_name, capability_type, scope, description,
                          status, owner_user_id, created_at, updated_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            self.collection_id,
                            "Knowledge asset DDL bad collection",
                            "medication_analysis",
                            "case",
                            None,
                            "bogus_status",
                            "system",
                            now,
                            now,
                        ),
                    )
                self.assertEqual(ctx.exception.diag.constraint_name, "ck_rule_collections_status")
            finally:
                conn.rollback()
                conn.execute("DELETE FROM rule_collections WHERE collection_id = %s", (self.collection_id,))
                conn.commit()

    def test_init_pg_tables_reruns_idempotently(self) -> None:
        init_pg_tables()
        init_pg_tables()

    def test_llm_call_audit_accepts_document_distillation_source_kind(self) -> None:
        audit_call_id = f"audit-document-distillation-{self.suffix}"
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO llm_call_audit(
                  audit_call_id, logical_call_id, retry_index, source_kind, source_id,
                  task_name, capability, provider_id, provider_name, api_base_fingerprint,
                  model_id, model_alias, model_name, config_version, status_code
                ) VALUES (%s, %s, 0, 'document_distillation', %s, %s, 'chat', %s, %s, %s, %s, %s, %s, 1, 200)
                """,
                (
                    audit_call_id,
                    f"logical-{self.suffix}",
                    f"run-{self.suffix}",
                    "document_distillation_extract",
                    "provider-test",
                    "Provider Test",
                    "fp-test",
                    "model-test",
                    "model-test",
                    "model-test",
                ),
            )
            row = conn.execute("SELECT source_kind FROM llm_call_audit WHERE audit_call_id = %s", (audit_call_id,)).fetchone()
            self.assertEqual(row["source_kind"], "document_distillation")
            conn.rollback()

    def test_llm_call_audit_accepts_vision_capability(self) -> None:
        audit_call_id = f"audit-document-vision-{self.suffix}"
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO llm_call_audit(
                  audit_call_id, logical_call_id, retry_index, source_kind, source_id,
                  task_name, capability, provider_id, provider_name, api_base_fingerprint,
                  model_id, model_alias, model_name, config_version, status_code
                ) VALUES (%s, %s, 0, 'document_distillation', %s, %s, 'vision', %s, %s, %s, %s, %s, %s, 1, 200)
                """,
                (
                    audit_call_id,
                    f"logical-{self.suffix}",
                    f"run-{self.suffix}:figure-1",
                    "document_visual_structure_extract_v1",
                    "provider-test",
                    "Provider Test",
                    "fp-test",
                    "model-test",
                    "model-test",
                    "model-test",
                ),
            )
            row = conn.execute(
                "SELECT capability FROM llm_call_audit WHERE audit_call_id = %s",
                (audit_call_id,),
            ).fetchone()
            self.assertEqual(row["capability"], "vision")
            conn.rollback()
