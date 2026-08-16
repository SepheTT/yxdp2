from __future__ import annotations

import unittest
import uuid
import threading
import time
from unittest.mock import patch

from app.core.database import execute, fetch_one, get_conn, utc_now_iso
from app.services.document_distillation_lifecycle_service import (
    activate_version, archive_version, create_document, list_events,
    mark_in_review, register_version, resolve_chat_context, resolve_document_set_chat_context,
    reconcile_reuploaded_source_document,
    upgrade_legacy_document_set_context, upgrade_legacy_pinned_context,
    validate_document_set_context, validate_pinned_context,
)
from app.services.knowledge_item_service import canonical_hash, compute_item_hash, dumps_json, quote_hash


class DocumentDistillationLifecycleServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.conn_ctx = get_conn()
        self.conn = self.conn_ctx.__enter__()
        self.token = uuid.uuid4().hex
        self.collection_id = f"phase-b-test-{self.token}"
        now = utc_now_iso()
        execute(self.conn, """INSERT INTO knowledge_item_collections(collection_id,collection_name,domain,knowledge_scope,status,content_hash,stale,owner_user_id,created_at,updated_at)
          VALUES(%s,%s,'pharmacy','document_distillation','in_review',%s,false,'test',%s,%s)""", (self.collection_id, self.collection_id, f"hash-{self.token}", now, now))

    def tearDown(self) -> None:
        self.conn.rollback()
        self.conn_ctx.__exit__(None, None, None)

    def _document_and_version(self):
        document = create_document(self.conn, title="Test guideline", owner_user_id="test", source_authority="test", logical_source_key=self.token)
        version = register_version(self.conn, document_id=document["document_id"], run_id=f"run-{self.token}", collection_id=self.collection_id,
            source_manifest_id=f"manifest-{self.token}", source_file_sha256=f"sha256:{self.token}", coverage_complete=True, created_by="test")
        return document, version

    def _reupload_pair(self) -> tuple[dict, str, str, str]:
        file_hash = f"reupload-{self.token}"
        old_file_id = f"old-file-{self.token}"
        new_file_id = f"new-file-{self.token}"
        old_doc_id = f"old-kb-{self.token}"
        new_doc_id = f"new-kb-{self.token}"
        now = utc_now_iso()
        for file_id, lifecycle in ((old_file_id, "deleted"), (new_file_id, "active")):
            execute(
                self.conn,
                """INSERT INTO files(
                     file_id,original_name,stored_path,storage_backend,storage_key,
                     storage_status,file_sha256,file_size_bytes,uploaded_by,created_at,
                     visibility_scope,owner_user_id,source_channel,lifecycle_status)
                   VALUES(%s,'guideline.pdf',%s,'local',%s,'available',%s,10,'test',%s,
                     'user','test','library_upload',%s)""",
                (file_id, f"/tmp/{file_id}.pdf", f"tests/{file_id}.pdf", file_hash, now, lifecycle),
            )
        for doc_id, file_id, searchable in (
            (old_doc_id, old_file_id, False),
            (new_doc_id, new_file_id, True),
        ):
            execute(
                self.conn,
                """INSERT INTO kb_documents(
                     doc_id,doc_title,doc_type,version_label,source_file_id,
                     upload_status,parse_status,index_status,created_at,
                     visibility_scope,owner_user_id,source_channel,is_searchable)
                   VALUES(%s,'Guideline','guideline','uploaded',%s,
                     'success','success','success',%s,'user','test','library_upload',%s)""",
                (doc_id, file_id, now, searchable),
            )
        document = create_document(
            self.conn,
            title="Guideline",
            owner_user_id="test",
            source_authority="upload",
            logical_source_key=f"source-file:{file_hash}",
            source_document_id=old_doc_id,
        )
        return document, old_doc_id, new_doc_id, file_hash

    def test_verified_reupload_rebind_is_exact_and_idempotent(self) -> None:
        document, old_doc_id, new_doc_id, file_hash = self._reupload_pair()

        receipt = reconcile_reuploaded_source_document(
            self.conn,
            new_source_document_id=new_doc_id,
        )

        self.assertEqual("rebound", receipt["status"])
        self.assertEqual(document["document_id"], receipt["document_id"])
        self.assertEqual(old_doc_id, receipt["old_source_document_id"])
        self.assertEqual(new_doc_id, receipt["new_source_document_id"])
        self.assertEqual(file_hash, receipt["source_file_sha256"])
        rebound = fetch_one(
            self.conn,
            "SELECT source_document_id FROM distilled_documents WHERE document_id=%s",
            (document["document_id"],),
        )
        self.assertEqual(new_doc_id, rebound["source_document_id"])
        repeated = reconcile_reuploaded_source_document(
            self.conn,
            new_source_document_id=new_doc_id,
        )
        self.assertEqual("already_bound", repeated["status"])
        self.assertEqual(receipt["new_file_id"], repeated["old_file_id"])
        self.assertEqual(receipt["new_file_id"], repeated["new_file_id"])

        register_version(
            self.conn,
            document_id=document["document_id"],
            run_id=f"already-bound-run-{self.token}",
            collection_id=self.collection_id,
            source_manifest_id=f"already-bound-manifest-{self.token}",
            source_file_sha256=file_hash,
            coverage_complete=True,
            created_by="test",
        )
        pinned = reconcile_reuploaded_source_document(
            self.conn,
            new_source_document_id=new_doc_id,
        )
        self.assertEqual("version_pinned", pinned["status"])
        self.assertEqual(receipt["new_file_id"], pinned["old_file_id"])

    def test_any_existing_version_pins_reupload_binding(self) -> None:
        document, old_doc_id, new_doc_id, _file_hash = self._reupload_pair()
        register_version(
            self.conn,
            document_id=document["document_id"],
            run_id=f"reupload-run-{self.token}",
            collection_id=self.collection_id,
            source_manifest_id=f"reupload-manifest-{self.token}",
            source_file_sha256=f"reupload-{self.token}",
            coverage_complete=True,
            created_by="test",
        )

        receipt = reconcile_reuploaded_source_document(
            self.conn,
            new_source_document_id=new_doc_id,
        )

        self.assertEqual("version_pinned", receipt["status"])
        unchanged = fetch_one(
            self.conn,
            "SELECT source_document_id FROM distilled_documents WHERE document_id=%s",
            (document["document_id"],),
        )
        self.assertEqual(old_doc_id, unchanged["source_document_id"])

    def test_reupload_rebind_fails_closed_for_multiple_authorities(self) -> None:
        document, old_doc_id, new_doc_id, file_hash = self._reupload_pair()
        create_document(
            self.conn,
            title="Guideline",
            owner_user_id="test",
            source_authority="another-authority",
            logical_source_key=f"source-file:{file_hash}",
            source_document_id=old_doc_id,
        )

        receipt = reconcile_reuploaded_source_document(
            self.conn,
            new_source_document_id=new_doc_id,
        )

        self.assertEqual("ambiguous", receipt["status"])
        unchanged = fetch_one(
            self.conn,
            "SELECT source_document_id FROM distilled_documents WHERE document_id=%s",
            (document["document_id"],),
        )
        self.assertEqual(old_doc_id, unchanged["source_document_id"])

    def test_reupload_rebind_requires_deleted_old_file(self) -> None:
        document, old_doc_id, new_doc_id, _file_hash = self._reupload_pair()
        execute(
            self.conn,
            "UPDATE files SET lifecycle_status='archived' WHERE file_id=%s",
            (f"old-file-{self.token}",),
        )

        receipt = reconcile_reuploaded_source_document(
            self.conn,
            new_source_document_id=new_doc_id,
        )

        self.assertEqual("identity_mismatch", receipt["status"])
        unchanged = fetch_one(
            self.conn,
            "SELECT source_document_id FROM distilled_documents WHERE document_id=%s",
            (document["document_id"],),
        )
        self.assertEqual(old_doc_id, unchanged["source_document_id"])

    def test_reupload_rebind_requires_exact_owner_scope_channel_and_hash(self) -> None:
        document, old_doc_id, new_doc_id, file_hash = self._reupload_pair()
        new_file_id = f"new-file-{self.token}"
        mutations = (
            ("owner_user_id", "another-owner", "no_candidate"),
            ("visibility_scope", "system", "identity_mismatch"),
            ("source_channel", "chat_upload", "identity_mismatch"),
            ("file_sha256", f"different-{file_hash}", "no_candidate"),
        )
        original = {
            "owner_user_id": "test",
            "visibility_scope": "user",
            "source_channel": "library_upload",
            "file_sha256": file_hash,
        }
        for column, drifted, expected_status in mutations:
            with self.subTest(column=column):
                execute(
                    self.conn,
                    f"UPDATE files SET {column}=%s WHERE file_id=%s",
                    (drifted, new_file_id),
                )
                receipt = reconcile_reuploaded_source_document(
                    self.conn,
                    new_source_document_id=new_doc_id,
                )
                self.assertEqual(expected_status, receipt["status"])
                execute(
                    self.conn,
                    f"UPDATE files SET {column}=%s WHERE file_id=%s",
                    (original[column], new_file_id),
                )
        unchanged = fetch_one(
            self.conn,
            "SELECT source_document_id FROM distilled_documents WHERE document_id=%s",
            (document["document_id"],),
        )
        self.assertEqual(old_doc_id, unchanged["source_document_id"])

    def test_reupload_rebind_refuses_competing_active_file(self) -> None:
        document, old_doc_id, new_doc_id, file_hash = self._reupload_pair()
        competing_file_id = f"competing-file-{self.token}"
        competing_doc_id = f"competing-kb-{self.token}"
        now = utc_now_iso()
        execute(
            self.conn,
            """INSERT INTO files(
                 file_id,original_name,stored_path,storage_backend,storage_key,
                 storage_status,file_sha256,file_size_bytes,uploaded_by,created_at,
                 visibility_scope,owner_user_id,source_channel,lifecycle_status)
               VALUES(%s,'guideline-copy.pdf',%s,'local',%s,'available',%s,10,'test',%s,
                 'user','test','library_upload','active')""",
            (
                competing_file_id,
                f"/tmp/{competing_file_id}.pdf",
                f"tests/{competing_file_id}.pdf",
                file_hash,
                now,
            ),
        )
        execute(
            self.conn,
            """INSERT INTO kb_documents(
                 doc_id,doc_title,doc_type,version_label,source_file_id,
                 upload_status,parse_status,index_status,created_at,
                 visibility_scope,owner_user_id,source_channel,is_searchable)
               VALUES(%s,'Copy','guideline','uploaded',%s,
                 'success','success','success',%s,'user','test','library_upload',TRUE)""",
            (competing_doc_id, competing_file_id, now),
        )

        receipt = reconcile_reuploaded_source_document(
            self.conn,
            new_source_document_id=new_doc_id,
        )

        self.assertEqual("active_owner_conflict", receipt["status"])
        unchanged = fetch_one(
            self.conn,
            "SELECT source_document_id FROM distilled_documents WHERE document_id=%s",
            (document["document_id"],),
        )
        self.assertEqual(old_doc_id, unchanged["source_document_id"])

    def test_reupload_reconciliation_sql_error_is_savepoint_isolated(self) -> None:
        _document, _old_doc_id, new_doc_id, _file_hash = self._reupload_pair()
        with patch(
            "app.services.document_distillation_lifecycle_service.fetch_all",
            side_effect=RuntimeError("synthetic reconciliation failure"),
        ):
            receipt = reconcile_reuploaded_source_document(
                self.conn,
                new_source_document_id=new_doc_id,
            )

        self.assertEqual("error_isolated", receipt["status"])
        self.assertEqual(1, fetch_one(self.conn, "SELECT 1 AS ok")["ok"])

    def _insert_consumable(self, collection_id: str, manifest_id: str, suffix: str = "") -> None:
        now = utc_now_iso()
        item_id = f"item-{self.token}{suffix}"
        capsule_id = f"capsule-{self.token}{suffix}"
        quote = "Verified source statement for lifecycle integration testing."
        ref = {
            "doc_id": f"doc-{self.token}", "doc_title": "Test source", "source_chunk_id": f"chunk-{self.token}{suffix}",
            "page_no": 1, "paragraph_id": f"paragraph-{self.token}{suffix}", "section": "1",
            "quote_text": quote, "quote_hash": quote_hash(quote), "owner_type": "recommendation",
            "owner_id": item_id, "source_type": "guideline",
        }
        execute(self.conn, """INSERT INTO evidence_capsules(
          capsule_id,collection_id,source_doc_id,source_doc_type,source_title,page_no,section,source_chunk_id,
          quote_text,quote_hash,owner_type,owner_id,paragraph_id,source_type,extraction_status,review_status,created_at,updated_at)
          VALUES(%s,%s,%s,'guideline','Test source',1,'1',%s,%s,%s,'recommendation',%s,%s,'guideline','ok','approved',%s,%s)""",
          (capsule_id, collection_id, ref["doc_id"], ref["source_chunk_id"], quote, ref["quote_hash"], item_id, ref["paragraph_id"], now, now))
        item = {
            "item_id": item_id, "item_type": "recommendation", "subject_json": dumps_json({"topic": "test"}),
            "claim_text": "Test lifecycle claim", "normalized_payload_json": dumps_json({}),
            "applicability_json": dumps_json({}), "condition_expression_json": dumps_json({}),
            "required_facts_json": dumps_json([]), "source_refs_json": dumps_json([ref]),
            "source_refs_hash": canonical_hash([ref]), "evidence_grade": "test", "alert_level": "info",
        }
        item["item_hash"] = compute_item_hash(item)
        execute(self.conn, """INSERT INTO knowledge_items(
          item_id,collection_id,source_doc_id,source_authority,source_manifest_id,stable_item_key,item_type,subject_json,
          claim_text,normalized_payload_json,applicability_json,condition_expression_json,required_facts_json,
          evidence_grade,alert_level,source_refs_json,source_refs_hash,item_hash,evidence_capsule_ids_json,
          max_execution_class,usage_tags_json,runtime_projection_json,review_status,normalization_status,stale,created_at,updated_at)
          VALUES(%s,%s,%s,'test',%s,%s,'recommendation',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'support_only',%s,%s,'approved','complete',false,%s,%s)""",
          (item_id, collection_id, ref["doc_id"], manifest_id, f"stable-{self.token}{suffix}", item["subject_json"],
           item["claim_text"], item["normalized_payload_json"], item["applicability_json"], item["condition_expression_json"],
           item["required_facts_json"], item["evidence_grade"], item["alert_level"], item["source_refs_json"],
           item["source_refs_hash"], item["item_hash"], dumps_json([capsule_id]), dumps_json(["source_rag"]), dumps_json({}), now, now))

    def test_registration_is_deterministic_and_activation_is_atomic(self) -> None:
        document, version = self._document_and_version()
        repeated = register_version(self.conn, document_id=document["document_id"], run_id=f"run-{self.token}", collection_id=self.collection_id,
            source_manifest_id=f"manifest-{self.token}", source_file_sha256=f"sha256:{self.token}", coverage_complete=True, created_by="test")
        self.assertEqual(version["version_id"], repeated["version_id"])
        mark_in_review(self.conn, document["document_id"], version["version_id"], actor="test")
        with patch("app.services.document_distillation_lifecycle_service.build_approved_source_grounding_candidates", return_value=[{"item_id": "ok"}]):
            current = activate_version(self.conn, document["document_id"], version["version_id"], actor="test", reason="pilot")
            context = resolve_chat_context(self.conn, document["document_id"])
            validate_pinned_context(self.conn, context)
        self.assertEqual("current", current["lifecycle_status"])
        self.assertEqual(version["version_id"], context["version_id"])
        self.assertEqual("explicit_document_lexical_v1", context["retrieval_mode"])
        self.assertEqual(version["collection_content_hash"], context["collection_content_hash"])
        self.assertEqual(2, len(list_events(self.conn, document["document_id"])))

    def test_current_version_cannot_be_archived(self) -> None:
        document, version = self._document_and_version()
        mark_in_review(self.conn, document["document_id"], version["version_id"], actor="test")
        with patch("app.services.document_distillation_lifecycle_service.build_approved_source_grounding_candidates", return_value=[{"item_id": "ok"}]):
            activate_version(self.conn, document["document_id"], version["version_id"], actor="test", reason="pilot")
        with self.assertRaisesRegex(ValueError, "current_archive_forbidden"):
            archive_version(self.conn, document["document_id"], version["version_id"], actor="test", reason="no")

    def test_expected_current_guard_fails_closed(self) -> None:
        document, version = self._document_and_version()
        mark_in_review(self.conn, document["document_id"], version["version_id"], actor="test")
        with patch("app.services.document_distillation_lifecycle_service.build_approved_source_grounding_candidates", return_value=[{"item_id": "ok"}]):
            with self.assertRaisesRegex(ValueError, "expected_current_mismatch"):
                activate_version(self.conn, document["document_id"], version["version_id"], actor="test", reason="pilot", expected_current_version_id="wrong")

    def test_second_version_supersedes_without_rebinding_old_session(self) -> None:
        document, first = self._document_and_version()
        mark_in_review(self.conn, document["document_id"], first["version_id"], actor="test")
        with patch("app.services.document_distillation_lifecycle_service.build_approved_source_grounding_candidates", return_value=[{"item_id": "ok"}]):
            activate_version(self.conn, document["document_id"], first["version_id"], actor="test", reason="v1")
            old_context = resolve_chat_context(self.conn, document["document_id"])
            second_collection = f"phase-b-test-v2-{self.token}"
            now = utc_now_iso()
            execute(self.conn, """INSERT INTO knowledge_item_collections(collection_id,collection_name,domain,knowledge_scope,status,content_hash,stale,owner_user_id,created_at,updated_at)
              VALUES(%s,%s,'pharmacy','document_distillation','in_review',%s,false,'test',%s,%s)""", (second_collection, second_collection, f"hash-v2-{self.token}", now, now))
            second = register_version(self.conn, document_id=document["document_id"], run_id=f"run-v2-{self.token}", collection_id=second_collection,
                source_manifest_id=f"manifest-v2-{self.token}", source_file_sha256=f"sha256:v2-{self.token}", coverage_complete=True, parent_version_id=first["version_id"], created_by="test")
            mark_in_review(self.conn, document["document_id"], second["version_id"], actor="test")
            activate_version(self.conn, document["document_id"], second["version_id"], actor="test", reason="v2", expected_current_version_id=first["version_id"])
            with self.assertRaisesRegex(ValueError, "document_version_superseded"):
                validate_pinned_context(self.conn, old_context)

    def test_incomplete_coverage_cannot_enter_review(self) -> None:
        document = create_document(self.conn, title="Blocked", owner_user_id="test", source_authority="test", logical_source_key=f"blocked-{self.token}")
        version = register_version(self.conn, document_id=document["document_id"], run_id=f"blocked-run-{self.token}", collection_id=self.collection_id,
            source_manifest_id=f"blocked-manifest-{self.token}", source_file_sha256=f"sha256:blocked-{self.token}", coverage_complete=False, created_by="test")
        with self.assertRaisesRegex(ValueError, "coverage_blocked"):
            mark_in_review(self.conn, document["document_id"], version["version_id"], actor="test")

    def test_real_consumable_gate_and_rollback_path(self) -> None:
        document, first = self._document_and_version()
        self._insert_consumable(self.collection_id, first["source_manifest_id"], "-v1")
        mark_in_review(self.conn, document["document_id"], first["version_id"], actor="test")
        activate_version(self.conn, document["document_id"], first["version_id"], actor="test", reason="v1")

        second_collection = f"phase-b-real-v2-{self.token}"
        now = utc_now_iso()
        execute(self.conn, """INSERT INTO knowledge_item_collections(collection_id,collection_name,domain,knowledge_scope,status,content_hash,stale,owner_user_id,created_at,updated_at)
          VALUES(%s,%s,'pharmacy','document_distillation','in_review',%s,false,'test',%s,%s)""", (second_collection, second_collection, f"hash-real-v2-{self.token}", now, now))
        second = register_version(self.conn, document_id=document["document_id"], run_id=f"real-v2-{self.token}", collection_id=second_collection,
            source_manifest_id=f"real-manifest-v2-{self.token}", source_file_sha256=f"sha256:real-v2-{self.token}",
            coverage_complete=True, parent_version_id=first["version_id"], created_by="test")
        self._insert_consumable(second_collection, second["source_manifest_id"], "-v2")
        mark_in_review(self.conn, document["document_id"], second["version_id"], actor="test")
        activate_version(self.conn, document["document_id"], second["version_id"], actor="test", reason="v2", expected_current_version_id=first["version_id"])
        rolled_back = activate_version(self.conn, document["document_id"], first["version_id"], actor="test", reason="rollback", expected_current_version_id=second["version_id"], action="rollback")
        self.assertEqual("current", rolled_back["lifecycle_status"])
        statuses = {row["version_id"]: row["lifecycle_status"] for row in self.conn.execute("SELECT version_id,lifecycle_status FROM distilled_document_versions WHERE document_id=%s", (document["document_id"],)).fetchall()}
        self.assertEqual("superseded", statuses[second["version_id"]])
        self.assertIn("rollback", [row["action"] for row in list_events(self.conn, document["document_id"])])

    def test_drift_and_no_consumable_gates_fail_closed(self) -> None:
        document, version = self._document_and_version()
        mark_in_review(self.conn, document["document_id"], version["version_id"], actor="test")
        with self.assertRaisesRegex(ValueError, "no_consumable_items"):
            activate_version(self.conn, document["document_id"], version["version_id"], actor="test", reason="no item")
        execute(self.conn, "UPDATE knowledge_item_collections SET content_hash='drifted' WHERE collection_id=%s", (self.collection_id,))
        with self.assertRaisesRegex(ValueError, "content_hash_drift"):
            activate_version(self.conn, document["document_id"], version["version_id"], actor="test", reason="drift")

    def test_manifest_and_context_drift_fail_closed(self) -> None:
        document, version = self._document_and_version()
        self._insert_consumable(self.collection_id, "wrong-manifest", "-wrong")
        with self.assertRaisesRegex(ValueError, "manifest_drift"):
            mark_in_review(self.conn, document["document_id"], version["version_id"], actor="test")
        execute(self.conn, "UPDATE knowledge_items SET source_manifest_id=%s WHERE collection_id=%s", (version["source_manifest_id"], self.collection_id))
        mark_in_review(self.conn, document["document_id"], version["version_id"], actor="test")
        activate_version(self.conn, document["document_id"], version["version_id"], actor="test", reason="current")
        context = resolve_chat_context(self.conn, document["document_id"])
        context["run_id"] = "forged-run"
        with self.assertRaisesRegex(ValueError, "context_version_mismatch"):
            validate_pinned_context(self.conn, context)

    def test_missing_or_changed_collection_hash_fails_closed(self) -> None:
        document, version = self._document_and_version()
        self._insert_consumable(self.collection_id, version["source_manifest_id"], "-hash")
        mark_in_review(self.conn, document["document_id"], version["version_id"], actor="test")
        activate_version(self.conn, document["document_id"], version["version_id"], actor="test", reason="hash guard")
        context = resolve_chat_context(self.conn, document["document_id"])
        missing = dict(context)
        missing.pop("collection_content_hash")
        with self.assertRaisesRegex(ValueError, "document_context_content_hash_mismatch"):
            validate_pinned_context(self.conn, missing)
        changed = dict(context)
        changed["collection_content_hash"] = "sha256:changed"
        with self.assertRaisesRegex(ValueError, "document_context_content_hash_mismatch"):
            validate_pinned_context(self.conn, changed)

    def test_exact_legacy_context_can_be_upgraded_before_strict_validation(self) -> None:
        document, version = self._document_and_version()
        self._insert_consumable(self.collection_id, version["source_manifest_id"], "-legacy")
        mark_in_review(self.conn, document["document_id"], version["version_id"], actor="test")
        activate_version(self.conn, document["document_id"], version["version_id"], actor="test", reason="legacy")
        current = resolve_chat_context(self.conn, document["document_id"])
        legacy = dict(current)
        legacy.pop("collection_content_hash")

        upgraded = upgrade_legacy_pinned_context(self.conn, legacy)

        self.assertEqual(current["collection_content_hash"], upgraded["collection_content_hash"])
        self.assertEqual(version["version_id"], validate_pinned_context(self.conn, upgraded)["version_id"])
        forged = dict(legacy, run_id="other-run")
        self.assertEqual(forged, upgrade_legacy_pinned_context(self.conn, forged))
        with self.assertRaisesRegex(ValueError, "document_context_version_mismatch"):
            validate_pinned_context(self.conn, forged)

    def test_document_set_legacy_upgrade_preserves_top_level_scope(self) -> None:
        document, version = self._document_and_version()
        self._insert_consumable(self.collection_id, version["source_manifest_id"], "-legacy-set")
        mark_in_review(self.conn, document["document_id"], version["version_id"], actor="test")
        activate_version(self.conn, document["document_id"], version["version_id"], actor="test", reason="legacy-set")
        pinned = resolve_chat_context(self.conn, document["document_id"])
        legacy_entry = dict(pinned)
        legacy_entry.pop("collection_content_hash")
        context = {
            "context_type": "distilled_document_set_qa",
            "documents": [legacy_entry],
            "document_count": 1,
            "retrieval_mode": "explicit_document_set_lexical_v1",
        }

        upgraded = upgrade_legacy_document_set_context(self.conn, context)

        self.assertEqual(context["retrieval_mode"], upgraded["retrieval_mode"])
        self.assertEqual(pinned["document_id"], upgraded["documents"][0]["document_id"])
        self.assertEqual(1, len(validate_document_set_context(self.conn, upgraded)))

    def test_document_set_context_pins_every_version_and_fails_as_a_unit(self) -> None:
        first_document, first_version = self._document_and_version()
        self._insert_consumable(self.collection_id, first_version["source_manifest_id"], "-set-v1")
        mark_in_review(self.conn, first_document["document_id"], first_version["version_id"], actor="test")
        activate_version(self.conn, first_document["document_id"], first_version["version_id"], actor="test", reason="v1")

        second_collection = f"phase-b-set-v2-{self.token}"
        now = utc_now_iso()
        execute(self.conn, """INSERT INTO knowledge_item_collections(collection_id,collection_name,domain,knowledge_scope,status,content_hash,stale,owner_user_id,created_at,updated_at)
          VALUES(%s,%s,'pharmacy','document_distillation','in_review',%s,false,'test',%s,%s)""", (second_collection, second_collection, f"hash-set-v2-{self.token}", now, now))
        second_document = create_document(self.conn, title="Second guideline", owner_user_id="test", source_authority="test", logical_source_key=f"set-second-{self.token}")
        second_version = register_version(
            self.conn,
            document_id=second_document["document_id"],
            run_id=f"set-run-v2-{self.token}",
            collection_id=second_collection,
            source_manifest_id=f"set-manifest-v2-{self.token}",
            source_file_sha256=f"sha256:set-v2-{self.token}",
            coverage_complete=True,
            created_by="test",
        )
        self._insert_consumable(second_collection, second_version["source_manifest_id"], "-set-v2")
        mark_in_review(self.conn, second_document["document_id"], second_version["version_id"], actor="test")
        activate_version(self.conn, second_document["document_id"], second_version["version_id"], actor="test", reason="v1")

        context = resolve_document_set_chat_context(
            self.conn,
            [first_document["document_id"], second_document["document_id"]],
            user_id="test",
            is_admin=True,
        )
        self.assertEqual("distilled_document_set_qa", context["context_type"])
        self.assertTrue(all(entry.get("collection_content_hash") for entry in context["documents"]))
        self.assertEqual(2, len(validate_document_set_context(self.conn, context)))
        context["documents"][1]["source_manifest_id"] = "drifted"
        with self.assertRaisesRegex(ValueError, "context_version_mismatch"):
            validate_document_set_context(self.conn, context)

    def test_document_set_context_rejects_duplicates_and_oversized_sets(self) -> None:
        with self.assertRaisesRegex(ValueError, "set_duplicate"):
            resolve_document_set_chat_context(
                self.conn, ["same", "same"], user_id="test", is_admin=True
            )
        with self.assertRaisesRegex(ValueError, "set_size_invalid"):
            resolve_document_set_chat_context(
                self.conn,
                [str(index) for index in range(6)],
                user_id="test",
                is_admin=True,
            )

    def test_document_set_context_rejects_requested_documents_outside_readable_scope(self) -> None:
        document, version = self._document_and_version()
        self._insert_consumable(self.collection_id, version["source_manifest_id"], "-acl")
        mark_in_review(self.conn, document["document_id"], version["version_id"], actor="test")
        activate_version(
            self.conn, document["document_id"], version["version_id"], actor="test", reason="acl"
        )
        context = resolve_chat_context(self.conn, document["document_id"])
        with (
            patch(
                "app.services.library_access_service.resolve_readable_doc_ids",
                return_value=[],
            ),
            self.assertRaisesRegex(ValueError, "document_set_not_readable"),
        ):
            resolve_document_set_chat_context(
                self.conn,
                [context["document_id"]],
                user_id="not-owner",
                is_admin=False,
            )


