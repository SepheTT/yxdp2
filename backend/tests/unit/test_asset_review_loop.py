from __future__ import annotations

import copy
import unittest
import uuid
from typing import Any

from app.core.database import close_pool, execute, fetch_all, fetch_one, get_conn, loads_json
from app.core.database_pg import init_pg_tables
from app.skills_runtime.prescription_review_engine.asset_loader import compute_asset_content_hash
from app.skills_runtime.prescription_review_engine.facts import load_builtin_clinical_dictionaries
from backend.tests.support.asset_v1a_utils import minimal_asset_rule


class AssetReviewLoopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_pg_tables()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def setUp(self) -> None:
        self.suffix = uuid.uuid4().hex
        self.user_id = f"asset-review-user-{self.suffix}"
        self.source_doc_id = f"asset-source-doc-{self.suffix}"
        self.collection_ids: set[str] = set()
        self.doc_ids: set[str] = {self.source_doc_id}
        self.file_ids: set[str] = set()

    def tearDown(self) -> None:
        with get_conn() as conn:
            if self.collection_ids:
                execute(conn, "DELETE FROM skill_kb_bindings WHERE doc_id IN (SELECT asset_doc_id FROM rule_collections WHERE collection_id = ANY(%s))", (list(self.collection_ids),))
                execute(conn, "DELETE FROM rule_asset_candidate_rows WHERE collection_id = ANY(%s)", (list(self.collection_ids),))
                execute(
                    conn,
                    "DELETE FROM rule_asset_sources WHERE rule_id IN (SELECT rule_id FROM rule_assets WHERE collection_id = ANY(%s))",
                    (list(self.collection_ids),),
                )
                execute(conn, "DELETE FROM rule_assets WHERE collection_id = ANY(%s)", (list(self.collection_ids),))
                execute(conn, "DELETE FROM rule_collections WHERE collection_id = ANY(%s)", (list(self.collection_ids),))
            if self.doc_ids:
                execute(conn, "DELETE FROM kb_documents WHERE doc_id = ANY(%s)", (list(self.doc_ids),))
            if self.file_ids:
                execute(conn, "DELETE FROM files WHERE file_id = ANY(%s)", (list(self.file_ids),))
            conn.commit()

    def _dictionaries(self) -> dict[str, Any]:
        return copy.deepcopy(load_builtin_clinical_dictionaries())

    def _rule(self, rule_id: str) -> dict[str, Any]:
        rule = minimal_asset_rule(rule_id)
        rule["evidence_grade"] = "A"
        rule["alert_level"] = "warning"
        rule["source_refs"][0]["doc_id"] = self.source_doc_id
        return rule

    def _seed_source_doc(self, conn) -> None:
        execute(
            conn,
            """
            INSERT INTO kb_documents(
              doc_id, doc_title, doc_type, version_label, source_file_id,
              upload_status, parse_status, index_status, created_at,
              visibility_scope, owner_user_id, source_channel, is_searchable, kb_tier
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW(), %s, %s, %s, %s, %s)
            ON CONFLICT (doc_id) DO NOTHING
            """,
            (
                self.source_doc_id,
                "Asset source guideline",
                "guideline",
                "test",
                None,
                "success",
                "success",
                "success",
                "system",
                self.user_id,
                "unit-test",
                True,
                "system",
            ),
        )

    def _create_imported_collection(
        self,
        conn,
        *,
        rules: list[dict[str, Any]] | None = None,
        dictionaries: dict[str, Any] | None = None,
    ) -> tuple[str, list[str], dict[str, Any]]:
        from app.services.rule_asset_service import create_rule_collection, import_candidate

        self._seed_source_doc(conn)
        dictionaries = dictionaries or self._dictionaries()
        rules = rules or [self._rule(f"asset-review-rule-{uuid.uuid4().hex}")]
        collection = create_rule_collection(
            conn,
            collection_name=f"asset review {self.suffix}",
            capability_type="medication_analysis",
            scope="case",
            description=None,
            user_id=self.user_id,
        )
        collection_id = collection["collection_id"]
        self.collection_ids.add(collection_id)
        result = import_candidate(conn, collection_id, rules=rules, dictionaries=dictionaries)
        candidate_ids = [row["candidate_row_id"] for row in result["candidate_rows"]]
        return collection_id, candidate_ids, {"rules": rules, "dictionaries": dictionaries}

    def _review(
        self,
        conn,
        collection_id: str,
        candidate_ids: list[str],
        status: str,
        note: str | None = None,
    ) -> None:
        from app.services.rule_asset_service import review_rule_candidate_rows

        review_rule_candidate_rows(
            conn,
            collection_id,
            candidate_row_ids=candidate_ids,
            review_status=status,
            review_note=note,
            reviewer_user_id=self.user_id,
            user_id=self.user_id,
            is_admin=False,
        )

    def _sign(self, conn, collection_id: str, *, clinical: bool = True) -> None:
        from app.services.rule_asset_service import sign_rule_collection

        sign_rule_collection(
            conn,
            collection_id,
            reviewer_user_id=self.user_id,
            is_clinical_reviewer=clinical,
            user_id=self.user_id,
            is_admin=False,
        )

    def _publish(self, conn, collection_id: str, candidate_ids: list[str] | None = None) -> dict[str, Any]:
        from app.services.rule_asset_service import publish_rule_candidates

        return publish_rule_candidates(
            conn,
            collection_id,
            candidate_row_ids=candidate_ids or [],
            user_id=self.user_id,
            is_admin=False,
        )

    def _capture_asset_identity(self, conn, collection_id: str) -> None:
        row = fetch_one(conn, "SELECT asset_doc_id FROM rule_collections WHERE collection_id = %s", (collection_id,))
        if row and row.get("asset_doc_id"):
            self.doc_ids.add(str(row["asset_doc_id"]))
            doc = fetch_one(conn, "SELECT source_file_id FROM kb_documents WHERE doc_id = %s", (row["asset_doc_id"],))
            if doc and doc.get("source_file_id"):
                self.file_ids.add(str(doc["source_file_id"]))

    def test_patch_approve_reject_writes_review_fields(self) -> None:
        with get_conn() as conn:
            collection_id, candidate_ids, _payload = self._create_imported_collection(
                conn,
                rules=[self._rule("asset-review-approve-v1"), self._rule("asset-review-reject-v1")],
            )
            self._review(conn, collection_id, [candidate_ids[0]], "approved", "looks good")
            self._review(conn, collection_id, [candidate_ids[1]], "rejected", "not enough evidence")
            conn.commit()

        with get_conn() as conn:
            rows = fetch_all(
                conn,
                """
                SELECT candidate_row_id, review_status, review_note, reviewer_user_id, reviewed_at
                FROM rule_asset_candidate_rows
                WHERE collection_id = %s
                """,
                (collection_id,),
            )
        rows_by_id = {row["candidate_row_id"]: row for row in rows}
        self.assertEqual(rows_by_id[candidate_ids[0]]["review_status"], "approved")
        self.assertEqual(rows_by_id[candidate_ids[0]]["review_note"], "looks good")
        self.assertEqual(rows_by_id[candidate_ids[0]]["reviewer_user_id"], self.user_id)
        self.assertIsNotNone(rows_by_id[candidate_ids[0]]["reviewed_at"])
        self.assertEqual(rows_by_id[candidate_ids[1]]["review_status"], "rejected")
        self.assertEqual(rows_by_id[candidate_ids[1]]["review_note"], "not enough evidence")

    def test_publish_only_approved_rows(self) -> None:
        with get_conn() as conn:
            collection_id, candidate_ids, _payload = self._create_imported_collection(
                conn,
                rules=[self._rule("asset-review-publish-approved-v1"), self._rule("asset-review-publish-rejected-v1")],
            )
            self._review(conn, collection_id, [candidate_ids[0]], "approved")
            self._review(conn, collection_id, [candidate_ids[1]], "rejected")
            self._sign(conn, collection_id)
            result = self._publish(conn, collection_id)
            self._capture_asset_identity(conn, collection_id)
            conn.commit()

        self.assertEqual(result["published_count"], 1)
        with get_conn() as conn:
            assets = fetch_all(conn, "SELECT rule_id FROM rule_assets WHERE collection_id = %s ORDER BY rule_id", (collection_id,))
            candidates = fetch_all(
                conn,
                "SELECT candidate_row_id, review_status FROM rule_asset_candidate_rows WHERE collection_id = %s",
                (collection_id,),
            )
        self.assertEqual([row["rule_id"] for row in assets], ["asset-review-publish-approved-v1"])
        candidates_by_id = {row["candidate_row_id"]: row for row in candidates}
        self.assertEqual(candidates_by_id[candidate_ids[0]]["review_status"], "published")
        self.assertEqual(candidates_by_id[candidate_ids[1]]["review_status"], "rejected")

    def test_publish_requires_signed_collection(self) -> None:
        with get_conn() as conn:
            collection_id, candidate_ids, _payload = self._create_imported_collection(conn)
            self._review(conn, collection_id, candidate_ids, "approved")
            with self.assertRaisesRegex(ValueError, "RULE_COLLECTION_NOT_SIGNED"):
                self._publish(conn, collection_id)
            conn.rollback()

    def test_publish_revalidates_source_ref_quote_hash(self) -> None:
        rule = self._rule("asset-review-bad-quote-hash-v1")
        rule["source_refs"][0]["quote_hash"] = "sha256:not-the-real-hash"
        with get_conn() as conn:
            collection_id, candidate_ids, _payload = self._create_imported_collection(conn, rules=[rule])
            self._review(conn, collection_id, candidate_ids, "approved")
            self._sign(conn, collection_id)
            with self.assertRaisesRegex(ValueError, "SOURCE_REF_QUOTE_HASH_MISMATCH"):
                self._publish(conn, collection_id)
            conn.rollback()

    def test_sign_requires_clinical_reviewer_and_zero_pending(self) -> None:
        with get_conn() as conn:
            collection_id, candidate_ids, _payload = self._create_imported_collection(conn)
            with self.assertRaisesRegex(PermissionError, "CLINICAL_REVIEWER_REQUIRED"):
                self._sign(conn, collection_id, clinical=False)
            with self.assertRaisesRegex(ValueError, "CANDIDATE_ROWS_PENDING"):
                self._sign(conn, collection_id, clinical=True)
            self._review(conn, collection_id, candidate_ids, "approved")
            self._sign(conn, collection_id, clinical=True)
            conn.commit()

        with get_conn() as conn:
            collection = fetch_one(conn, "SELECT status, signed_by, signed_at FROM rule_collections WHERE collection_id = %s", (collection_id,))
        self.assertEqual(collection["status"], "signed")
        self.assertEqual(collection["signed_by"], self.user_id)
        self.assertIsNotNone(collection["signed_at"])

    def test_publish_freezes_dicts_computes_hash_version(self) -> None:
        rule = self._rule("asset-review-freeze-v1")
        with get_conn() as conn:
            collection_id, candidate_ids, payload = self._create_imported_collection(conn, rules=[rule])
            self._review(conn, collection_id, candidate_ids, "approved")
            self._sign(conn, collection_id)
            result = self._publish(conn, collection_id)
            self._capture_asset_identity(conn, collection_id)
            conn.commit()

        expected_hash = compute_asset_content_hash(
            rules={"asset-review-freeze-v1": rule},
            dictionaries=payload["dictionaries"],
        )
        self.assertEqual(result["version"], "1")
        self.assertEqual(result["content_hash"], expected_hash)
        with get_conn() as conn:
            collection = fetch_one(
                conn,
                "SELECT status, version, content_hash, asset_doc_id, clinical_dictionaries_json FROM rule_collections WHERE collection_id = %s",
                (collection_id,),
            )
        self.assertEqual(collection["status"], "published")
        self.assertEqual(collection["version"], "1")
        self.assertEqual(collection["content_hash"], expected_hash)
        self.assertTrue(collection["asset_doc_id"])
        self.assertEqual(loads_json(collection["clinical_dictionaries_json"], {}), payload["dictionaries"])

    def test_publish_writes_kb_doc_id_from_sourceref(self) -> None:
        with get_conn() as conn:
            collection_id, candidate_ids, _payload = self._create_imported_collection(
                conn,
                rules=[self._rule("asset-review-source-v1")],
            )
            self._review(conn, collection_id, candidate_ids, "approved")
            self._sign(conn, collection_id)
            self._publish(conn, collection_id)
            self._capture_asset_identity(conn, collection_id)
            conn.commit()

        with get_conn() as conn:
            source = fetch_one(
                conn,
                """
                SELECT ras.kb_doc_id, ras.source_text
                FROM rule_asset_sources ras
                JOIN rule_assets ra ON ra.rule_id = ras.rule_id
                WHERE ra.collection_id = %s
                """,
                (collection_id,),
            )
        self.assertEqual(source["kb_doc_id"], self.source_doc_id)
        self.assertIn("PPI guideline source quote", source["source_text"])

    def test_republish_same_content_is_idempotent_same_version(self) -> None:
        with get_conn() as conn:
            collection_id, candidate_ids, _payload = self._create_imported_collection(
                conn,
                rules=[self._rule("asset-review-idempotent-v1")],
            )
            self._review(conn, collection_id, candidate_ids, "approved")
            self._sign(conn, collection_id)
            first = self._publish(conn, collection_id)
            second = self._publish(conn, collection_id, candidate_ids)
            self._capture_asset_identity(conn, collection_id)
            conn.commit()

        self.assertEqual(first["published_count"], 1)
        self.assertEqual(second["published_count"], 0)
        self.assertEqual(second["version"], first["version"])
        self.assertEqual(second["content_hash"], first["content_hash"])

    def test_publish_rejected_when_dict_keyset_incomplete(self) -> None:
        dictionaries = self._dictionaries()
        dictionaries.pop("ddi_catalog")
        with get_conn() as conn:
            collection_id, candidate_ids, _payload = self._create_imported_collection(conn, dictionaries=dictionaries)
            self._review(conn, collection_id, candidate_ids, "approved")
            self._sign(conn, collection_id)
            with self.assertRaisesRegex(ValueError, "ASSET_DICTIONARIES_INCOMPLETE"):
                self._publish(conn, collection_id)
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
