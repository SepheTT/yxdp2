from tests.support import test_env  # noqa: F401
import asyncio
import json
import os
import threading
import unittest
import uuid
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from app.services import document_ingest_request_service as requests
from app.services import library_file_service as library


class OcrParseProgressTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ["TEST_PG_DSN"], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.schema = "ocr_progress_" + uuid.uuid4().hex
        self.conn.execute(f"CREATE SCHEMA {self.schema}")
        self.conn.execute(f"SET search_path TO {self.schema}")
        self.conn.execute("""CREATE TABLE document_ingest_requests(
            request_id text PRIMARY KEY, source_document_id text, request_status text,
            lease_owner_token text, lease_epoch integer, lease_expires_at timestamptz,
            stage_receipts_json text, last_completed_stage text, failure_code text,
            created_at text, updated_at text)""")
        self.conn.execute("""INSERT INTO document_ingest_requests VALUES(
            'r','d','running','synthetic-attempt',1,NOW()+interval '10 minutes',
            '{"request_created":{"stage":"request_created"}}','request_created',NULL,'2026','2026')""")
        self.conn.commit()
        self.addCleanup(self.cleanup_schema)

    def cleanup_schema(self):
        self.conn.rollback()
        self.conn.execute(f"DROP SCHEMA {self.schema} CASCADE")
        self.conn.commit()

    def write(self, n, recognized=None, **kwargs):
        progress={"total_pages": 10, "processed_pages": n,
                  "recognized_pages": n if recognized is None else recognized,
                  "failed_pages": 0 if recognized is None else n-recognized}
        requests.record_parse_progress(self.conn, request_id="r", lease_owner_token="synthetic-attempt",
                                       lease_epoch=1, progress=progress, **kwargs)
        self.conn.commit()

    def row(self):
        return self.conn.execute("SELECT * FROM document_ingest_requests WHERE request_id='r'").fetchone()

    def test_progress_durable_monotonic_and_not_a_stage_completion(self):
        self.write(4)
        self.write(2)
        self.write(10, recognized=9)
        row=self.row()
        self.assertEqual(requests.parse_progress(row), {"total_pages":10, "processed_pages":10,
            "recognized_pages":9, "failed_pages":1})
        self.assertEqual(row["last_completed_stage"], "request_created")
        self.assertIn("request_created", requests.load_stage_receipts(row))
        with psycopg.connect(os.environ["TEST_PG_DSN"], row_factory=dict_row) as other:
            persisted=other.execute(f"SELECT * FROM {self.schema}.document_ingest_requests").fetchone()
            self.assertEqual(requests.parse_progress(persisted), requests.parse_progress(row))

    def test_stale_owner_terminal_and_invalid_progress_cannot_write(self):
        self.write(2)
        for status in ("cancelled", "failed", "success"):
            self.conn.execute("UPDATE document_ingest_requests SET request_status=%s",(status,))
            with self.assertRaises(requests.LeaseLost): self.write(4)
        self.conn.execute("UPDATE document_ingest_requests SET request_status='running',lease_epoch=2")
        with self.assertRaises(requests.LeaseLost): self.write(4)
        self.conn.execute("UPDATE document_ingest_requests SET lease_epoch=1")
        with self.assertRaisesRegex(ValueError,"invalid_parse_progress"):
            self.write(11)
        self.assertEqual(requests.parse_progress(self.row())["processed_pages"],2)

    def test_api_projection_and_old_or_malformed_receipts_fallback(self):
        self.write(6)
        rows=[{"doc_id":"d"}]
        library._attach_latest_ingest_request_fields(self.conn,rows)
        self.assertEqual(rows[0]["parse_progress"]["recognized_pages"],6)
        self.assertEqual(rows[0]["latest_ingest_request_status"],"running")
        for value in (None,"{}", "not json", '{"parser_progress":{"total_pages":0}}'):
            self.assertIsNone(requests.parse_progress({"stage_receipts_json":value}))

    def test_reclaimed_lease_resets_only_its_own_progress(self):
        self.write(8)
        self.conn.execute("UPDATE document_ingest_requests SET lease_epoch=2")
        requests.record_parse_progress(self.conn,request_id="r",lease_owner_token="synthetic-attempt",
            lease_epoch=2,progress={"total_pages":10,"processed_pages":0,"recognized_pages":0,"failed_pages":0})
        self.assertEqual(requests.parse_progress(self.row())["processed_pages"],0)


class OcrWorkerCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_arq_cancel_signals_the_sync_parser(self):
        import sys
        import importlib
        # Legacy route tests install an arq stub while importing their modules.
        # This cancellation test needs the actual worker import contract.
        modules = self.enterContext(patch.dict(sys.modules))
        if "arq" in sys.modules and not hasattr(sys.modules["arq"], "__path__"):
            for name in list(sys.modules):
                if name == "arq" or name.startswith("arq."):
                    sys.modules.pop(name)
        kb_worker = importlib.import_module("app.kb_worker")
        started=threading.Event()
        stopped=threading.Event()
        def run(conn, *, request_id, cancel_event):
            started.set()
            if cancel_event.wait(5): stopped.set()
            return {"status":"failed"}
        with patch.object(kb_worker,"get_conn"), patch("app.services.canonical_ingest_service.run_canonical_ingest",side_effect=run):
            task=asyncio.create_task(kb_worker.index_kb_document({},"d","r"))
            await asyncio.to_thread(started.wait,3)
            self.assertTrue(started.is_set())
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
            await asyncio.to_thread(stopped.wait,3)
            self.assertTrue(stopped.is_set())
