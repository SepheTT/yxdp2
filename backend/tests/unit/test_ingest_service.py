"""Tests for ingest_service — async ingest enqueue + trigraph gating."""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.ingest_service import (
    TRIGRAPH_ACTIVE_UPLOAD_CHANNELS,
    TRIGRAPH_ELIGIBLE_DOC_TYPES,
    TRIGRAPH_MIN_CHUNKS,
    enqueue_library_ingest,
    extract_inline_context,
    should_build_trigraph,
    store_inline_context,
)
from app.services.upload_service import UploadBatchResult


def _mock_batch_result(records: list[dict]) -> UploadBatchResult:
    return UploadBatchResult(uploaded=records, skipped=[], failed=[])


class TestShouldBuildTrigraph(unittest.TestCase):
    """Tests for the trigraph eligibility check."""

    def test_guideline_with_enough_chunks(self):
        self.assertTrue(should_build_trigraph(doc_type="guideline", chunk_count=10))

    def test_paper_with_enough_chunks(self):
        self.assertTrue(should_build_trigraph(doc_type="paper", chunk_count=5))

    def test_consensus_with_enough_chunks(self):
        self.assertTrue(should_build_trigraph(doc_type="consensus", chunk_count=3))

    def test_unknown_type_rejected(self):
        self.assertFalse(should_build_trigraph(doc_type="unknown", chunk_count=100))

    def test_empty_type_rejected(self):
        self.assertFalse(should_build_trigraph(doc_type="", chunk_count=100))

    def test_skill_bound_overrides_type(self):
        self.assertTrue(
            should_build_trigraph(doc_type="unknown", chunk_count=10, is_skill_bound=True)
        )

    def test_active_library_upload_overrides_type(self):
        self.assertTrue(
            should_build_trigraph(
                doc_type="unknown",
                chunk_count=10,
                source_channel="library_upload",
            )
        )

    def test_chat_upload_does_not_override_type(self):
        self.assertFalse(
            should_build_trigraph(
                doc_type="unknown",
                chunk_count=10,
                source_channel="chat_upload",
            )
        )

    def test_skill_bound_but_too_few_chunks(self):
        self.assertFalse(
            should_build_trigraph(doc_type="unknown", chunk_count=1, is_skill_bound=True)
        )

    def test_eligible_type_but_too_few_chunks(self):
        self.assertFalse(
            should_build_trigraph(doc_type="guideline", chunk_count=TRIGRAPH_MIN_CHUNKS - 1)
        )

    def test_exact_min_threshold(self):
        self.assertTrue(
            should_build_trigraph(doc_type="guideline", chunk_count=TRIGRAPH_MIN_CHUNKS)
        )

    def test_case_insensitive_doc_type(self):
        self.assertTrue(should_build_trigraph(doc_type="Guideline", chunk_count=5))
        self.assertTrue(should_build_trigraph(doc_type="PAPER", chunk_count=5))

    def test_all_eligible_types_present(self):
        self.assertEqual(TRIGRAPH_ELIGIBLE_DOC_TYPES, {"guideline", "paper", "consensus"})

    def test_all_active_upload_channels_present(self):
        self.assertEqual(
            TRIGRAPH_ACTIVE_UPLOAD_CHANNELS,
            frozenset({"library_upload", "kb_upload", "kb_submission"}),
        )


