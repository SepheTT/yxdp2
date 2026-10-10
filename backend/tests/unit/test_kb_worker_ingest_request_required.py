"""The KB ingest worker refuses a doc-only payload.

`index_kb_document` used to adopt a payload without a `request_id` by minting a
`migration` request itself. That inverts the boundary it was supposed to sit
behind: the request row plus the migration allowlist is what every producer must
pass through before a document may be re-ingested, and a consumer that grants
it to itself makes the audit trail meaningless. The doc-only case now fails
closed — no request, no pipeline, no database access — while the canonical
`doc_id + request_id` payload is untouched.
"""
from __future__ import annotations

import asyncio
import threading
import unittest
from unittest.mock import ANY, MagicMock, patch

import app.kb_worker as kw


class IndexKbDocumentRequiresRequestTests(unittest.TestCase):
    def test_doc_only_payload_is_rejected_without_touching_the_database(self):
        with patch.object(kw, "get_conn") as get_conn, \
             patch("app.services.canonical_ingest_service.run_canonical_ingest") as run:
            result = asyncio.run(kw.index_kb_document({}, "doc-1"))

        self.assertEqual(result, {"doc_id": "doc-1", "status": "rejected_missing_request_id"})
        get_conn.assert_not_called()
        run.assert_not_called()

    def test_blank_request_id_is_rejected_like_a_missing_one(self):
        with patch.object(kw, "get_conn") as get_conn:
            result = asyncio.run(kw.index_kb_document({}, "doc-1", "   "))

        self.assertEqual(result["status"], "rejected_missing_request_id")
        get_conn.assert_not_called()

    def test_no_migration_request_is_created_for_a_doc_only_payload(self):
        with patch("app.services.document_ingest_request_service.create_ingest_request") as create, \
             patch.object(kw, "get_conn"):
            asyncio.run(kw.index_kb_document({}, "doc-1"))

        create.assert_not_called()

    def test_doc_id_plus_request_id_still_runs_the_canonical_pipeline(self):
        conn = MagicMock()
        with patch.object(kw, "get_conn") as get_conn, \
             patch("app.services.canonical_ingest_service.run_canonical_ingest",
                   return_value={"request_id": "req-1", "status": "success"}) as run:
            get_conn.return_value.__enter__.return_value = conn
            result = asyncio.run(kw.index_kb_document({}, "doc-1", "req-1"))

        self.assertEqual(result, {"doc_id": "doc-1", "request_id": "req-1", "status": "success"})
        run.assert_called_once_with(conn, request_id="req-1", cancel_event=ANY)
        self.assertIsInstance(run.call_args.kwargs["cancel_event"], threading.Event)
        self.assertFalse(run.call_args.kwargs["cancel_event"].is_set())

    def test_doc_only_projection_repair_is_rejected_without_touching_the_database(self):
        with patch.object(kw, "get_conn") as get_conn, \
             patch("app.services.canonical_ingest_service.run_canonical_ingest") as run:
            result = asyncio.run(kw.reindex_kb_document({}, "doc-1"))

        self.assertEqual(result, {"doc_id": "doc-1", "status": "rejected_missing_request_id"})
        get_conn.assert_not_called()
        run.assert_not_called()

    def test_projection_repair_with_request_id_runs_the_canonical_pipeline(self):
        conn = MagicMock()
        with patch.object(kw, "get_conn") as get_conn, \
             patch("app.services.canonical_ingest_service.run_canonical_ingest",
                   return_value={"request_id": "req-1", "status": "success"}) as run:
            get_conn.return_value.__enter__.return_value = conn
            result = asyncio.run(kw.reindex_kb_document({}, "doc-1", "req-1"))

        self.assertEqual(result, {"doc_id": "doc-1", "request_id": "req-1", "status": "success"})
        run.assert_called_once_with(conn, request_id="req-1")

    def test_legacy_drain_handler_on_the_review_queue_also_fails_closed(self):
        # The one producer still enqueueing single-argument jobs reaches the
        # canonical worker through this shim; it must not be a way in either.
        from app.worker import index_kb_document as drain_handler

        with patch.object(kw, "get_conn") as get_conn:
            result = asyncio.run(drain_handler({}, "doc-1", stored_path="/old/storage/a.pdf"))

        self.assertEqual(result["status"], "rejected_missing_request_id")
        get_conn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