DISTILLED_ENTRY = {
    "context_type": "distilled_document_validation",
    "document_id": "doc-a",
    "version_id": "version-a",
    "version_number": 2,
    "run_id": "run-a",
    "collection_id": "collection-a",
    "source_manifest_id": "manifest-a",
    "collection_content_hash": "sha256:collection-a",
}
SOURCE_ENTRY = {
    "context_type": "document_source_qa",
    "document_id": "doc-b",
    "source_run_id": "distill-b",
    "parse_run_id": "parse-b",
    "document_ir_hash": "sha256:ir-b",
    "source_file_id": "file-b",
    "source_file_sha256": "sha256:file-b",
    "source_document_id": None,
}


class ReuploadReconciliationConcurrencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.token = uuid.uuid4().hex
        self.owner = f"rebind-concurrency-{self.token}"
        self.file_hash = f"sha256:rebind-concurrency-{self.token}"
        self.old_file_id = f"old-file-{self.token}"
        self.new_file_id = f"new-file-{self.token}"
        self.old_doc_id = f"old-kb-{self.token}"
        self.new_doc_id = f"new-kb-{self.token}"
        self.collection_id = f"rebind-collection-{self.token}"
        now = utc_now_iso()
        with get_conn() as conn:
            for file_id, lifecycle in (
                (self.old_file_id, "deleted"),
                (self.new_file_id, "active"),
            ):
                execute(
                    conn,
                    """INSERT INTO files(
                         file_id,original_name,stored_path,storage_backend,storage_key,
                         storage_status,file_sha256,file_size_bytes,uploaded_by,created_at,
                         visibility_scope,owner_user_id,source_channel,lifecycle_status)
                       VALUES(%s,'guideline.pdf',%s,'local',%s,'available',%s,10,%s,%s,
                         'user',%s,'library_upload',%s)""",
                    (
                        file_id,
                        f"/tmp/{file_id}.pdf",
                        f"tests/{file_id}.pdf",
                        self.file_hash,
                        self.owner,
                        now,
                        self.owner,
                        lifecycle,
                    ),
                )
            for doc_id, file_id, searchable in (
                (self.old_doc_id, self.old_file_id, False),
                (self.new_doc_id, self.new_file_id, True),
            ):
                execute(
                    conn,
                    """INSERT INTO kb_documents(
                         doc_id,doc_title,doc_type,version_label,source_file_id,
                         upload_status,parse_status,index_status,created_at,
                         visibility_scope,owner_user_id,source_channel,is_searchable)
                       VALUES(%s,'Guideline','guideline','uploaded',%s,
                         'success','success','success',%s,'user',%s,'library_upload',%s)""",
                    (doc_id, file_id, now, self.owner, searchable),
                )
            self.document = create_document(
                conn,
                title="Guideline",
                owner_user_id=self.owner,
                source_authority="upload",
                logical_source_key=f"source-file:{self.file_hash}",
                source_document_id=self.old_doc_id,
            )
            execute(
                conn,
                """INSERT INTO knowledge_item_collections(
                     collection_id,collection_name,domain,knowledge_scope,status,
                     content_hash,stale,owner_user_id,created_at,updated_at)
                   VALUES(%s,%s,'pharmacy','document_distillation','in_review',%s,FALSE,%s,%s,%s)""",
                (
                    self.collection_id,
                    self.collection_id,
                    f"hash-{self.token}",
                    self.owner,
                    now,
                    now,
                ),
            )
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            execute(
                conn,
                "DELETE FROM distilled_document_version_events WHERE document_id=%s",
                (self.document["document_id"],),
            )
            execute(
                conn,
                "DELETE FROM distilled_document_versions WHERE document_id=%s",
                (self.document["document_id"],),
            )
            execute(
                conn,
                "DELETE FROM distilled_documents WHERE document_id=%s",
                (self.document["document_id"],),
            )
            execute(
                conn,
                "DELETE FROM knowledge_item_collections WHERE collection_id=%s",
                (self.collection_id,),
            )
            execute(
                conn,
                "DELETE FROM kb_documents WHERE doc_id IN (%s,%s)",
                (self.old_doc_id, self.new_doc_id),
            )
            execute(
                conn,
                "DELETE FROM files WHERE file_id IN (%s,%s)",
                (self.old_file_id, self.new_file_id),
            )
            conn.commit()

    def test_version_committed_while_reconciliation_waits_is_observed(self) -> None:
        started = threading.Event()
        outcome: dict[str, object] = {}

        def run_reconciliation() -> None:
            try:
                with get_conn() as conn:
                    outcome["backend_pid"] = fetch_one(conn, "SELECT pg_backend_pid() AS pid")["pid"]
                    started.set()
                    outcome["receipt"] = reconcile_reuploaded_source_document(
                        conn,
                        new_source_document_id=self.new_doc_id,
                    )
                    conn.commit()
            except Exception as exc:  # pragma: no cover - asserted below
                outcome["error"] = exc
                started.set()

        with get_conn() as registrar:
            register_version(
                registrar,
                document_id=self.document["document_id"],
                run_id=f"run-{self.token}",
                collection_id=self.collection_id,
                source_manifest_id=f"manifest-{self.token}",
                source_file_sha256=self.file_hash,
                coverage_complete=True,
                created_by=self.owner,
            )
            worker = threading.Thread(target=run_reconciliation, daemon=True)
            worker.start()
            self.assertTrue(started.wait(timeout=3))
            backend_pid = int(outcome["backend_pid"])
            blocked = False
            with get_conn() as observer:
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    activity = fetch_one(
                        observer,
                        "SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s",
                        (backend_pid,),
                    )
                    if str((activity or {}).get("wait_event_type") or "") == "Lock":
                        blocked = True
                        break
                    time.sleep(0.005)
            self.assertTrue(blocked, "reconciliation never waited on the document row lock")
            registrar.commit()
            worker.join(timeout=3)

        self.assertFalse(worker.is_alive())
        self.assertNotIn("error", outcome)
        receipt = outcome["receipt"]
        self.assertEqual("version_pinned", receipt["status"])
        with get_conn() as conn:
            row = fetch_one(
                conn,
                "SELECT source_document_id FROM distilled_documents WHERE document_id=%s",
                (self.document["document_id"],),
            )
        self.assertEqual(self.old_doc_id, row["source_document_id"])