class TestEnqueueLibraryIngest(unittest.TestCase):
    """Tests for enqueue_library_ingest.

    Document IR convergence (D2/D9): the entry point now persists a
    `document_ingest_requests` row first and delivers `doc_id + request_id`, so a
    replayed message resolves to the same request instead of creating a second
    parse version.
    """

    @staticmethod
    def _request_row(request_id: str = "req-1") -> dict:
        return {
            "request_id": request_id,
            "source_document_id": "doc-1",
            "operation_kind": "ensure",
            "request_status": "queued",
        }

    @patch("app.services.ingest_service.execute")
    @patch("app.services.kb_service.execute")
    @patch("app.services.document_ingest_request_service.execute")
    @patch("app.services.kb_service._generate_job_id", return_value="job-1")
    @patch("app.services.kb_service._sync_enqueue")
    @patch("app.services.document_ingest_request_service.create_ingest_request")
    def test_enqueue_success(
        self, mock_create, mock_sync_enqueue, _mock_job_id,
        _mock_req_execute, _mock_kb_execute, _mock_ingest_execute,
    ):
        mock_create.return_value = self._request_row()
        conn = MagicMock()
        result = enqueue_library_ingest(conn, doc_id="doc-1")

        self.assertEqual(result, "pending")
        mock_create.assert_called_once()
        self.assertEqual(mock_create.call_args.kwargs["doc_id"], "doc-1")
        self.assertEqual(mock_create.call_args.kwargs["operation_kind"], "ensure")
        mock_sync_enqueue.assert_called_once_with(
            "index_kb_document",
            "doc-1",
            "req-1",
            _job_id="job-1",
            _queue_name="arq:kb_ingest",
        )

    @patch("app.services.ingest_service.execute")
    @patch("app.services.kb_service.execute")
    @patch("app.services.document_ingest_request_service.execute")
    @patch("app.services.kb_service._generate_job_id", return_value="job-1")
    @patch("app.services.kb_service._sync_enqueue", side_effect=ConnectionError("no redis"))
    @patch("app.services.document_ingest_request_service.create_ingest_request")
    def test_marks_failed_when_arq_enqueue_fails(
        self, mock_create, mock_sync_enqueue, _mock_job_id,
        mock_req_execute, _mock_kb_execute, mock_ingest_execute,
    ):
        from app.services.kb_service import IngestEnqueueError

        mock_create.return_value = self._request_row()
        conn = MagicMock()
        with self.assertRaises(IngestEnqueueError):
            enqueue_library_ingest(conn, doc_id="doc-1")

        # The request row records the queue failure without creating a parse
        # version, and the document itself is marked failed for a manual retry.
        request_statements = [
            " ".join(str(call[0][1]).split()) for call in mock_req_execute.call_args_list
        ]
        self.assertTrue(
            any(
                "UPDATE document_ingest_requests" in sql and "request_status = %s" in sql
                for sql in request_statements
            ),
            request_statements,
        )
        failure_sql = " ".join(str(mock_ingest_execute.call_args_list[-1][0][1]).split())
        self.assertIn("parse_status = 'failed'", failure_sql)
        self.assertIn("index_status = 'failed'", failure_sql)
        mock_sync_enqueue.assert_called_once()

    @patch("app.services.ingest_service.execute")
    @patch("app.services.kb_service.execute")
    @patch("app.services.document_ingest_request_service.execute")
    @patch("app.services.kb_service._generate_job_id", return_value="job-1")
    @patch("app.services.kb_service._sync_enqueue")
    @patch("app.services.document_ingest_request_service.create_ingest_request")
    def test_records_active_job_id_while_doc_is_pending(
        self, mock_create, mock_sync_enqueue, _mock_job_id,
        _mock_req_execute, mock_kb_execute, _mock_ingest_execute,
    ):
        mock_create.return_value = self._request_row()
        conn = MagicMock()
        enqueue_library_ingest(conn, doc_id="doc-1")

        statements = [" ".join(str(call[0][1]).split()) for call in mock_kb_execute.call_args_list]
        self.assertTrue(any("active_job_id = %s" in sql for sql in statements))
        mock_sync_enqueue.assert_called_once()


class TestLibraryUploadTriggersIngest(unittest.TestCase):
    """Integration test: library upload endpoint triggers ingest."""

    @patch("app.services.ingest_service._is_worker_alive", return_value=True)
    @patch("app.api.v1.library.store_inline_context")
    @patch("app.api.v1.library.extract_inline_context", return_value="fast path text")
    @patch("app.api.v1.library.enqueue_library_ingest", return_value="queued")
    @patch("app.api.v1.library.build_upload_response", return_value=[{
        "file_id": "f1", "original_name": "test.pdf", "visibility_scope": "user",
        "folder_id": None, "source_channel": "library_upload",
        "doc_id": "d1", "parse_status": "pending", "index_status": "queued",
        "is_searchable": False,
    }])
    @patch("app.api.v1.library.create_pending_kb_document", return_value={
        "doc_id": "d1", "parse_status": "pending", "index_status": "pending", "is_searchable": False,
    })
    @patch("app.api.v1.library.save_uploaded_files", return_value=_mock_batch_result([{
        "file_id": "f1", "original_name": "test.pdf", "stored_path": "/tmp/test.pdf",
        "file_sha256": "abc", "file_size_bytes": 1000,
        "visibility_scope": "user", "owner_user_id": "u1",
        "folder_id": None, "source_channel": "library_upload", "lifecycle_status": "active",
    }]))
    def test_upload_triggers_ingest(self, mock_save, mock_placeholder, mock_response, mock_ingest, mock_extract, mock_store, _mock_worker_alive):
        from fastapi.testclient import TestClient
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser
        with patch.dict(os.environ, {"FEATURE_MCP": "false"}):
            from app.main import app
            app.dependency_overrides[get_db] = lambda: MagicMock()
            app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="u1", role="member", display_name="Test", auth_method="test")

            try:
                client = TestClient(app)
                import io
                files = [("files", ("test.pdf", io.BytesIO(b"fake pdf"), "application/pdf"))]
                resp = client.post("/api/v1/library/files/upload", files=files)

                self.assertEqual(resp.status_code, 200)
                mock_ingest.assert_called_once_with(
                    unittest.mock.ANY, doc_id="d1",
                )
            finally:
                app.dependency_overrides.clear()


