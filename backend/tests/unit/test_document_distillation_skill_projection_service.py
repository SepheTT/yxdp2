from __future__ import annotations

import json
import re
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app.core.database import execute, fetch_one, get_conn, utc_now_iso
from app.retrieval.pg_fts import get_retrieval_chunks_table
from app.services.document_distillation_lifecycle_service import (
    activate_version,
    create_document,
    list_versions,
    mark_in_review,
    register_version,
    resolve_chat_context,
    validate_pinned_context,
)
from app.services.document_distillation_repair_service import (
    approve_and_activate_repair_revision,
    create_repair_revision,
    refresh_existing_skill_projection_after_repair,
)
from app.services.document_distillation_skill_projection_service import (
    project_current_version_to_skill_kb,
    projected_chunk_id,
)
from app.services.knowledge_item_service import canonical_hash, compute_item_hash, dumps_json, quote_hash


class DocumentDistillationSkillProjectionServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.conn_ctx = get_conn()
        self.conn = self.conn_ctx.__enter__()
        self.token = uuid.uuid4().hex
        self.now = utc_now_iso()
        self.collection_id = f"phase-c-test-{self.token}"
        execute(
            self.conn,
            """INSERT INTO knowledge_item_collections(
              collection_id,collection_name,domain,knowledge_scope,status,content_hash,stale,owner_user_id,created_at,updated_at
            ) VALUES(%s,%s,'pharmacy','document_distillation','in_review',%s,false,'phase-c-owner',%s,%s)""",
            (self.collection_id, self.collection_id, f"hash-{self.token}", self.now, self.now),
        )
        self.document = create_document(
            self.conn,
            title="Phase C guideline",
            owner_user_id="phase-c-owner",
            source_authority="phase-c-test",
            logical_source_key=self.token,
        )
        self.version = register_version(
            self.conn,
            document_id=self.document["document_id"],
            run_id=f"phase-c-run-{self.token}",
            collection_id=self.collection_id,
            source_manifest_id=f"phase-c-manifest-{self.token}",
            source_file_sha256=f"sha256:{self.token}",
            coverage_complete=True,
            created_by="phase-c-owner",
        )
        self.item_id, self.source_ref = self._insert_consumable(self.collection_id, self.version["source_manifest_id"], "v1")
        mark_in_review(self.conn, self.document["document_id"], self.version["version_id"], actor="phase-c-owner")
        activate_version(self.conn, self.document["document_id"], self.version["version_id"], actor="phase-c-owner", reason="phase-c")

    def tearDown(self) -> None:
        self.conn.rollback()
        self.conn_ctx.__exit__(None, None, None)

    def _insert_consumable(self, collection_id: str, manifest_id: str, suffix: str) -> tuple[str, dict]:
        item_id = f"phase-c-item-{self.token}-{suffix}"
        capsule_id = f"phase-c-capsule-{self.token}-{suffix}"
        quote = "Verified monitoring evidence for the Phase C projection test."
        ref = {
            "doc_id": f"phase-c-source-{self.token}",
            "doc_title": "Phase C source",
            "source_chunk_id": f"phase-c-source-chunk-{self.token}-{suffix}",
            "page_no": 7,
            "paragraph_id": f"phase-c-paragraph-{self.token}-{suffix}",
            "section": "monitoring",
            "quote_text": quote,
            "quote_hash": quote_hash(quote),
            "owner_type": "recommendation",
            "owner_id": item_id,
            "source_type": "guideline",
        }
        execute(
            self.conn,
            """INSERT INTO evidence_capsules(
              capsule_id,collection_id,source_doc_id,source_doc_type,source_title,page_no,section,source_chunk_id,
              quote_text,quote_hash,owner_type,owner_id,paragraph_id,source_type,extraction_status,review_status,created_at,updated_at
            ) VALUES(%s,%s,%s,'guideline','Phase C source',7,'monitoring',%s,%s,%s,'recommendation',%s,%s,
              'guideline','ok','approved',%s,%s)""",
            (capsule_id, collection_id, ref["doc_id"], ref["source_chunk_id"], quote, ref["quote_hash"], item_id, ref["paragraph_id"], self.now, self.now),
        )
        item = {
            "item_id": item_id,
            "item_type": "recommendation",
            "subject_json": dumps_json({"topic": "monitoring"}),
            "claim_text": "Monitor the patient during treatment.",
            "normalized_payload_json": dumps_json({}),
            "applicability_json": dumps_json({}),
            "condition_expression_json": dumps_json({}),
            "required_facts_json": dumps_json([]),
            "source_refs_json": dumps_json([ref]),
            "source_refs_hash": canonical_hash([ref]),
            "evidence_grade": "test",
            "alert_level": "info",
        }
        item["item_hash"] = compute_item_hash(item)
        execute(
            self.conn,
            """INSERT INTO knowledge_items(
              item_id,collection_id,source_doc_id,source_authority,source_manifest_id,stable_item_key,item_type,subject_json,
              claim_text,normalized_payload_json,applicability_json,condition_expression_json,required_facts_json,
              evidence_grade,alert_level,source_refs_json,source_refs_hash,item_hash,evidence_capsule_ids_json,
              max_execution_class,usage_tags_json,runtime_projection_json,review_status,normalization_status,stale,created_at,updated_at
            ) VALUES(%s,%s,%s,'phase-c-test',%s,%s,'recommendation',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
              'support_only',%s,%s,'approved','complete',false,%s,%s)""",
            (
                item_id,
                collection_id,
                ref["doc_id"],
                manifest_id,
                f"phase-c-stable-{self.token}-{suffix}",
                item["subject_json"],
                item["claim_text"],
                item["normalized_payload_json"],
                item["applicability_json"],
                item["condition_expression_json"],
                item["required_facts_json"],
                item["evidence_grade"],
                item["alert_level"],
                item["source_refs_json"],
                item["source_refs_hash"],
                item["item_hash"],
                dumps_json([capsule_id]),
                dumps_json(["source_rag"]),
                dumps_json({}),
                self.now,
                self.now,
            ),
        )
        return item_id, ref

    def test_projection_is_deterministic_searchable_and_idempotent(self) -> None:
        dry_run = project_current_version_to_skill_kb(
            self.conn,
            document_id=self.document["document_id"],
            version_id=self.version["version_id"],
            apply=False,
        )
        self.assertEqual("ready", dry_run["status"])
        self.assertEqual(1, dry_run["item_count"])
        self.assertEqual(1, dry_run["chunk_count"])
        self.assertIsNone(fetch_one(self.conn, "SELECT doc_id FROM kb_documents WHERE doc_id=%s", (dry_run["projected_kb_doc_id"],)))

        applied = project_current_version_to_skill_kb(
            self.conn,
            document_id=self.document["document_id"],
            version_id=self.version["version_id"],
            apply=True,
        )
        self.assertEqual("searchable", applied["status"])
        expected_chunk_id = projected_chunk_id(self.version["version_id"], self.item_id, self.source_ref)
        chunk = fetch_one(self.conn, "SELECT * FROM kb_chunks WHERE doc_id=%s", (applied["projected_kb_doc_id"],))
        self.assertEqual(expected_chunk_id, chunk["kb_chunk_id"])
        self.assertEqual(7, chunk["page_no"])
        document = fetch_one(self.conn, "SELECT * FROM kb_documents WHERE doc_id=%s", (applied["projected_kb_doc_id"],))
        self.assertTrue(document["is_searchable"])
        self.assertEqual("distillation", document["source_channel"])
        table_name = get_retrieval_chunks_table()
        retrieval = fetch_one(
            self.conn,
            f"SELECT chunk_id,page_no,is_searchable FROM {table_name} WHERE doc_id=%s AND source_scope='kb'",
            (applied["projected_kb_doc_id"],),
        )
        self.assertEqual(expected_chunk_id, retrieval["chunk_id"])
        self.assertEqual(7, retrieval["page_no"])
        self.assertTrue(retrieval["is_searchable"])

        repeated = project_current_version_to_skill_kb(
            self.conn,
            document_id=self.document["document_id"],
            version_id=self.version["version_id"],
            apply=True,
        )
        self.assertTrue(repeated["already_applied"])

    def test_repair_invalidates_old_projection_refreshes_existing_projection_and_expires_chat(self) -> None:
        projected = project_current_version_to_skill_kb(
            self.conn,
            document_id=self.document["document_id"],
            version_id=self.version["version_id"],
            apply=True,
        )
        old_context = resolve_chat_context(self.conn, self.document["document_id"])
        session_id = f"repair-session-{self.token}"
        message_id = f"repair-message-{self.token}"
        case_id = f"repair-case-{self.token}"
        execute(self.conn, "INSERT INTO chat_sessions(session_id,title,user_id,status,created_at,updated_at) VALUES(%s,'repair','phase-c-owner','active',%s,%s)", (session_id, self.now, self.now))
        execute(self.conn, "INSERT INTO chat_messages(message_id,session_id,seq,role,message_type,content,created_at) VALUES(%s,%s,1,'assistant','text','answer',%s)", (message_id, session_id, self.now))
        execute(
            self.conn,
            """INSERT INTO document_distillation_remediation_cases(
              case_id,run_id,collection_id,version_id,chat_session_id,chat_message_id,case_type,triage_action,status,
              item_ids_json,context_json,note,reported_by,created_at,updated_at
            ) VALUES(%s,%s,%s,%s,%s,%s,'knowledge_claim_incorrect','knowledge_repair','deferred_for_repair',%s,%s,'','phase-c-owner',%s,%s)""",
            (case_id, self.version["run_id"], self.collection_id, self.version["version_id"], session_id, message_id, dumps_json([self.item_id]), dumps_json({"source_manifest_id": self.version["source_manifest_id"]}), self.now, self.now),
        )
        revision = create_repair_revision(
            self.conn,
            case_id=case_id,
            proposal={"repair_type":"claim_correction","target_item_id":self.item_id,"claim_text":"Corrected monitoring statement.","source_refs":[self.source_ref]},
            user_id="author",
        )
        activation = approve_and_activate_repair_revision(
            self.conn,
            revision["repair_revision_id"],
            user_id="independent-reviewer",
        )
        projection_row = fetch_one(self.conn, "SELECT is_searchable FROM kb_documents WHERE doc_id=%s", (projected["projected_kb_doc_id"],))
        self.assertFalse(projection_row["is_searchable"])
        with self.assertRaisesRegex(ValueError, "document_context_content_hash_mismatch"):
            validate_pinned_context(self.conn, old_context)
        refreshed = refresh_existing_skill_projection_after_repair(self.conn, activation)
        self.assertEqual("searchable", refreshed["projection_status"])
        self.assertTrue(fetch_one(self.conn, "SELECT is_searchable FROM kb_documents WHERE doc_id=%s", (projected["projected_kb_doc_id"],))["is_searchable"])
        listed = list_versions(self.conn, self.document["document_id"])
        self.assertEqual("searchable", listed[0]["projection_status"])

    def test_semantic_failure_preserves_searchable_pg_projection(self) -> None:
        lexical_health = {
            "retrieval_mode": "lexical_only",
            "semantic_ready": False,
            "embedding_identity": "sha256:test",
            "expected_vector_count": 1,
            "actual_vector_count": 0,
            "embedding_status": "vectors_unavailable",
        }
        with patch(
            "app.services.document_distillation_skill_projection_service.distilled_vector_health",
            return_value=lexical_health,
        ), patch(
            "app.services.document_distillation_skill_projection_service.upsert_distilled_semantic_chunks",
            return_value={
                "semantic_ready": False,
                "written_count": 0,
                "embedding_status": "timeout",
            },
        ):
            result = project_current_version_to_skill_kb(
                self.conn,
                document_id=self.document["document_id"],
                version_id=self.version["version_id"],
                apply=True,
            )

        self.assertEqual("searchable", result["status"])
        self.assertEqual("lexical_only", result["retrieval_mode"])
        self.assertEqual("timeout", result["embedding_status"])
        document = fetch_one(
            self.conn,
            "SELECT index_status,is_searchable FROM kb_documents WHERE doc_id=%s",
            (result["projected_kb_doc_id"],),
        )
        self.assertEqual("success", document["index_status"])
        self.assertTrue(document["is_searchable"])

    def test_existing_pg_projection_backfills_vectors_without_rewriting_pg(self) -> None:
        first = project_current_version_to_skill_kb(
            self.conn,
            document_id=self.document["document_id"],
            version_id=self.version["version_id"],
            apply=True,
        )
        lexical_health = {
            "retrieval_mode": "lexical_only",
            "semantic_ready": False,
            "embedding_identity": "sha256:test",
            "expected_vector_count": 1,
            "actual_vector_count": 0,
            "embedding_status": "vectors_unavailable",
        }
        hybrid_health = {
            **lexical_health,
            "retrieval_mode": "hybrid",
            "semantic_ready": True,
            "actual_vector_count": 1,
            "embedding_status": "remote_ok",
        }
        with patch(
            "app.services.document_distillation_skill_projection_service.distilled_vector_health",
            side_effect=[lexical_health, hybrid_health],
        ), patch(
            "app.services.document_distillation_skill_projection_service.upsert_distilled_semantic_chunks",
            return_value={
                "semantic_ready": True,
                "written_count": 1,
                "embedding_status": "remote_ok",
            },
        ) as upsert:
            backfilled = project_current_version_to_skill_kb(
                self.conn,
                document_id=self.document["document_id"],
                version_id=self.version["version_id"],
                apply=True,
            )

        self.assertEqual(first["projected_kb_doc_id"], backfilled["projected_kb_doc_id"])
        self.assertEqual("hybrid", backfilled["retrieval_mode"])
        self.assertTrue(backfilled["semantic_ready"])
        self.assertTrue(backfilled["writes_qdrant"])
        self.assertFalse(backfilled["already_applied"])
        upsert.assert_called_once()

        with patch(
            "app.services.document_distillation_skill_projection_service.distilled_vector_health",
            return_value=hybrid_health,
        ), patch(
            "app.services.document_distillation_skill_projection_service.upsert_distilled_semantic_chunks"
        ) as no_upsert:
            repeated = project_current_version_to_skill_kb(
                self.conn,
                document_id=self.document["document_id"],
                version_id=self.version["version_id"],
                apply=True,
            )
        self.assertTrue(repeated["already_applied"])
        no_upsert.assert_not_called()

    def test_version_summary_uses_live_vector_health(self) -> None:
        project_current_version_to_skill_kb(
            self.conn,
            document_id=self.document["document_id"],
            version_id=self.version["version_id"],
            apply=True,
        )
        with patch(
            "app.retrieval.vector_qdrant.distilled_vector_health",
            return_value={
                "retrieval_mode": "hybrid",
                "semantic_ready": True,
                "embedding_identity": "sha256:test",
                "expected_vector_count": 1,
                "actual_vector_count": 1,
                "embedding_status": "remote_ok",
            },
        ):
            hybrid = list_versions(self.conn, self.document["document_id"])[0]
        with patch(
            "app.retrieval.vector_qdrant.distilled_vector_health",
            return_value={
                "retrieval_mode": "lexical_only",
                "semantic_ready": False,
                "embedding_identity": "sha256:test",
                "expected_vector_count": 1,
                "actual_vector_count": None,
                "embedding_status": "vectors_unavailable",
            },
        ):
            degraded = list_versions(self.conn, self.document["document_id"])[0]
        self.assertEqual("hybrid", hybrid["retrieval_mode"])
        self.assertEqual("lexical_only", degraded["retrieval_mode"])

    def test_index_failure_persists_a_non_searchable_projection(self) -> None:
        with patch(
            "app.services.document_distillation_skill_projection_service.upsert_retrieval_chunks",
            side_effect=RuntimeError("index down"),
        ):
            result = project_current_version_to_skill_kb(
                self.conn,
                document_id=self.document["document_id"],
                version_id=self.version["version_id"],
                apply=True,
            )
        self.assertEqual("failed", result["status"])
        document = fetch_one(self.conn, "SELECT * FROM kb_documents WHERE doc_id=%s", (result["projected_kb_doc_id"],))
        self.assertFalse(document["is_searchable"])
        self.assertEqual("failed", document["index_status"])
        table_name = get_retrieval_chunks_table()
        row = fetch_one(self.conn, f"SELECT COUNT(*) AS n FROM {table_name} WHERE doc_id=%s AND is_searchable=TRUE", (result["projected_kb_doc_id"],))
        self.assertEqual(0, row["n"])

        second_collection = f"phase-c-failed-rollback-v2-{self.token}"
        execute(
            self.conn,
            """INSERT INTO knowledge_item_collections(
              collection_id,collection_name,domain,knowledge_scope,status,content_hash,stale,owner_user_id,created_at,updated_at
            ) VALUES(%s,%s,'pharmacy','document_distillation','in_review',%s,false,'phase-c-owner',%s,%s)""",
            (second_collection, second_collection, f"failed-rollback-v2-{self.token}", self.now, self.now),
        )
        second = register_version(
            self.conn,
            document_id=self.document["document_id"],
            run_id=f"phase-c-failed-rollback-v2-{self.token}",
            collection_id=second_collection,
            source_manifest_id=f"phase-c-failed-rollback-v2-{self.token}",
            source_file_sha256=f"sha256:failed-rollback-v2-{self.token}",
            coverage_complete=True,
            parent_version_id=self.version["version_id"],
            created_by="phase-c-owner",
        )
        self._insert_consumable(second_collection, second["source_manifest_id"], "failed-rollback-v2")
        mark_in_review(self.conn, self.document["document_id"], second["version_id"], actor="phase-c-owner")
        activate_version(
            self.conn,
            self.document["document_id"],
            second["version_id"],
            actor="phase-c-owner",
            reason="failed projection lifecycle isolation",
            expected_current_version_id=self.version["version_id"],
        )
        activate_version(
            self.conn,
            self.document["document_id"],
            self.version["version_id"],
            actor="phase-c-owner",
            reason="rollback keeps failed projection disabled",
            expected_current_version_id=second["version_id"],
            action="rollback",
        )
        restored_version = fetch_one(
            self.conn,
            "SELECT lifecycle_status FROM distilled_document_versions WHERE version_id=%s",
            (self.version["version_id"],),
        )
        failed_projection = fetch_one(self.conn, "SELECT is_searchable FROM kb_documents WHERE doc_id=%s", (result["projected_kb_doc_id"],))
        self.assertEqual("current", restored_version["lifecycle_status"])
        self.assertFalse(failed_projection["is_searchable"])

    def test_quote_hash_mismatch_is_rejected_before_projection(self) -> None:
        bad_ref = {**self.source_ref, "quote_hash": "sha256:bad"}
        with patch(
            "app.services.document_distillation_skill_projection_service.build_approved_source_grounding_candidates",
            return_value=[{"item_id": self.item_id, "claim_text": "Monitor the patient.", "source_refs": [bad_ref]}],
        ):
            with self.assertRaisesRegex(ValueError, "distilled_skill_projection_quote_hash_mismatch"):
                project_current_version_to_skill_kb(
                    self.conn,
                    document_id=self.document["document_id"],
                    version_id=self.version["version_id"],
                    apply=True,
                )

    def test_projection_drift_disables_existing_projection(self) -> None:
        projected = project_current_version_to_skill_kb(
            self.conn,
            document_id=self.document["document_id"],
            version_id=self.version["version_id"],
            apply=True,
        )
        execute(self.conn, "UPDATE kb_chunks SET chunk_text='tampered' WHERE doc_id=%s", (projected["projected_kb_doc_id"],))
        result = project_current_version_to_skill_kb(
            self.conn,
            document_id=self.document["document_id"],
            version_id=self.version["version_id"],
            apply=True,
        )
        self.assertEqual("failed", result["status"])
        self.assertEqual("projection_drift", result["error_code"])
        document = fetch_one(self.conn, "SELECT index_status,is_searchable FROM kb_documents WHERE doc_id=%s", (projected["projected_kb_doc_id"],))
        self.assertEqual("failed", document["index_status"])
        self.assertFalse(document["is_searchable"])
        table_name = get_retrieval_chunks_table()
        searchable = fetch_one(
            self.conn,
            f"SELECT COUNT(*) AS n FROM {table_name} WHERE doc_id=%s AND source_scope='kb' AND is_searchable=TRUE",
            (projected["projected_kb_doc_id"],),
        )
        self.assertEqual(0, searchable["n"])

    def test_supersede_disables_projection_and_rollback_restores_it(self) -> None:
        projected = project_current_version_to_skill_kb(
            self.conn,
            document_id=self.document["document_id"],
            version_id=self.version["version_id"],
            apply=True,
        )
        second_collection = f"phase-c-test-v2-{self.token}"
        execute(
            self.conn,
            """INSERT INTO knowledge_item_collections(
              collection_id,collection_name,domain,knowledge_scope,status,content_hash,stale,owner_user_id,created_at,updated_at
            ) VALUES(%s,%s,'pharmacy','document_distillation','in_review',%s,false,'phase-c-owner',%s,%s)""",
            (second_collection, second_collection, f"hash-v2-{self.token}", self.now, self.now),
        )
        second = register_version(
            self.conn,
            document_id=self.document["document_id"],
            run_id=f"phase-c-run-v2-{self.token}",
            collection_id=second_collection,
            source_manifest_id=f"phase-c-manifest-v2-{self.token}",
            source_file_sha256=f"sha256:v2-{self.token}",
            coverage_complete=True,
            parent_version_id=self.version["version_id"],
            created_by="phase-c-owner",
        )
        self._insert_consumable(second_collection, second["source_manifest_id"], "v2")
        mark_in_review(self.conn, self.document["document_id"], second["version_id"], actor="phase-c-owner")
        activate_version(
            self.conn,
            self.document["document_id"],
            second["version_id"],
            actor="phase-c-owner",
            reason="v2",
            expected_current_version_id=self.version["version_id"],
        )
        old_doc = fetch_one(self.conn, "SELECT is_searchable FROM kb_documents WHERE doc_id=%s", (projected["projected_kb_doc_id"],))
        self.assertFalse(old_doc["is_searchable"])

        activate_version(
            self.conn,
            self.document["document_id"],
            self.version["version_id"],
            actor="phase-c-owner",
            reason="rollback",
            expected_current_version_id=second["version_id"],
            action="rollback",
        )
        restored = fetch_one(self.conn, "SELECT is_searchable FROM kb_documents WHERE doc_id=%s", (projected["projected_kb_doc_id"],))
        self.assertTrue(restored["is_searchable"])


class PhaseCCloseoutArtifactTest(unittest.TestCase):
    def test_committed_closeout_is_source_safe_and_not_overclaimed(self) -> None:
        root = Path(__file__).resolve().parents[3]
        json_path = root / "tasks" / "document-distillation-phase-c-closeout-2026-07-13.json"
        md_path = root / "tasks" / "document-distillation-phase-c-closeout-2026-07-13.md"
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        encoded = json.dumps(payload, ensure_ascii=False) + md_path.read_text(encoding="utf-8")
        self.assertTrue(payload["phase_c_complete"])
        self.assertEqual("internal_user_acceptance_and_targeted_fixes_only", payload["next_action"])
        self.assertEqual(0, payload["safety"]["qdrant_vectors_written"])
        for forbidden in ("quote_text", "quote_excerpt", "claim_text", "claim_excerpt", "source_packet_text"):
            self.assertNotIn(forbidden, encoded)
        self.assertIsNone(re.search(r"/Users/|https?://|Bearer\s+|sk-[A-Za-z0-9]", encoded))


if __name__ == "__main__":
    unittest.main()
