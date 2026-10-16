"""Ops script: rebuild a document's retrieval projection from stored IR."""
import contextlib
import importlib.util
import io
import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "ops" / "rebuild_document_projection.py"
spec = importlib.util.spec_from_file_location("rebuild_document_projection", SCRIPT)
ops = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ops)

IR = {"document_ir": {"tables": [
    {"table_id": "t1", "order_index": 1, "page_no": 3, "caption": ["表 3 设备参数"]},
    {"table_id": "t2", "order_index": 2, "page_no": 4, "caption": ["表 3 设备参数（续）"],
     "_continuation_source_table_id": "t1"}]}}


def run(argv, *, mode="active", document=None):
    out = io.StringIO()
    conn = MagicMock()
    document = {"doc_title": "某设备手册", "active_parse_run_id": "parse-1"} if document is None else document
    with patch("app.core.config.get_settings"), \
            patch("app.core.database.get_conn", return_value=contextlib.nullcontext(conn)), \
            patch("app.core.database.fetch_one", return_value=document), \
            patch("app.services.document_ingest_contract.unified_ingest_mode", return_value=mode), \
            patch("app.services.document_ir_repository_service.load_document_ir", return_value=IR), \
            patch("app.services.document_retrieval_projection_service.resolve_table_continuations",
                  side_effect=lambda ir: ir), \
            patch("app.services.document_ingest_request_service.create_ingest_request",
                  return_value={"request_id": "req-1"}) as create, \
            patch("app.services.canonical_ingest_service.run_canonical_ingest",
                  return_value={"request_id": "req-1", "status": "success", "parse_run_id": "parse-1",
                                "projection_id": "proj-2"}) as ingest, \
            contextlib.redirect_stdout(out):
        code = ops.main(argv)
    return code, [json.loads(line) for line in out.getvalue().splitlines()], create, ingest


class RebuildDocumentProjectionTests(unittest.TestCase):
    def test_dry_run_lists_continuations_and_writes_nothing(self):
        code, rows, create, ingest = run(["--dry-run", "doc-1"])
        self.assertEqual(code, 0)
        self.assertEqual(rows[0]["status"], "planned")
        self.assertEqual(rows[0]["continuation_tables"],
                         [{"order_index": 2, "page_no": 4, "caption": ["表 3 设备参数（续）"]}])
        create.assert_not_called()
        ingest.assert_not_called()

    def test_execute_runs_projection_repair_on_active_parse_run(self):
        code, rows, create, ingest = run(["--execute", "doc-1"])
        self.assertEqual(code, 0)
        self.assertEqual(create.call_args.kwargs["operation_kind"], "projection_repair")
        self.assertEqual(create.call_args.kwargs["target_parse_run_id"], "parse-1")
        ingest.assert_called_once()
        self.assertEqual(rows[0]["projection_id"], "proj-2")

    def test_execute_stops_unless_ingest_mode_is_active(self):
        code, rows, create, _ = run(["--execute", "doc-1"], mode="shadow")
        self.assertEqual(code, 2)
        self.assertEqual(rows, [{"status": "stopped", "reason": "ingest_mode_not_active"}])
        create.assert_not_called()

    def test_missing_document_is_reported_and_fails(self):
        code, rows, create, _ = run(["--execute", "doc-x"], document={})
        self.assertEqual(code, 1)
        self.assertEqual(rows[0]["status"], "not_found")
        create.assert_not_called()


if __name__ == "__main__":
    unittest.main()
