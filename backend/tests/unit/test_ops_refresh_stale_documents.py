"""Ops script: find documents left behind by an ingest-rule upgrade and redo them without OCR."""
import contextlib
import importlib.util
import io
import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.document_ingest_contract import STRUCTURE_RULESET_VERSION

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "ops" / "refresh_stale_documents.py"
spec = importlib.util.spec_from_file_location("refresh_stale_documents", SCRIPT)
ops = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ops)


def row(doc_id, **overrides):
    return {"doc_id": doc_id, "active_parse_run_id": "parse-" + doc_id, "original_name": doc_id + ".pdf",
            "file_sha256": "sha256:abc", "run_file_sha256": "abc", "structure_repair_id": None,
            "run_strategy": "mineru_table_first", "ruleset_version": STRUCTURE_RULESET_VERSION,
            "continuation_tables": 0, "parse_fact_identity_hash": "fact-current",
            "parse_policy_snapshot_json": "{}", "markup_chunks": 0, **overrides}


def saved(*, dropped=(), policy=None, raw=True, tables=()):
    ir = {"tables": list(tables), **({"mineru_content_policy": policy} if policy else {})}
    return {"document_ir": ir, "raw_ocr_payload": {"pages": []} if raw else None,
            "table_page_safety": {"excluded_page_numbers": list(dropped)} if dropped else None}


CONTINUED = [{"table_id": "t1"}, {"table_id": "t2", "_continuation_source_table_id": "t1"}]
DOCS = {
    "current": (row("current"), saved()),
    "dropped": (row("dropped"), saved(dropped=[22, 23])),
    "dropped-fixed-file": (row("dropped-fixed-file", structure_repair_id="rep-1"), saved(dropped=[5])),
    "old-rules": (row("old-rules", ruleset_version="document_structure_rules/v12"), saved()),
    "continued": (row("continued"), saved(tables=CONTINUED)),
    "old-parser": (row("old-parser", parse_fact_identity_hash="fact-old"), saved(policy="mineru_source_bound/v1")),
    "old-web-page": (row("old-web-page", run_strategy="fast", original_name="甲硝唑片.html", markup_chunks=291), saved()),
    "old-text-pdf": (row("old-text-pdf", run_strategy="fast", parse_fact_identity_hash="fact-old"), saved()),
}


def run(argv, *, mode="active", docs=DOCS, ingest_error=None, placeholders=None):
    out = io.StringIO()
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = [r for r, _ in docs.values()]
    by_run = {r["active_parse_run_id"]: s for r, s in docs.values()}
    with patch("app.core.config.get_settings"), \
            patch("app.core.database.get_conn", return_value=contextlib.nullcontext(conn)), \
            patch("app.services.document_ingest_contract.unified_ingest_mode", return_value=mode), \
            patch("app.services.document_ingest_contract.parse_fact_identity_hash", return_value="fact-current"), \
            patch("app.services.document_ir_repository_service.load_document_ir", side_effect=lambda c, r: by_run[r]), \
            patch("app.services.document_retrieval_projection_service.resolve_table_continuations",
                  side_effect=lambda ir: ir), \
            patch.object(ops, "placeholder_vectors", side_effect=lambda c, d: (placeholders or {}).get(d, 0)), \
            patch("app.services.document_ingest_request_service.create_ingest_request",
                  side_effect=lambda c, **kw: {"request_id": "req-" + kw["doc_id"]}) as create, \
            patch("app.services.canonical_ingest_service.run_canonical_ingest",
                  return_value={"status": "success", "parse_run_id": "parse-new", "projection_id": "proj-new"},
                  side_effect=ingest_error) as ingest, \
            contextlib.redirect_stdout(out):
        code = ops.main(argv)
    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    return code, {x["doc_id"]: x for x in lines if "doc_id" in x}, lines[-1], create, ingest