class TestTrigraphGatingInIndexPipeline(unittest.TestCase):
    """Test that _index_document_chunks respects trigraph gating."""

    @patch("app.core.config.get_settings")
    @patch("app.services.kb_service.index_kb_chunks", return_value=5)
    @patch("app.services.kb_service._parse_kb_source_document")
    def test_trigraph_skipped_for_unknown_type(self, mock_parse, mock_index_chunks, mock_settings):
        """Documents with doc_type='unknown' and no skill binding should skip trigraph."""
        from app.services.kb_service import _index_document_chunks
        from app.parsing.types import ParseResult

        mock_settings.return_value = MagicMock(feature_linearrag=True)
        mock_parse.return_value = ParseResult(
            text="test content", pages=[{"page_no": 1, "text": "test"}],
            total_pages=1, ocr_pages=0, parse_status="success_docling",
        )

        conn = MagicMock()
        # doc_row: unknown type, no binding
        conn_fetch_results = [
            # fetch_one for doc_row
            {
                "doc_title": "test", "doc_version": "uploaded",
                "visibility_scope": "user", "owner_user_id": "u1",
                "source_file_id": "f1", "doc_type": "unknown",
            },
            # fetch_one for folder_id
            {"folder_id": None},
            # fetch_one for skill binding check
            None,
        ]

        call_idx = {"i": 0}
        original_fetch_one = None

        def mock_fetch_one(conn_arg, sql, params=None):
            idx = call_idx["i"]
            call_idx["i"] += 1
            if idx < len(conn_fetch_results):
                return conn_fetch_results[idx]
            return None

        with patch("app.services.kb_service.fetch_one", side_effect=mock_fetch_one):
            with patch("app.services.trigraph_orchestrator.maybe_build_trigraph") as mock_build:
                with patch("app.services.kb_service._build_document_chunks", return_value=[
                    {"text": "chunk1", "page_no": 1, "paragraph_id": "p1"},
                    {"text": "chunk2", "page_no": 1, "paragraph_id": "p2"},
                    {"text": "chunk3", "page_no": 1, "paragraph_id": "p3"},
                    {"text": "chunk4", "page_no": 1, "paragraph_id": "p4"},
                ]):
                    _index_document_chunks(conn, doc_id="d1", stored_path="/tmp/test.pdf")

                mock_build.assert_called_once_with(
                    conn,
                    doc_id="d1",
                    doc_type="unknown",
                    chunk_count=4,
                    is_skill_bound=False,
                    source_channel=None,
                )

    @patch("app.core.config.get_settings")
    @patch("app.services.kb_service.index_kb_chunks", return_value=5)
    @patch("app.services.kb_service._parse_kb_source_document")
    def test_trigraph_built_for_guideline(self, mock_parse, mock_index_chunks, mock_settings):
        """Documents with doc_type='guideline' and enough chunks should build trigraph."""
        from app.services.kb_service import _index_document_chunks
        from app.parsing.types import ParseResult

        mock_settings.return_value = MagicMock(feature_linearrag=True)
        mock_parse.return_value = ParseResult(
            text="test content", pages=[{"page_no": 1, "text": "test"}],
            total_pages=1, ocr_pages=0, parse_status="success_docling",
        )

        conn = MagicMock()
        conn_fetch_results = [
            # doc_row: guideline type
            {
                "doc_title": "test", "doc_version": "uploaded",
                "visibility_scope": "system", "owner_user_id": "system",
                "source_file_id": "f1", "doc_type": "guideline",
            },
            # folder_id
            {"folder_id": None},
            # skill binding check (not bound, but type is eligible)
            None,
        ]

        call_idx = {"i": 0}

        def mock_fetch_one(conn_arg, sql, params=None):
            idx = call_idx["i"]
            call_idx["i"] += 1
            if idx < len(conn_fetch_results):
                return conn_fetch_results[idx]
            return None

        with patch("app.services.kb_service.fetch_one", side_effect=mock_fetch_one):
            with patch("app.services.trigraph_orchestrator.maybe_build_trigraph") as mock_build:
                with patch("app.services.kb_service._build_document_chunks", return_value=[
                    {"text": f"chunk{i}", "page_no": 1, "paragraph_id": f"p{i}"}
                    for i in range(5)
                ]):
                    _index_document_chunks(conn, doc_id="d1", stored_path="/tmp/test.pdf")

                mock_build.assert_called_once_with(
                    conn,
                    doc_id="d1",
                    doc_type="guideline",
                    chunk_count=5,
                    is_skill_bound=False,
                    source_channel=None,
                )


