import unittest
from unittest.mock import Mock, patch

from app.services.audit_service import (
    list_general_task_audits,
    list_review_document_access_audits,
)


class AuditServiceTests(unittest.TestCase):
    @patch("app.services.audit_service.fetch_all")
    @patch("app.services.audit_service.fetch_one")
    def test_list_general_task_audits_filters_by_skill_version_id(self, mock_fetch_one, mock_fetch_all):
        conn = Mock()
        conn.execute.return_value.fetchall.return_value = []
        mock_fetch_one.return_value = {"cnt": 1}
        mock_fetch_all.return_value = [{
            "run_id": "run-1",
            "skill_id": "skill-1",
            "skill_version_id": "ver-2",
            "user_id": "user-1",
            "status": "success",
            "runtime_mode": "workflow",
            "error_text": None,
            "error_stage": None,
            "duration_ms": 1200,
            "started_at": "2026-03-31T10:00:00+00:00",
            "ended_at": "2026-03-31T10:00:01+00:00",
            "created_at": "2026-03-31T10:00:00+00:00",
            "skill_name": "Workflow A",
            "skill_code": "workflow_a",
        }]

        result = list_general_task_audits(
            conn,
            skill_id="skill-1",
            skill_version_id="ver-2",
            page=2,
            page_size=10,
        )

        count_sql = mock_fetch_one.call_args.args[1]
        count_params = mock_fetch_one.call_args.args[2]
        self.assertIn("FROM production_skill_runs_view srv", count_sql)
        self.assertIn("srv.runner_scope = 'general'", count_sql)
        self.assertIn("gr.external_run_id IS NULL", count_sql)
        self.assertIn("srv.skill_id = %s", count_sql)
        self.assertIn("srv.skill_version_id = %s", count_sql)
        self.assertIn("gr.parent_run_id IS NULL", count_sql)
        self.assertEqual(count_params, ("skill-1", "ver-2"))

        query_sql = mock_fetch_all.call_args.args[1]
        query_params = mock_fetch_all.call_args.args[2]
        self.assertIn("FROM production_skill_runs_view srv", query_sql)
        self.assertIn("gr.external_run_id IS NULL", query_sql)
        self.assertIn("srv.skill_version_id", query_sql)
        self.assertIn("ORDER BY srv.created_at DESC, srv.run_id DESC", query_sql)
        self.assertEqual(query_params, ("skill-1", "ver-2", 10, 10))
        self.assertEqual(result["items"][0]["skill_version_id"], "ver-2")
        self.assertIsNone(result["items"][0]["object_display_name"])

    @patch("app.services.audit_service.fetch_all")
    @patch("app.services.audit_service.fetch_one")
    def test_list_review_document_access_audits_filters_and_enriches_source_name(
        self,
        mock_fetch_one,
        mock_fetch_all,
    ):
        conn = object()
        mock_fetch_one.return_value = {"cnt": 1}
        mock_fetch_all.return_value = [{
            "access_id": "acc-1",
            "run_id": "run-1",
            "user_id": "admin-1",
            "user_display_name": "Admin",
            "client_ip": "127.0.0.1",
            "user_agent": "pytest",
            "evidence_id": "ev-1",
            "source_kind": "kb",
            "source_id": "doc-1",
            "source_chunk_id": "chunk-9",
            "requested_page_no": None,
            "access_type": "download",
            "created_at": "2026-04-14T09:00:00+00:00",
            "run_status": "success",
            "case_id": "case-1",
            "source_name": "药学指南.pdf",
            "source_file_size_bytes": 4096,
        }]

        result = list_review_document_access_audits(
            conn,
            run_id="run-1",
            user_id="admin-1",
            source_kind="kb",
            source_id="doc-1",
            access_type="download",
            page=2,
            page_size=10,
        )

        count_sql = mock_fetch_one.call_args.args[1]
        count_params = mock_fetch_one.call_args.args[2]
        self.assertIn("FROM review_document_access_log rdal", count_sql)
        self.assertIn("rdal.run_id = %s", count_sql)
        self.assertIn("rdal.user_id = %s", count_sql)
        self.assertIn("rdal.source_kind = %s", count_sql)
        self.assertIn("rdal.source_id = %s", count_sql)
        self.assertIn("rdal.access_type = %s", count_sql)
        self.assertEqual(count_params, ("run-1", "admin-1", "kb", "doc-1", "download"))

        query_sql = mock_fetch_all.call_args.args[1]
        query_params = mock_fetch_all.call_args.args[2]
        self.assertIn("LEFT JOIN kb_documents kd", query_sql)
        self.assertIn("CASE WHEN rdal.source_kind = 'case' THEN '病历原件'", query_sql)
        self.assertIn("ELSE COALESCE(kb_file.original_name, kd.doc_title)", query_sql)
        self.assertNotIn("case_file.original_name", query_sql)
        self.assertEqual(query_params, ("run-1", "admin-1", "kb", "doc-1", "download", 10, 10))
        self.assertEqual(result["items"][0]["source_name"], "药学指南.pdf")
        self.assertEqual(result["items"][0]["source_chunk_id"], "chunk-9")


if __name__ == "__main__":
    unittest.main()