class DocumentSetEntryTypeTests(unittest.TestCase):
    """§4.2: each set entry resolves to exactly one validated shape."""

    def _type(self, entry):
        from app.services.document_distillation_lifecycle_service import (
            document_set_entry_type,
        )

        return document_set_entry_type(entry)

    def test_declared_shapes_are_accepted_when_their_identity_is_complete(self) -> None:
        self.assertEqual(self._type(DISTILLED_ENTRY), "distilled_document_validation")
        self.assertEqual(self._type(SOURCE_ENTRY), "document_source_qa")

    def test_a_source_entry_may_carry_its_canonical_raw_owner(self) -> None:
        self.assertEqual(
            self._type({**SOURCE_ENTRY, "source_document_id": "kbdoc-b"}),
            "document_source_qa",
        )

    def test_legacy_entries_are_inferred_only_from_one_complete_shape(self) -> None:
        legacy_distilled = {
            key: value
            for key, value in DISTILLED_ENTRY.items()
            if key != "context_type"
        }
        legacy_source = {
            key: value for key, value in SOURCE_ENTRY.items() if key != "context_type"
        }
        self.assertEqual(self._type(legacy_distilled), "distilled_document_validation")
        self.assertEqual(self._type(legacy_source), "document_source_qa")

    def test_partial_identity_and_unknown_types_fail_closed(self) -> None:
        cases = {
            "partial_version": {
                key: value
                for key, value in DISTILLED_ENTRY.items()
                if key != "collection_content_hash"
            },
            "partial_source": {
                key: value for key, value in SOURCE_ENTRY.items() if key != "parse_run_id"
            },
            "unknown_type": {**SOURCE_ENTRY, "context_type": "ordinary_chat"},
            "no_shape": {"document_id": "doc-c"},
            "partial_version_parse_run": {
                **DISTILLED_ENTRY,
                "source_run_id": "distill-a",
            },
        }
        for name, entry in cases.items():
            with self.subTest(case=name):
                with self.assertRaisesRegex(ValueError, "document_set_context_invalid"):
                    self._type(entry)

    def test_a_declared_type_that_contradicts_its_fields_is_rejected(self) -> None:
        contradictions = {
            "source_with_version": {**SOURCE_ENTRY, "version_id": "forged-version"},
            "source_with_collection": {**SOURCE_ENTRY, "collection_id": "forged"},
            "source_with_kb_doc": {**SOURCE_ENTRY, "kb_doc_id": "forged"},
            "source_with_run": {**SOURCE_ENTRY, "run_id": "forged"},
            "source_with_scope_hash": {**SOURCE_ENTRY, "scope_hash": "forged"},
            "distilled_without_version": {
                **DISTILLED_ENTRY,
                "version_id": "",
            },
        }
        for name, entry in contradictions.items():
            with self.subTest(case=name):
                with self.assertRaisesRegex(ValueError, "document_set_context_invalid"):
                    self._type(entry)

    def test_a_forged_approved_owner_never_downgrades_to_source_validation(self) -> None:
        # There is no fallback from a failed distilled validation to source
        # validation, even when the source identity happens to be complete.
        forged = {
            **SOURCE_ENTRY,
            "context_type": "distilled_document_validation",
            "version_id": "version-forged",
        }
        with self.assertRaisesRegex(ValueError, "document_set_context_invalid"):
            self._type(forged)