class TestExtractInlineContext(unittest.TestCase):
    """Tests for inline context extraction."""

    def test_text_file_extraction(self):
        import tempfile, os
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
            f.write("Hello world content")
            f.flush()
            path = f.name
        try:
            result = extract_inline_context(path)
            self.assertEqual(result, "Hello world content")
        finally:
            os.unlink(path)

    def test_truncation(self):
        import tempfile, os
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
            f.write("x" * 10000)
            f.flush()
            path = f.name
        try:
            result = extract_inline_context(path, max_chars=100)
            self.assertEqual(len(result), 100 + len("\n...[内容已截断]"))
            self.assertTrue(result.endswith("[内容已截断]"))
        finally:
            os.unlink(path)

    def test_nonexistent_file(self):
        result = extract_inline_context("/nonexistent/path.pdf")
        self.assertEqual(result, "")

    def test_chat_pdf_text_marks_each_physical_page(self):
        import tempfile, os, fitz
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "two.pdf")
            doc = fitz.open()
            for text in ("first page text", "second page text"):
                doc.new_page().insert_text((72, 72), text)
            doc.save(path); doc.close()
            result = extract_inline_context(Path(path), pdf_mode="text_layer_only")
            self.assertLess(result.index("【第1页】"), result.index("first page text"))
            self.assertLess(result.index("first page text"), result.index("【第2页】"))
            self.assertLess(result.index("【第2页】"), result.index("second page text"))
            # A PDF with no text layer stays empty so it is still reported unreadable.
            blank = os.path.join(tmp, "blank.pdf")
            doc = fitz.open(); doc.new_page(); doc.save(blank); doc.close()
            self.assertEqual(extract_inline_context(Path(blank), pdf_mode="text_layer_only"), "")

    def test_empty_file(self):
        import tempfile, os
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
            f.flush()
            path = f.name
        try:
            result = extract_inline_context(path)
            self.assertEqual(result, "")
        finally:
            os.unlink(path)


class TestStoreInlineContext(unittest.TestCase):
    """Tests for storing inline context."""

    @patch("app.services.ingest_service.execute")
    def test_stores_to_files_table(self, mock_execute):
        conn = MagicMock()
        store_inline_context(conn, file_id="f1", inline_context="some text")
        mock_execute.assert_called_once()
        sql = mock_execute.call_args[0][1]
        self.assertIn("UPDATE files SET inline_context", sql)


class TestUploadFastPathFlow(unittest.TestCase):
    """Test the request-time extraction boundary for durable Library PDFs."""

    @patch("app.services.ingest_service._is_worker_alive", return_value=True)
    @patch("app.api.v1.library.require_local_path", return_value=Path("/resolved/test.docx"))
    @patch("app.api.v1.library.store_inline_context")
    @patch("app.api.v1.library.extract_inline_context", return_value="inline text")
    @patch("app.api.v1.library.enqueue_library_ingest", return_value="queued")
    @patch("app.api.v1.library.build_upload_response", return_value=[])
    @patch("app.api.v1.library.create_pending_kb_document", return_value={
        "doc_id": "d1", "parse_status": "pending", "index_status": "pending", "is_searchable": False,
    })
    @patch("app.api.v1.library.save_uploaded_files", return_value=_mock_batch_result([{
        "file_id": "f1", "original_name": "test.docx", "stored_path": None,
        "storage_backend": "local", "storage_key": "uploads/test.docx",
        "file_sha256": "abc", "file_size_bytes": 1000,
        "visibility_scope": "user", "owner_user_id": "u1",
        "folder_id": None, "source_channel": "library_upload", "lifecycle_status": "active",
    }]))
    def test_library_pdf_skips_request_time_ocr(self, mock_save, mock_pending, mock_response, mock_ingest, mock_extract, mock_store, mock_require_path, _mock_worker_alive):
        from fastapi.testclient import TestClient
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser
        with patch.dict(os.environ, {"FEATURE_MCP": "false"}):
            from app.main import app
            app.dependency_overrides[get_db] = lambda: MagicMock()
            app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="u1", role="member", display_name="Test", auth_method="test")

            try:
                client = TestClient(app)
                import io
                files = [("files", ("test.pdf", io.BytesIO(b"fake pdf"), "application/pdf"))]
                resp = client.post("/api/v1/library/files/upload", files=files)

                self.assertEqual(resp.status_code, 200)
                mock_require_path.assert_not_called()
                mock_extract.assert_not_called()
                mock_store.assert_not_called()
                mock_pending.assert_called_once()
                mock_ingest.assert_called_once_with(unittest.mock.ANY, doc_id="d1")
            finally:
                app.dependency_overrides.clear()

    @patch("app.services.ingest_service._is_worker_alive", return_value=True)
    @patch("app.api.v1.library.require_local_path", return_value=Path("/resolved/test.pdf"))
    @patch("app.api.v1.library.store_inline_context")
    @patch("app.api.v1.library.extract_inline_context", return_value="")
    @patch("app.api.v1.library.enqueue_library_ingest", return_value="queued")
    @patch("app.api.v1.library.build_upload_response", return_value=[])
    @patch("app.api.v1.library.create_pending_kb_document", return_value={
        "doc_id": "d1", "parse_status": "pending", "index_status": "pending", "is_searchable": False,
    })
    @patch("app.api.v1.library.save_uploaded_files", return_value=_mock_batch_result([{
        "file_id": "f1", "original_name": "test.pdf", "stored_path": None,
        "storage_backend": "local", "storage_key": "uploads/test.pdf",
        "file_sha256": "abc", "file_size_bytes": 1000,
        "visibility_scope": "user", "owner_user_id": "u1",
        "folder_id": None, "source_channel": "library_upload", "lifecycle_status": "active",
    }]))
    def test_library_non_pdf_skips_request_time_extraction(self, mock_save, mock_pending, mock_response, mock_ingest, mock_extract, mock_store, mock_require_path, _mock_worker_alive):
        from fastapi.testclient import TestClient
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser
        with patch.dict(os.environ, {"FEATURE_MCP": "false"}):
            from app.main import app
            app.dependency_overrides[get_db] = lambda: MagicMock()
            app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="u1", role="member", display_name="Test", auth_method="test")

            try:
                client = TestClient(app)
                import io
                files = [("files", ("test.docx", io.BytesIO(b"fake docx"), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))]
                resp = client.post("/api/v1/library/files/upload", files=files)

                self.assertEqual(resp.status_code, 200)
                mock_require_path.assert_not_called()
                mock_extract.assert_not_called()
                mock_store.assert_not_called()
            finally:
                app.dependency_overrides.clear()


