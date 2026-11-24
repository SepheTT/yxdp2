"""Exercise the audit reads against a temporary schema with synthetic records."""
from __future__ import annotations

import os
import unittest

import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app.api.deps import get_current_user, get_db
from app.api.v1.audits import router
from app.schemas.auth import CurrentUser
from app.services.audit_service import list_general_task_audits
from tests.support.pg_temp_schema import set_up_temp_pg_schema


class AuditServicePostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix="admin_audit_closure")

    def setUp(self):
        self.conn = psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)

    def test_current_audit_orders_equal_timestamps_by_run_id_across_pages(self):
        self.conn.execute("""
            INSERT INTO skills(skill_id, skill_code, skill_name, skill_category,
                               applicable_review_type, created_at, updated_at)
            VALUES ('audit-synthetic', 'audit-synthetic', '合成能力', 'general',
                    'general_task', '2026-11-01', '2026-11-01')
        """)
        with self.conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO general_runs(run_id, skill_id, input_text, status, created_at, run_purpose)
                VALUES (%s, 'audit-synthetic', '', 'success', %s, 'production_review')
            """, [
                ("run-z", "2026-11-01"),
                ("run-b", "2026-11-02"),
                ("run-c", "2026-11-02"),
                ("run-a", "2026-11-03"),
            ])

        pages = [
            list_general_task_audits(self.conn, skill_id="audit-synthetic", page=page, page_size=2)
            for page in (1, 2)
        ]
        self.assertEqual([page["total"] for page in pages], [4, 4])
        self.assertEqual(
            [[row["run_id"] for row in page["items"]] for page in pages],
            [["run-a", "run-c"], ["run-b", "run-z"]],
        )

    def test_document_audit_response_masks_case_name_but_keeps_kb_source(self):
        with self.conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO files(file_id, original_name, file_sha256, file_size_bytes, storage_key, created_at)
                VALUES (%s, %s, %s, %s, %s, '2026-11-01')
            """, [
                ("case-file", "SYNTHETIC_PRIVATE_CASE_UPLOAD.pdf", "a" * 64, 512, "synthetic/case.pdf"),
                ("kb-file", "合成知识资料.pdf", "b" * 64, 1024, "synthetic/kb.pdf"),
            ])
            cursor.execute("""
                INSERT INTO documents(document_id, owner_kind, created_at)
                VALUES ('kb-document', 'knowledge', '2026-11-01')
            """)
            cursor.execute("""
                INSERT INTO kb_documents(doc_id, doc_title, doc_type, source_file_id, upload_status,
                                         parse_status, index_status, created_at)
                VALUES ('kb-document', '合成资料标题', 'guideline', 'kb-file',
                        'success', 'success', 'success', '2026-11-01')
            """)
            cursor.executemany("""
                INSERT INTO review_document_access_log(access_id, run_id, user_id, source_kind,
                                                       source_id, requested_page_no, access_type, created_at)
                VALUES (%s, 'audit-run', 'audit-admin', %s, %s, %s, 'download', '2026-11-02')
            """, [
                ("audit-case", "case", "case-file", 3),
                ("audit-deleted-case", "case", "missing-case-file", 2),
                ("audit-kb", "kb", "kb-document", 4),
            ])

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.conn
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="audit-admin", role="admin", display_name="Synthetic Admin", auth_method="test",
        )
        with TestClient(app) as client:
            response = client.get("/audits/document-access", params={"run_id": "audit-run"})
        self.assertEqual(response.status_code, 200)
        payload = response.json()["data"]
        self.assertEqual(payload["total"], 3)
        items = {row["access_id"]: row for row in payload["items"]}
        self.assertNotIn("SYNTHETIC_PRIVATE_CASE_UPLOAD", response.text)
        case = items["audit-case"]
        self.assertEqual(case["source_name"], "病历原件")
        self.assertEqual(case["source_id"], "case-file")
        self.assertEqual(case["requested_page_no"], 3)
        self.assertEqual(case["source_file_size_bytes"], 512)
        self.assertEqual(items["audit-deleted-case"]["source_name"], "病历原件")
        self.assertEqual(items["audit-kb"]["source_name"], "合成知识资料.pdf")