class DocumentSetContextValidationTests(DocumentDistillationLifecycleServiceTest):
    """§4.2.6: the pinned set is validated as one unit."""

    def _current_distilled_context(self, suffix: str):
        document, version = self._document_and_version()
        self._insert_consumable(self.collection_id, version["source_manifest_id"], suffix)
        mark_in_review(self.conn, document["document_id"], version["version_id"], actor="test")
        activate_version(
            self.conn,
            document["document_id"],
            version["version_id"],
            actor="test",
            reason="set typing",
        )
        return resolve_chat_context(self.conn, document["document_id"])

    def test_resolved_set_entries_keep_their_inner_context_type(self) -> None:
        context = self._current_distilled_context("-set-type")
        document_set = resolve_document_set_chat_context(
            self.conn, [context["document_id"]], user_id="test", is_admin=True
        )
        self.assertEqual(
            document_set["documents"][0]["context_type"], "distilled_document_validation"
        )
        self.assertEqual(1, len(validate_document_set_context(self.conn, document_set)))

    def test_a_source_only_entry_is_validated_by_the_source_contract(self) -> None:
        from app.services.document_distillation_lifecycle_service import (
            validate_document_set_context,
        )

        distilled = self._current_distilled_context("-mixed")
        mixed = {
            "context_type": "distilled_document_set_qa",
            "documents": [distilled, dict(SOURCE_ENTRY)],
            "document_count": 2,
            "retrieval_mode": "explicit_document_set_lexical_v1",
        }
        with patch(
            "app.services.document_distillation_lifecycle_service."
            "validate_pinned_source_context",
            return_value={"document_id": SOURCE_ENTRY["document_id"]},
        ) as source_validator:
            validated = validate_document_set_context(self.conn, mixed)

        source_validator.assert_called_once()
        self.assertEqual(
            source_validator.call_args.args[1]["context_type"], "document_source_qa"
        )
        self.assertEqual(2, len(validated))

    def test_the_whole_set_fails_when_one_entry_is_untyped_and_incomplete(self) -> None:
        from app.services.document_distillation_lifecycle_service import (
            validate_document_set_context,
        )

        distilled = self._current_distilled_context("-unit-fail")
        broken = {
            "context_type": "distilled_document_set_qa",
            "documents": [distilled, {"document_id": "doc-broken"}],
            "document_count": 2,
            "retrieval_mode": "explicit_document_set_lexical_v1",
        }
        with self.assertRaisesRegex(ValueError, "document_set_context_invalid"):
            validate_document_set_context(self.conn, broken)

    def test_a_legacy_untyped_source_entry_is_upgraded_with_its_inner_type(self) -> None:
        from app.services.document_distillation_lifecycle_service import (
            upgrade_legacy_document_set_context,
        )

        legacy_entry = {
            key: value for key, value in SOURCE_ENTRY.items() if key != "context_type"
        }
        context = {
            "context_type": "distilled_document_set_qa",
            "documents": [legacy_entry],
            "document_count": 1,
            "retrieval_mode": "explicit_document_set_lexical_v1",
        }
        with patch(
            "app.services.document_distillation_lifecycle_service.resolve_chat_context",
            return_value={"context_type": "document_source_qa", **SOURCE_ENTRY},
        ):
            upgraded = upgrade_legacy_document_set_context(self.conn, context)

        self.assertEqual(
            upgraded["documents"][0]["context_type"], "document_source_qa"
        )
        self.assertEqual(context["retrieval_mode"], upgraded["retrieval_mode"])


if __name__ == "__main__":
    unittest.main()