class TestGraphStatusWriteback(unittest.TestCase):
    """Test that ingest delegates graph status handling to the orchestrator."""

    @patch("app.core.config.get_settings")
    @patch("app.services.kb_service.index_kb_chunks", return_value=5)
    @patch("app.services.kb_service._parse_kb_source_document")
    def test_graph_status_skipped_for_ineligible(self, mock_parse, mock_index_chunks, mock_settings):
        from app.services.kb_service import _index_document_chunks
        from app.parsing.types import ParseResult

        mock_settings.return_value = MagicMock(feature_linearrag=True)
        mock_parse.return_value = ParseResult(
            text="test", pages=[{"page_no": 1, "text": "test"}],
            total_pages=1, ocr_pages=0, parse_status="success",
        )

        conn_fetch_results = [
            {"doc_title": "test", "doc_version": "uploaded",
             "visibility_scope": "user", "owner_user_id": "u1",
             "source_file_id": "f1", "doc_type": "unknown"},
            {"folder_id": None},
            None,  # not bound
        ]
        call_idx = {"i": 0}

        def mock_fetch_one(c, sql, params=None):
            idx = call_idx["i"]
            call_idx["i"] += 1
            return conn_fetch_results[idx] if idx < len(conn_fetch_results) else None

        with patch("app.services.kb_service.fetch_one", side_effect=mock_fetch_one):
            with patch("app.services.trigraph_orchestrator.maybe_build_trigraph") as mock_build:
                with patch("app.services.kb_service._build_document_chunks", return_value=[
                    {"text": f"c{i}", "page_no": 1, "paragraph_id": f"p{i}"} for i in range(5)
                ]):
                    _index_document_chunks(MagicMock(), doc_id="d1", stored_path="/tmp/t.pdf")

                mock_build.assert_called_once_with(
                    unittest.mock.ANY,
                    doc_id="d1",
                    doc_type="unknown",
                    chunk_count=5,
                    is_skill_bound=False,
                    source_channel=None,
                )

    @patch("app.core.config.get_settings")
    @patch("app.services.kb_service.index_kb_chunks", return_value=5)
    @patch("app.services.kb_service._parse_kb_source_document")
    def test_graph_status_disabled_when_linearrag_off(self, mock_parse, mock_index_chunks, mock_settings):
        from app.services.kb_service import _index_document_chunks
        from app.parsing.types import ParseResult

        mock_settings.return_value = MagicMock(feature_linearrag=False)
        mock_parse.return_value = ParseResult(
            text="test", pages=[{"page_no": 1, "text": "test"}],
            total_pages=1, ocr_pages=0, parse_status="success",
        )

        conn_fetch_results = [
            {"doc_title": "test", "doc_version": "uploaded",
             "visibility_scope": "user", "owner_user_id": "u1",
             "source_file_id": "f1", "doc_type": "guideline"},
            {"folder_id": None},
        ]
        call_idx = {"i": 0}

        def mock_fetch_one(c, sql, params=None):
            idx = call_idx["i"]
            call_idx["i"] += 1
            return conn_fetch_results[idx] if idx < len(conn_fetch_results) else None

        with patch("app.services.kb_service.fetch_one", side_effect=mock_fetch_one):
            with patch("app.services.trigraph_orchestrator.maybe_build_trigraph") as mock_build:
                with patch("app.services.kb_service._build_document_chunks", return_value=[
                    {"text": f"c{i}", "page_no": 1, "paragraph_id": f"p{i}"} for i in range(5)
                ]):
                    _index_document_chunks(MagicMock(), doc_id="d1", stored_path="/tmp/t.pdf")

                mock_build.assert_called_once_with(
                    unittest.mock.ANY,
                    doc_id="d1",
                    doc_type="guideline",
                    chunk_count=5,
                    is_skill_bound=False,
                    source_channel=None,
                )


