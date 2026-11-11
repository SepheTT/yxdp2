"""Pruned body versions fail closed without hiding other canonical ingest errors."""

from __future__ import annotations

import os
import unittest
from contextlib import ExitStack, contextmanager
from unittest.mock import MagicMock, patch

import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app.api.deps import get_current_user, get_db
from app.api.v1.text_supplements import router
from app.core.database import fetch_all
from app.services import canonical_ingest_service as ingest
from app.services import text_supplement_service as service
from app.services.text_supplement_contract import SupplementError
from backend.tests.unit.test_text_supplement import ir
from backend.tests.unit.test_text_supplement_service import ROW, USER


REASON = "这个版本的检索数据已清理，不能退回。"
TARGET = {"parse_run_id": "old", "projection_id": "old-v"}
BODY = {"target_pair": TARGET, "expected_active_pair": service.pair(ROW)}
ROLLBACK_BODY = {**BODY, "preview_hash": "preview", "reason": "恢复上一版"}
VERSIONS = [
    {**service.pair(ROW), "current": True, "ir_hash": "current", "blocked_reason": None, "repair_manifest": []},
    {**TARGET, "current": False, "ir_hash": "old", "blocked_reason": None, "can_rollback": True, "repair_manifest": []},
]


class PrunedRollbackTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(router, prefix="/library")
        app.dependency_overrides[get_current_user] = lambda: USER
        app.dependency_overrides[get_db] = lambda: MagicMock()
        self.client = TestClient(app)
        self.doc_patch = patch.object(service, "document", return_value=ROW)
        self.doc_patch.start()
        self.addCleanup(self.doc_patch.stop)

    @contextmanager
    def preview_dependencies(self, error=None):
        with ExitStack() as stack:
            stack.enter_context(patch.object(service, "body_versions", return_value={"versions": VERSIONS}))
            stack.enter_context(patch.object(service, "fetch_one", side_effect=[
                {"structure_annotation_id": "annotation", "write_token": "token"},
                {"annotation_id": "annotation"},
            ]))
            stack.enter_context(patch(
                "app.services.document_structure_annotation_repository_service.load_structure_annotation", return_value={}
            ))
            stack.enter_context(patch(
                "app.services.document_retrieval_projection_repository_service.load_retrieval_projection", return_value={}
            ))
            yield stack.enter_context(patch.object(ingest, "_verify_three_way_v3", side_effect=error))

    def assert_pruned_response(self, response):
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.headers["content-type"], "application/json")
        self.assertEqual(response.json()["detail"], {
            "code": "supplement_rollback_unavailable", "blocked_reason": REASON, "message": REASON,
        })

    def test_missing_target_during_preview_returns_json_409(self):
        for code in ("three_way_mismatch", "rollback_target_unavailable"):
            with self.subTest(code=code), self.preview_dependencies(
                ingest.CanonicalIngestError("verified", code, "pg:0!=5")
            ) as verify:
                self.assert_pruned_response(self.client.post(
                    "/library/documents/doc/body-versions/rollback-preview", json=BODY
                ))
                verify.assert_called_once()

    def test_missing_target_during_execution_returns_json_409_without_audit(self):
        # The target can disappear after the execution path's fresh preview.
        for code in ("three_way_mismatch", "rollback_target_unavailable"):
            with self.subTest(code=code), patch.object(
                service, "rollback_preview", return_value={"preview_hash": "preview"}
            ), patch.object(ingest, "rollback_active_projection_pair", side_effect=(
                ingest.CanonicalIngestError("activated", code, "target")
            )), patch.object(service, "audit") as audit:
                self.assert_pruned_response(self.client.post(
                    "/library/documents/doc/body-versions/rollback", json=ROLLBACK_BODY
                ))
                audit.assert_not_called()

    def test_other_preview_canonical_errors_keep_their_identity(self):
        for code in ("qdrant_verification_unavailable", "active_pointer_changed", "projection_parent_membership_mismatch"):
            error = ingest.CanonicalIngestError("verified", code, "original detail")
            with self.subTest(code=code), self.preview_dependencies(error), self.assertRaises(
                ingest.CanonicalIngestError
            ) as caught:
                service.rollback_preview(None, ROW, USER, TARGET, service.pair(ROW))
            self.assertIs(caught.exception, error)

    def test_other_execution_canonical_errors_keep_existing_409_detail(self):
        for code in ("qdrant_verification_unavailable", "active_pointer_changed", "document_missing"):
            error = ingest.CanonicalIngestError("activated", code, "original detail")
            with self.subTest(code=code), patch.object(
                service, "rollback_preview", return_value={"preview_hash": "preview"}
            ), patch.object(ingest, "rollback_active_projection_pair", side_effect=error):
                response = self.client.post("/library/documents/doc/body-versions/rollback", json=ROLLBACK_BODY)
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json()["detail"]["blocked_reason"], str(error))

    def test_available_target_still_previews_and_executes(self):
        result = {"doc_id": "doc", "active_parse_run_id": "old", "active_retrieval_projection_id": "old-v"}
        with self.preview_dependencies() as verify:
            response = self.client.post("/library/documents/doc/body-versions/rollback-preview", json=BODY)
        self.assertEqual(response.status_code, 200)
        preview = response.json()["data"]
        self.assertTrue(preview["can_rollback"])
        self.assertIsNone(preview["blocked_reason"])
        verify.assert_called_once()
        with self.preview_dependencies(), patch.object(
            ingest, "rollback_active_projection_pair", return_value=result
        ) as activate, patch.object(service, "audit") as audit:
            response = self.client.post("/library/documents/doc/body-versions/rollback", json={
                **ROLLBACK_BODY, "preview_hash": preview["preview_hash"],
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"], result)
        activate.assert_called_once()
        audit.assert_called_once()


class PrunedVersionListPostgresTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ["TEST_PG_DSN"], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.conn.execute("CREATE TEMP TABLE retrieval_chunks (source_scope text, doc_id text, run_id text, projection_id text)")
        self.conn.execute("CREATE INDEX ON retrieval_chunks(source_scope, doc_id, run_id, projection_id)")
        self.conn.execute("""INSERT INTO retrieval_chunks VALUES
            ('kb','doc','old','retained'), ('kb','doc','old','retained'),
            ('kb','other-doc','old','pruned'), ('patient_record','doc','old','pruned')""")
        self.rows = [
            {**service.pair(ROW), "status": "active"},
            {"parse_run_id": "old", "projection_id": "retained", "status": "verified"},
            {"parse_run_id": "older", "projection_id": "pruned", "status": "superseded"},
        ]
        for row in self.rows:
            row.update(created_at="2026-11-11", parse_created_at="2026-11-11", activated_at="2026-11-11")

    @contextmanager
    def listing_dependencies(self):
        def query(conn, sql, params):
            if "FROM retrieval_chunks" in sql:
                return fetch_all(conn, sql, params)
            return self.rows

        with patch.object(service, "fetch_all", side_effect=query) as queries, patch.object(
            service, "load_document_ir", return_value={"document_ir": ir()}
        ), patch.object(service, "events", return_value=[]):
            yield queries

    def test_list_checks_all_old_projections_in_one_scoped_pg_query(self):
        with self.listing_dependencies() as queries:
            versions = service.body_versions(self.conn, ROW, USER)["versions"]
        current, retained, pruned = versions
        self.assertTrue(current["current"])
        self.assertFalse(current["can_rollback"])
        self.assertIsNone(current["blocked_reason"])
        self.assertTrue(retained["can_rollback"])
        self.assertIsNone(retained["blocked_reason"])
        self.assertFalse(pruned["can_rollback"])
        self.assertEqual(pruned["blocked_reason"], REASON)
        retrieval_queries = [call for call in queries.call_args_list if "FROM retrieval_chunks" in call.args[1]]
        self.assertEqual(len(retrieval_queries), 1)
        self.assertEqual(retrieval_queries[0].args[2], ("doc", ["retained", "pruned"]))

    def test_pruned_target_is_rejected_before_verification_or_activation(self):
        target = {"parse_run_id": "older", "projection_id": "pruned"}
        with self.listing_dependencies(), patch.object(ingest, "_verify_three_way_v3") as verify, patch.object(
            ingest, "rollback_active_projection_pair"
        ) as activate:
            for execute in (False, True):
                with self.subTest(execute=execute), self.assertRaises(SupplementError) as caught:
                    if execute:
                        service.rollback(self.conn, ROW, USER, {**ROLLBACK_BODY, "target_pair": target})
                    else:
                        service.rollback_preview(self.conn, ROW, USER, target, service.pair(ROW))
                self.assertEqual(caught.exception.status, 409)
                self.assertEqual(caught.exception.detail["blocked_reason"], REASON)
                self.assertEqual(caught.exception.detail["message"], REASON)
            verify.assert_not_called()
            activate.assert_not_called()

    def test_only_current_version_needs_no_retrieval_query(self):
        self.rows = self.rows[:1]
        with self.listing_dependencies() as queries:
            versions = service.body_versions(self.conn, ROW, USER)["versions"]
        self.assertEqual(len(versions), 1)
        self.assertIsNone(versions[0]["blocked_reason"])
        self.assertEqual(queries.call_count, 1)

    def test_read_only_users_cannot_rollback_retained_versions(self):
        with self.listing_dependencies():
            versions = service.body_versions(self.conn, {**ROW, "owner_user_id": "other"}, USER)["versions"]
        self.assertFalse(any(v["can_rollback"] for v in versions))
        self.assertIsNone(versions[1]["blocked_reason"])
