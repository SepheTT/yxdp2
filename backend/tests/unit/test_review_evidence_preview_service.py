from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class TestReviewEvidencePreviewService(unittest.TestCase):
    def test_require_existing_file_masks_malformed_storage_key_as_not_found(self) -> None:
        from app.core.storage import StorageKeyError
        from app.services.review_evidence_preview_service import (
            ReviewEvidencePreviewNotFound,
            _require_existing_file,
        )

        with patch(
            "app.services.review_evidence_preview_service.require_local_path",
            side_effect=StorageKeyError("STORAGE_KEY_MUST_BE_RELATIVE"),
        ):
            with self.assertRaises(ReviewEvidencePreviewNotFound):
                _require_existing_file({"storage_backend": "local", "storage_key": "/bad/path.pdf"})

    @patch("app.services.review_evidence_preview_service.check_review_read_access", return_value=None)
    @patch("app.services.review_evidence_preview_service.fetch_one")
    def test_resolve_review_kb_evidence_chunk_success(
        self,
        mock_fetch_one,
        _mock_acl,
    ) -> None:
        from app.services.review_evidence_preview_service import resolve_review_kb_evidence_chunk

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = Path(tmp_dir) / "guideline.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 test")

            mock_fetch_one.side_effect = [
                {
                    "evidence_id": "ev-1",
                    "source_id": "doc-kb-1",
                    "source_chunk_id": "kb-chunk-1",
                    "doc_title": "卒中指南",
                    "doc_version": "2024",
                    "page_no": 12,
                    "paragraph_id": "p12_3",
                    "quote_text": "引用摘录",
                },
                {
                    "kb_chunk_id": "kb-chunk-1",
                    "doc_id": "doc-kb-1",
                    "page_no": 12,
                    "paragraph_id": "p12_3",
                    "chunk_text": "完整 chunk 文本",
                },
                {"exists": 1},
                {
                    "file_id": "file-kb-1",
                    "stored_path": str(pdf_path),
                    "original_name": "guideline.pdf",
                    "file_sha256": "a" * 64,
                    "file_size_bytes": pdf_path.stat().st_size,
                },
            ]

            result = resolve_review_kb_evidence_chunk(
                MagicMock(),
                run_id="run-1",
                evidence_id="ev-1",
                user_id="viewer-1",
                role="viewer",
                department=None,
                is_department_head=False,
            )

        self.assertEqual(result["source_kind"], "kb")
        self.assertEqual(result["source_id"], "doc-kb-1")
        self.assertEqual(result["source_chunk_id"], "kb-chunk-1")
        self.assertEqual(result["page_no"], 12)
        self.assertEqual(result["chunk_text"], "完整 chunk 文本")
        self.assertTrue(result["original_preview_available"])

    @patch("app.services.review_evidence_preview_service.check_review_read_access", return_value=None)
    @patch("app.services.review_evidence_preview_service.fetch_one")
    def test_resolve_review_kb_evidence_chunk_uses_storage_key_suffix_for_preview_flag(
        self,
        mock_fetch_one,
        _mock_acl,
    ) -> None:
        from app.services.review_evidence_preview_service import resolve_review_kb_evidence_chunk

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = Path(tmp_dir) / "evidence.bin"
            pdf_path.write_bytes(b"%PDF-1.4 test")

            mock_fetch_one.side_effect = [
                {
                    "evidence_id": "ev-1",
                    "source_id": "doc-kb-1",
                    "source_chunk_id": "kb-chunk-1",
                    "doc_title": "卒中指南",
                    "doc_version": "2024",
                    "page_no": 12,
                    "paragraph_id": "p12_3",
                    "quote_text": "引用摘录",
                },
                {
                    "kb_chunk_id": "kb-chunk-1",
                    "doc_id": "doc-kb-1",
                    "page_no": 12,
                    "paragraph_id": "p12_3",
                    "chunk_text": "完整 chunk 文本",
                },
                {"exists": 1},
                {
                    "file_id": "file-kb-1",
                    "storage_backend": "local",
                    "storage_key": "uploads/file-kb-1.pdf",
                    "stored_path": None,
                    "original_name": None,
                    "file_sha256": "a" * 64,
                    "file_size_bytes": pdf_path.stat().st_size,
                },
            ]

            with patch(
                "app.services.review_evidence_preview_service.require_local_path",
                return_value=pdf_path,
            ):
                result = resolve_review_kb_evidence_chunk(
                    MagicMock(),
                    run_id="run-1",
                    evidence_id="ev-1",
                    user_id="viewer-1",
                    role="viewer",
                    department=None,
                    is_department_head=False,
                )

        self.assertTrue(result["original_preview_available"])

    @patch("app.services.review_evidence_preview_service.check_review_read_access", return_value=None)
    @patch("app.services.review_evidence_preview_service.fetch_one")
    def test_resolve_review_kb_evidence_chunk_deleted_chunk_raises_not_found(
        self,
        mock_fetch_one,
        _mock_acl,
    ) -> None:
        from app.services.review_evidence_preview_service import (
            ReviewEvidencePreviewNotFound,
            resolve_review_kb_evidence_chunk,
        )

        mock_fetch_one.side_effect = [
            {
                "evidence_id": "ev-1",
                "source_id": "doc-kb-1",
                "source_chunk_id": "kb-chunk-missing",
                "doc_title": "卒中指南",
                "doc_version": "2024",
                "page_no": 12,
                "paragraph_id": "p12_3",
                "quote_text": "引用摘录",
            },
            None,
        ]

        with self.assertRaises(ReviewEvidencePreviewNotFound):
            resolve_review_kb_evidence_chunk(
                MagicMock(),
                run_id="run-1",
                evidence_id="ev-1",
                user_id="viewer-1",
                role="viewer",
                department=None,
                is_department_head=False,
            )

    @patch("app.services.review_evidence_preview_service.check_review_read_access", return_value=None)
    @patch("app.services.review_evidence_preview_service.fetch_one")
    def test_resolve_review_document_source_for_kb_uses_sha_etag(
        self,
        mock_fetch_one,
        _mock_acl,
    ) -> None:
        from app.services.review_evidence_preview_service import resolve_review_document_source

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = Path(tmp_dir) / "guideline.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 test")
            file_size = pdf_path.stat().st_size

            mock_fetch_one.side_effect = [
                {"exists": 1},
                {
                    "file_id": "file-kb-1",
                    "stored_path": str(pdf_path),
                    "original_name": "guideline.pdf",
                    "file_sha256": "b" * 64,
                    "file_size_bytes": file_size,
                },
            ]

            result = resolve_review_document_source(
                MagicMock(),
                run_id="run-1",
                source_kind="kb",
                source_id="doc-kb-1",
                user_id="viewer-1",
                role="viewer",
                department=None,
                is_department_head=False,
            )

        self.assertEqual(result["preview_supported"], "pdf")
        self.assertEqual(result["content_type"], "application/pdf")
        self.assertEqual(result["content_length"], file_size)
        self.assertEqual(result["etag"], "\"kb-doc-kb-1-bbbbbbbbbbbb\"")
        self.assertEqual(result["resolved_path"], str(pdf_path))

    @patch("app.services.review_evidence_preview_service.check_review_read_access", return_value=None)
    @patch("app.services.review_evidence_preview_service.fetch_one")
    def test_resolve_review_document_source_for_case_success(
        self,
        mock_fetch_one,
        _mock_acl,
    ) -> None:
        from app.services.review_evidence_preview_service import resolve_review_document_source

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = Path(tmp_dir) / "case-a.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 case")

            mock_fetch_one.return_value = {
                "file_id": "file-case-1",
                "stored_path": str(pdf_path),
                "original_name": "case-a.pdf",
                "file_sha256": "c" * 64,
                "file_size_bytes": pdf_path.stat().st_size,
            }

            result = resolve_review_document_source(
                MagicMock(),
                run_id="run-1",
                source_kind="case",
                source_id="file-case-1",
                user_id="viewer-1",
                role="viewer",
                department=None,
                is_department_head=False,
            )

        self.assertEqual(result["source_kind"], "case")
        self.assertEqual(result["source_id"], "file-case-1")
        self.assertEqual(result["preview_supported"], "pdf")
        self.assertEqual(result["etag"], "\"case-file-case-1-cccccccccccc\"")
        self.assertEqual(result["resolved_path"], str(pdf_path))

    @patch("app.services.review_evidence_preview_service.check_review_read_access", return_value=None)
    @patch("app.services.review_evidence_preview_service.fetch_one")
    def test_resolve_review_document_source_uses_storage_key_suffix_when_name_missing(
        self,
        mock_fetch_one,
        _mock_acl,
    ) -> None:
        from app.services.review_evidence_preview_service import resolve_review_document_source

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = Path(tmp_dir) / "fallback.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 fallback")

            mock_fetch_one.return_value = {
                "file_id": "file-case-2",
                "storage_backend": "local",
                "storage_key": "uploads/file-case-2.pdf",
                "stored_path": None,
                "original_name": None,
                "file_sha256": "d" * 64,
                "file_size_bytes": pdf_path.stat().st_size,
            }

            with patch(
                "app.services.review_evidence_preview_service.require_local_path",
                return_value=pdf_path,
            ):
                result = resolve_review_document_source(
                    MagicMock(),
                    run_id="run-1",
                    source_kind="case",
                    source_id="file-case-2",
                    user_id="viewer-1",
                    role="viewer",
                    department=None,
                    is_department_head=False,
                )

        self.assertEqual(result["content_type"], "application/pdf")
        self.assertEqual(result["preview_supported"], "pdf")
        self.assertEqual(result["original_name"], "file-case-2.pdf")

    @patch("app.services.review_evidence_preview_service.check_review_read_access", return_value=None)
    @patch("app.services.review_evidence_preview_service.fetch_one")
    def test_resolve_review_document_source_for_table_cell_returns_preview_window(
        self,
        mock_fetch_one,
        _mock_acl,
    ) -> None:
        from openpyxl import Workbook
        from app.services.review_evidence_preview_service import resolve_review_document_source

        with tempfile.TemporaryDirectory() as tmp_dir:
            xlsx_path = Path(tmp_dir) / "ppi.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "Sheet1"
            sheet["C2"] = "奥美拉唑"
            workbook.save(xlsx_path)
            workbook.close()

            mock_fetch_one.side_effect = [
                {
                    "evidence_id": "ev-cell-1",
                    "source_id": "file-case-1:U2hlZXQx:C2",
                    "provenance_json": (
                        '{"row_idx":2,"sheet_name":"Sheet1","col_letter":"C",'
                        '"raw_value":"奥美拉唑","evidence_subtype":"primary"}'
                    ),
                    "quote_text": "奥美拉唑",
                },
                {
                    "file_id": "file-case-1",
                    "stored_path": str(xlsx_path),
                    "original_name": "ppi.xlsx",
                    "file_sha256": "e" * 64,
                    "file_size_bytes": xlsx_path.stat().st_size,
                },
            ]

            result = resolve_review_document_source(
                MagicMock(),
                run_id="run-1",
                source_kind="table_cell",
                source_id="file-case-1:U2hlZXQx:C2",
                user_id="viewer-1",
                role="viewer",
                department=None,
                is_department_head=False,
            )

        self.assertEqual(result["source_kind"], "table_cell")
        self.assertEqual(result["preview_supported"], "table_cell")
        self.assertEqual(result["cell"]["raw_value"], "奥美拉唑")
        self.assertEqual(result["preview_window"]["target_cell"], "C2")
        self.assertTrue(any(cell["is_target"] for row in result["preview_window"]["rows"] for cell in row["cells"]))

    def test_etag_matches_accepts_exact_and_weak_tokens(self) -> None:
        from app.services.review_evidence_preview_service import etag_matches

        etag = "\"kb-doc-1-abcdef123456\""
        self.assertTrue(etag_matches(etag, etag))
        self.assertTrue(etag_matches(f"W/{etag}", etag))
        self.assertTrue(etag_matches(f"\"other\", W/{etag}", etag))
        self.assertFalse(etag_matches("\"kb-doc-1-xxxx\"", etag))

    @patch("app.services.review_evidence_preview_service.execute")
    def test_record_review_document_access_inserts_audit_row(self, mock_execute) -> None:
        from app.services.review_evidence_preview_service import record_review_document_access

        record_review_document_access(
            MagicMock(),
            run_id="run-1",
            user_id="viewer-1",
            source_kind="kb",
            source_id="doc-kb-1",
            source_chunk_id="kb-chunk-1",
            access_type="kb_chunk",
            evidence_id="ev-1",
            client_ip="127.0.0.1",
            user_agent="pytest",
            requested_page_no=12,
        )

        self.assertEqual(len(mock_execute.call_args_list), 3)
        self.assertIn("SAVEPOINT", mock_execute.call_args_list[0].args[1])
        sql = mock_execute.call_args_list[1].args[1]
        params = mock_execute.call_args_list[1].args[2]
        self.assertIn("INSERT INTO review_document_access_log", sql)
        self.assertEqual(params[1], "run-1")
        self.assertEqual(params[2], "viewer-1")
        self.assertEqual(params[6], "kb")
        self.assertEqual(params[7], "doc-kb-1")
        self.assertEqual(params[8], "kb-chunk-1")
        self.assertEqual(params[9], 12)
        self.assertEqual(params[10], "kb_chunk")
        self.assertIn("RELEASE SAVEPOINT", mock_execute.call_args_list[2].args[1])

    @patch("app.services.review_evidence_preview_service.logger")
    @patch("app.services.review_evidence_preview_service.execute")
    def test_record_review_document_access_rolls_back_failed_savepoint_and_logs_warning(
        self,
        mock_execute,
        mock_logger,
    ) -> None:
        from app.services.review_evidence_preview_service import record_review_document_access

        def execute_side_effect(_conn, sql, _params=()):
            if "INSERT INTO review_document_access_log" in sql:
                raise RuntimeError("db unavailable")
            return None

        mock_execute.side_effect = execute_side_effect

        record_review_document_access(
            MagicMock(),
            run_id="run-1",
            user_id="viewer-1",
            source_kind="case",
            source_id="file-case-1",
            access_type="download",
        )

        sql_sequence = [call.args[1] for call in mock_execute.call_args_list]
        self.assertEqual(len(sql_sequence), 4)
        self.assertIn("SAVEPOINT", sql_sequence[0])
        self.assertIn("INSERT INTO review_document_access_log", sql_sequence[1])
        self.assertIn("ROLLBACK TO SAVEPOINT", sql_sequence[2])
        self.assertIn("RELEASE SAVEPOINT", sql_sequence[3])
        mock_logger.warning.assert_called_once()


if __name__ == "__main__":
    unittest.main()