class TestChatFastPathConsumption(unittest.TestCase):
    """Test that Chat _load_attachment_contents uses inline_context fast path
    ONLY when the file is not yet searchable (ingest still in progress)."""

    def test_inline_context_used_when_not_searchable(self):
        """Before ingest completes, inline_context is the fast path."""
        from app.api.v1.chat import _load_attachment_contents

        mock_rows = [{
            "file_id": "f1",
            "original_name": "test.pdf",
            "stored_path": "/tmp/nonexistent.pdf",
            "inline_context": "pre-extracted text from library upload",
            "is_searchable": False,
        }]

        conn = MagicMock()
        with patch("app.api.v1.chat.fetch_all", return_value=mock_rows):
            result = _load_attachment_contents(conn, ["f1"], user_id="u1")

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["content_truncated"], "[PDF 正在后台解析中，暂不可用于问答]")

    def test_inline_context_ignored_when_searchable(self):
        """After ingest succeeds (is_searchable=true), inline_context must NOT be used
        even if it still exists (defense-in-depth against cleanup failure)."""
        from app.api.v1.chat import _load_attachment_contents

        mock_rows = [{
            "file_id": "f1",
            "original_name": "test.pdf",
            "stored_path": "/tmp/test.pdf",
            "inline_context": "stale truncated text",
            "is_searchable": True,
        }]

        conn = MagicMock()
        with patch("app.api.v1.chat.fetch_all", return_value=mock_rows):
            with patch("app.api.v1.chat._read_file_content", return_value="full disk content") as mock_read:
                result = _load_attachment_contents(conn, ["f1"], user_id="u1")

        self.assertEqual(result[0]["content_truncated"], "full disk content")
        mock_read.assert_called_once_with(mock_rows[0], file_id="f1", safety_metadata={})

    def test_fallback_to_disk_when_no_inline_context(self):
        from app.api.v1.chat import _load_attachment_contents

        mock_rows = [{
            "file_id": "f1",
            "original_name": "test.txt",
            "stored_path": "/tmp/test.txt",
            "inline_context": None,
            "is_searchable": False,
        }]

        conn = MagicMock()
        with patch("app.api.v1.chat.fetch_all", return_value=mock_rows):
            with patch("app.api.v1.chat._read_file_content", return_value="disk content") as mock_read:
                result = _load_attachment_contents(conn, ["f1"], user_id="u1")

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["content_truncated"], "disk content")
        mock_read.assert_called_once_with(mock_rows[0], file_id="f1", safety_metadata={})

    def test_empty_string_inline_context_falls_back_to_disk(self):
        """Empty string inline_context should be treated same as None."""
        from app.api.v1.chat import _load_attachment_contents

        mock_rows = [{
            "file_id": "f1",
            "original_name": "test.txt",
            "stored_path": "/tmp/test.txt",
            "inline_context": "",
            "is_searchable": False,
        }]

        conn = MagicMock()
        with patch("app.api.v1.chat.fetch_all", return_value=mock_rows):
            with patch("app.api.v1.chat._read_file_content", return_value="disk") as mock_read:
                result = _load_attachment_contents(conn, ["f1"], user_id="u1")

        self.assertEqual(result[0]["content_truncated"], "disk")
        mock_read.assert_called_once()