class RefreshStaleDocumentsTests(unittest.TestCase):
    def test_scan_picks_one_action_per_stale_document_and_writes_nothing(self):
        code, items, summary, create, ingest = run(["--scan"])
        self.assertEqual(code, 0)
        self.assertEqual({k: v["action"] for k, v in items.items()},
                         {"dropped": "replay", "dropped-fixed-file": "needs_ocr",
                          "old-rules": "projection", "continued": "projection", "old-parser": "replay",
                          "old-web-page": "reparse"})
        self.assertEqual(items["old-parser"]["reasons"], ["parser_rules:old"])
        self.assertEqual(items["old-rules"]["reasons"], ["old_ruleset:document_structure_rules/v12"])
        self.assertEqual(items["continued"]["reasons"], ["continuations:0->1"])
        self.assertEqual(summary["live_documents"], 8)
        self.assertNotIn("old-text-pdf", items)
        create.assert_not_called()
        ingest.assert_not_called()

    def test_placeholder_vectors_are_rebuilt_as_a_projection(self):
        _, items, _, _, _ = run(["--scan"], docs={"current": DOCS["current"]}, placeholders={"current": 64})
        self.assertEqual((items["current"]["action"], items["current"]["reasons"]),
                         ("projection", ["placeholder_vectors:64"]))

    def test_placeholder_vector_count_compares_each_point_with_its_hash(self):
        from app.llm.embedding import _hash_embed
        from app.retrieval.vector_qdrant import _point_id

        conn = MagicMock()
        conn.execute.return_value.fetchall.return_value = [
            {"chunk_id": "c1", "text": "妊娠期禁用"}, {"chunk_id": "c2", "text": "哺乳期慎用"}]
        points = [{"id": _point_id("c1"), "vector": _hash_embed("妊娠期禁用", dim=4)},
                  {"id": _point_id("c2"), "vector": [0.5, 0.5, 0.5, 0.5]}]
        settings = MagicMock(vector_backend="qdrant", qdrant_url="http://q", qdrant_collection="kb",
                             embedding_api_key="key", llm_api_key="", embedding_dim=4)
        with patch("app.core.config.get_settings", return_value=settings), \
                patch("app.retrieval.vector_qdrant._qdrant_request", return_value=(200, {"result": points})):
            self.assertEqual(ops.placeholder_vectors(conn, "doc"), 1)
            settings.embedding_api_key = ""
            self.assertEqual(ops.placeholder_vectors(conn, "doc"), 0)

    def test_reparse_without_a_saved_result_is_only_reported(self):
        _, items, _, _, _ = run(["--scan"], docs={"d": (row("d"), saved(dropped=[1], raw=False))})
        self.assertEqual(items["d"]["action"], "needs_ocr")
        _, items, _, _, _ = run(["--scan"], docs={"d": (row("d", parse_fact_identity_hash="fact-old",
                                                          file_sha256="sha256:changed"), saved())})
        self.assertEqual(items["d"]["action"], "needs_ocr")

    def test_execute_replays_or_rebuilds_and_never_sends_needs_ocr_documents(self):
        code, items, summary, create, ingest = run(["--execute"])
        self.assertEqual(code, 0)
        kinds = {c.kwargs["doc_id"]: c.kwargs["operation_kind"] for c in create.call_args_list}
        self.assertEqual(kinds, {"dropped": "ensure", "old-rules": "projection_repair", "continued": "projection_repair",
                                 "old-parser": "ensure", "old-web-page": "reparse"})
        self.assertEqual(create.call_args_list[1].kwargs["target_parse_run_id"], "parse-old-rules")
        self.assertEqual(ingest.call_count, 5)
        self.assertNotIn("status", items["dropped-fixed-file"])
        self.assertEqual(summary["status:success"], 5)

    def test_execute_stops_unless_ingest_mode_is_active(self):
        code, items, summary, create, _ = run(["--execute"], mode="shadow")
        self.assertEqual(code, 2)
        self.assertEqual(summary, {"status": "stopped", "reason": "ingest_mode_not_active"})
        create.assert_not_called()

    def test_failed_redo_is_reported_and_fails_the_run(self):
        code, items, summary, _, _ = run(["--execute"], docs={"old-rules": DOCS["old-rules"]},
                                         ingest_error=RuntimeError("boom"))
        self.assertEqual(code, 1)
        self.assertEqual(items["old-rules"]["status"], "error")
        self.assertEqual(items["old-rules"]["error"], "RuntimeError: boom")
        self.assertEqual(summary["status:error"], 1)

if __name__ == "__main__":
    unittest.main()