class TestLegacyFilesEndpointNoIngest(unittest.TestCase):
    """/files is used by review/sandbox — must NOT create kb_documents or enqueue ingest."""

    @patch("app.api.v1.files.save_uploaded_files", return_value=_mock_batch_result([{
        "file_id": "f1", "original_name": "case.pdf", "stored_path": "/tmp/case.pdf",
        "file_sha256": "abc", "file_size_bytes": 1000,
        "visibility_scope": "user", "owner_user_id": "u1",
        "folder_id": None, "source_channel": "legacy", "lifecycle_status": "active",
    }]))
    def test_legacy_upload_does_not_create_kb_doc(self, mock_save):
        """Review/sandbox files should not enter the library ingest pipeline."""
        from fastapi.testclient import TestClient
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser
        with patch.dict(os.environ, {"FEATURE_MCP": "false"}):
            from app.main import app
            app.dependency_overrides[get_db] = lambda: MagicMock()
            app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="u1", role="member", display_name="Test", auth_method="test")

            try:
                client = TestClient(app)
                import io
                files = [("files", ("case.pdf", io.BytesIO(b"pdf"), "application/pdf"))]
                resp = client.post("/api/v1/files", files=files)

                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.json()["data"]["file_ids"], ["f1"])

                # Verify ingest-related modules are NOT imported by the endpoint
                import app.api.v1.files as files_mod
                with open(files_mod.__file__, "r", encoding="utf-8") as fh:
                    source = fh.read()
                self.assertNotIn("create_pending_kb_document", source)
                self.assertNotIn("enqueue_library_ingest", source)
            finally:
                app.dependency_overrides.clear()


class TestChatUsesLibraryUpload(unittest.TestCase):
    """Keep Chat's temporary PDF fast path separate from Library ingest."""

    @patch("app.services.ingest_service._is_worker_alive", return_value=True)
    @patch("app.api.v1.library.require_local_path", return_value=Path("/resolved/doc.pdf"))
    @patch("app.api.v1.library.store_inline_context")
    @patch("app.api.v1.library.extract_inline_context", return_value="chat fast text")
    @patch("app.api.v1.library.enqueue_library_ingest", return_value="queued")
    @patch("app.api.v1.library.build_upload_response", return_value=[{
        "file_id": "f1", "original_name": "doc.pdf", "visibility_scope": "user",
        "folder_id": None, "source_channel": "library_upload",
        "doc_id": "d1", "parse_status": "pending", "index_status": "queued",
        "is_searchable": False,
    }])
    @patch("app.api.v1.library.create_pending_kb_document", return_value={
        "doc_id": "d1", "parse_status": "pending", "index_status": "pending", "is_searchable": False,
    })
    @patch("app.api.v1.library.save_uploaded_files", return_value=_mock_batch_result([{
        "file_id": "f1", "original_name": "doc.pdf", "stored_path": None,
        "storage_backend": "local", "storage_key": "uploads/doc.pdf",
        "file_sha256": "abc", "file_size_bytes": 1000,
        "visibility_scope": "user", "owner_user_id": "u1",
        "folder_id": None, "source_channel": "library_upload", "lifecycle_status": "active",
    }]))
    def test_chat_pdf_uses_text_layer_without_library_ingest(self, mock_save, mock_pending, mock_response, mock_ingest, mock_extract, mock_store, mock_require_path, _mock_worker_alive):
        """Chat PDF extracts fast text but never creates a durable ingest job."""
        from fastapi.testclient import TestClient
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser
        with patch.dict(os.environ, {"FEATURE_MCP": "false"}):
            from app.main import app
            app.dependency_overrides[get_db] = lambda: MagicMock()
            app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="u1", role="member", display_name="Test", auth_method="test")

            try:
                client = TestClient(app)
                import io
                files = [("files", ("doc.pdf", io.BytesIO(b"pdf"), "application/pdf"))]
                resp = client.post(
                    "/api/v1/library/files/upload",
                    files=files,
                    data={"upload_origin": "chat"},
                )

                self.assertEqual(resp.status_code, 200)
                mock_require_path.assert_called_once()
                mock_extract.assert_called_once_with(Path("/resolved/doc.pdf"), pdf_mode="text_layer_only")
                mock_store.assert_called_once()
                mock_pending.assert_not_called()
                mock_ingest.assert_not_called()
            finally:
                app.dependency_overrides.clear()


class TestInlineContextCleanupAfterIngest(unittest.TestCase):
    """P2 fix: inline_context is cleared after successful ingest."""

    @patch("app.core.config.get_settings")
    @patch("app.services.kb_service.index_kb_chunks", return_value=5)
    @patch("app.services.kb_service._parse_kb_source_document")
    def test_inline_context_cleared_on_ingest_success(self, mock_parse, mock_idx, mock_settings):
        from app.services.kb_service import _index_document_chunks
        from app.parsing.types import ParseResult

        mock_settings.return_value = MagicMock(feature_linearrag=False)
        mock_parse.return_value = ParseResult(
            text="content", pages=[{"page_no": 1, "text": "t"}],
            total_pages=1, ocr_pages=0, parse_status="success",
        )

        conn_fetch_results = [
            {"doc_title": "t", "doc_version": "uploaded",
             "visibility_scope": "user", "owner_user_id": "u1",
             "source_file_id": "f1", "doc_type": "unknown"},
            {"folder_id": None},
        ]
        call_idx = {"i": 0}

        def mock_fetch_one(c, sql, params=None):
            idx = call_idx["i"]
            call_idx["i"] += 1
            return conn_fetch_results[idx] if idx < len(conn_fetch_results) else None

        with patch("app.services.kb_service.fetch_one", side_effect=mock_fetch_one):
            with patch("app.services.kb_service.execute") as mock_exec:
                with patch("app.services.kb_service._build_document_chunks", return_value=[
                    {"text": f"c{i}", "page_no": 1, "paragraph_id": f"p{i}"} for i in range(3)
                ]):
                    _index_document_chunks(MagicMock(), doc_id="d1", stored_path="/tmp/t.pdf")

                # Find the inline_context cleanup call
                cleanup_calls = [
                    c for c in mock_exec.call_args_list
                    if "inline_context" in str(c[0][1]) and "NULL" in str(c[0][1])
                ]
                self.assertEqual(len(cleanup_calls), 1, "Should clear inline_context after ingest")
                # Verify it targets the correct file_id
                params = cleanup_calls[0][0][2]
                self.assertEqual(params, ("f1",))

    @patch("app.core.config.get_settings")
    @patch("app.services.kb_service.index_kb_chunks", return_value=5)
    @patch("app.services.kb_service._parse_kb_source_document")
    def test_no_cleanup_when_no_source_file(self, mock_parse, mock_idx, mock_settings):
        from app.services.kb_service import _index_document_chunks
        from app.parsing.types import ParseResult

        mock_settings.return_value = MagicMock(feature_linearrag=False)
        mock_parse.return_value = ParseResult(
            text="content", pages=[{"page_no": 1, "text": "t"}],
            total_pages=1, ocr_pages=0, parse_status="success",
        )

        conn_fetch_results = [
            {"doc_title": "t", "doc_version": "uploaded",
             "visibility_scope": "user", "owner_user_id": "u1",
             "source_file_id": None, "doc_type": "unknown"},
            # No folder_id lookup since source_file_id is None
        ]
        call_idx = {"i": 0}

        def mock_fetch_one(c, sql, params=None):
            idx = call_idx["i"]
            call_idx["i"] += 1
            return conn_fetch_results[idx] if idx < len(conn_fetch_results) else None

        with patch("app.services.kb_service.fetch_one", side_effect=mock_fetch_one):
            with patch("app.services.kb_service.execute") as mock_exec:
                with patch("app.services.kb_service._build_document_chunks", return_value=[
                    {"text": f"c{i}", "page_no": 1, "paragraph_id": f"p{i}"} for i in range(3)
                ]):
                    _index_document_chunks(MagicMock(), doc_id="d1", stored_path="/tmp/t.pdf")

                cleanup_calls = [
                    c for c in mock_exec.call_args_list
                    if "inline_context" in str(c[0][1])
                ]
                self.assertEqual(len(cleanup_calls), 0, "Should NOT clear inline_context when no source_file_id")

    @patch("app.core.config.get_settings")
    @patch("app.services.kb_service.index_kb_chunks", return_value=5)
    @patch("app.services.kb_service._parse_kb_source_document")
    @patch("app.services.kb_service.resolve_file_reference_path")
    def test_stored_path_fallback_uses_unified_resolver(
        self,
        mock_resolve_file_reference_path,
        mock_parse,
        mock_idx,
        mock_settings,
    ):
        from app.services.kb_service import _index_document_chunks
        from app.parsing.types import ParseResult

        mock_settings.return_value = MagicMock(feature_linearrag=False)
        mock_parse.return_value = ParseResult(
            text="content", pages=[{"page_no": 1, "text": "t"}],
            total_pages=1, ocr_pages=0, parse_status="success",
        )
        mock_resolve_file_reference_path.return_value = Path("/tmp/resolved.pdf")

        conn_fetch_results = [
            {"doc_title": "t", "doc_version": "uploaded",
             "visibility_scope": "user", "owner_user_id": "u1",
             "source_file_id": None, "doc_type": "unknown"},
        ]
        call_idx = {"i": 0}

        def mock_fetch_one(c, sql, params=None):
            idx = call_idx["i"]
            call_idx["i"] += 1
            return conn_fetch_results[idx] if idx < len(conn_fetch_results) else None

        with patch("app.services.kb_service.fetch_one", side_effect=mock_fetch_one):
            with patch("app.services.kb_service._build_document_chunks", return_value=[
                {"text": f"c{i}", "page_no": 1, "paragraph_id": f"p{i}"} for i in range(3)
            ]):
                _index_document_chunks(MagicMock(), doc_id="d1", stored_path="/tmp/t.pdf")

        mock_resolve_file_reference_path.assert_called_once_with("/tmp/t.pdf")


if __name__ == "__main__":
    unittest.main()
