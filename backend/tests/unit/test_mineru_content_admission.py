"""Source identity is required; agreement with a second text extractor is not."""
import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import fitz

from app.parsing.types import ParseResult
from app.services import document_parse_orchestrator_service as parser
from app.services import document_mineru_ir_service as mineru
from app.services.document_table_page_safety_service import filter_parse_result_for_table_page_safety


class MineruContentAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "source.pdf"
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((72, 72), "Damaged native text layer has no reliable correspondence to OCR.")
            pdf.save(self.path)
        self.source_hash = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.body = {"item_id": "body", "type": "text", "page_idx": 0,
                     "bbox": [100, 200, 900, 300], "content": {"text": "MinerU keeps the complete source paragraph."}}
        self.table = {"item_id": "table", "type": "table", "page_idx": 0,
                      "bbox": [100, 400, 900, 600], "content": {"html": "<table><tr><td>Grade</td><td>III</td></tr></table>"}}
        self.raw = {"schema_version": "mineru_structured_content/v1", "pagination_trusted": True,
                    "pages": [{"page_idx": 0, "items": [self.body, self.table]}], "tables": [self.table]}

    def parse(self, raw=None):
        plan = parser.build_parse_plan(source_path=self.path, requested_strategy="mineru_table_first", ocr_transmission_authorized=True)
        parsed = ParseResult(text=self.body["content"]["text"], pages=[{"page_no": 1, "text": self.body["content"]["text"]}],
                             total_pages=1, ocr_pages=1, parse_status="success", metadata={"structured_content": raw or self.raw})
        with patch.object(parser, "parse_pdf_routed", return_value=parsed):
            return parser.execute_parse_plan(source_path=self.path, plan=plan, allow_table_page_degradation=True)

    def test_text_difference_does_not_exclude_page_or_modify_raw(self):
        original = copy.deepcopy(self.raw)
        result = self.parse()
        self.assertNotIn("table_page_safety", result.metadata)
        self.assertEqual(result.metadata["structured_content"], original)
        self.assertEqual(result.metadata["table_page_alignment"]["different_page_numbers"], [1])

    def test_source_bound_body_retains_all_mineru_text(self):
        blocks = mineru.normalize_mineru_blocks(manifest={"source_file_sha256": self.source_hash,
            "mineru_content_policy": "mineru_source_bound/v1"}, structured_content=self.raw, source_path=self.path)
        self.assertEqual([b["text"] for b in blocks], [self.body["content"]["text"]])
        self.assertEqual(blocks[0]["source_boundary_status"], "ocr_accepted")

    def test_empty_table_does_not_remove_body_or_other_table(self):
        raw = copy.deepcopy(self.raw)
        bad = {**self.table, "item_id": "empty", "content": {"html": "<table></table>"}}
        raw["tables"].append(bad); raw["pages"][0]["items"].append(bad)
        result = filter_parse_result_for_table_page_safety(self.parse(raw))
        self.assertEqual([x["item_id"] for x in result.metadata["structured_content"]["tables"]], ["table"])
        self.assertIn(self.body, result.metadata["structured_content"]["pages"][0]["items"])

    def test_wrong_page_is_still_rejected(self):
        raw = copy.deepcopy(self.raw); raw["pages"][0]["items"][0]["page_idx"] = 2
        with self.assertRaises(parser.DocumentParseOrchestratorError): self.parse(raw)

    def test_mismatched_source_never_gets_ocr_admission(self):
        blocks = mineru.normalize_mineru_blocks(manifest={"source_file_sha256": "0" * 64,
            "mineru_content_policy": mineru.MINERU_CONTENT_POLICY}, structured_content=self.raw, source_path=self.path)
        self.assertTrue(all(b["source_boundary_status"] == "unresolved" for b in blocks))

    def test_saved_payload_replay_checks_file_raw_hash_and_actual_page_count(self):
        from app.services.document_distillation_scope import canonical_hash
        raw = copy.deepcopy(self.raw)
        with patch.object(parser, "parse_pdf_routed", side_effect=AssertionError("OCR must not run")):
            result, plan = parser.replay_mineru_payload(source_path=self.path, raw_payload=raw,
                expected_file_sha256=self.source_hash, expected_raw_hash=canonical_hash(raw))
        self.assertIn(self.body["content"]["text"], result.text)
        self.assertFalse(plan["external_transmission_required"])
        self.assertFalse(plan["external_transmission_authorized"])
        self.assertEqual(plan["parser_execution"], "saved_mineru_replay")
        for file_hash, raw_hash in (("0" * 64, canonical_hash(raw)), (self.source_hash, "sha256:wrong")):
            with self.assertRaises(parser.DocumentParseOrchestratorError):
                parser.replay_mineru_payload(source_path=self.path, raw_payload=raw,
                    expected_file_sha256=file_hash, expected_raw_hash=raw_hash)
        raw["pages"].append({"page_idx": 1, "items": []})
        with self.assertRaises(parser.DocumentParseOrchestratorError):
            parser.replay_mineru_payload(source_path=self.path, raw_payload=raw,
                expected_file_sha256=self.source_hash, expected_raw_hash=canonical_hash(raw))

    def test_excluded_table_text_cannot_reenter_through_flat_page_fallback(self):
        raw = copy.deepcopy(self.raw)
        raw["tables"][0]["content"] = {"html": "<table></table>"}
        parsed = self.parse(raw)
        parsed.pages[0]["text"] += "\nBAD_TABLE_FALLBACK"
        filtered = filter_parse_result_for_table_page_safety(parsed)
        self.assertNotIn("BAD_TABLE_FALLBACK", filtered.text)
        self.assertIn(self.body["content"]["text"], filtered.text)

    def test_projection_and_exact_read_accept_new_receipt_and_reject_tampering(self):
        from app.services.document_distillation_pipeline import build_source_packet
        from app.services.document_distillation_ir_service import build_document_ir
        from app.services.document_structure_annotation_service import build_document_structure_annotation
        from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3, validate_document_retrieval_projection_v3
        parsed = self.parse()
        manifest = {"source_id": "d", "source_title": "test", "source_file_sha256": self.source_hash,
                    "parse_run_id": "p", "parse_strategy": "mineru_table_first"}
        packet, _ = build_source_packet(manifest, parsed)
        ir = build_document_ir(manifest=manifest, source_packet=packet, parsed=parsed, source_path=self.path)
        annotation = build_document_structure_annotation(ir, source_document_id="d", parse_run_id="p", annotation_id="a")
        projection = build_document_retrieval_projection_v3(ir, annotation, source_document_id="d", parse_run_id="p", projection_id="v",
            embedding_identity={"model": "fixture", "revision": "1", "dimension": 8})
        self.assertTrue(any(self.body["content"]["text"] in c["text"] for c in projection["chunks"]))
        bad = copy.deepcopy(projection)
        chunk = next(c for c in bad["chunks"] if c["chunk_kind"] == "body")
        chunk["source_ref"]["source_boundary_receipt"]["source_file_sha256"] = "wrong"
        with self.assertRaises(ValueError):
            validate_document_retrieval_projection_v3(bad, document_ir=ir, structure_annotation=annotation)

    def resolve(self):
        from app.services import canonical_ingest_service as canonical
        return canonical._resolve_parse_run(MagicMock(),
            claimed={"request_id": "request", "created_by": "owner"},
            document={"doc_id": "d", "active_parse_run_id": "old", "source_file_id": "file", "file_sha256": self.source_hash},
            operation="ensure", identity_hash="new-input", parse_fact_identity_hash="new-fact",
            resolved_policy={"snapshot": {"external_transmission_authorized": True}, "effective_strategy": "mineru_table_first"},
            source_path=self.path, owner_token="owner", lease_epoch=1, write_token="write", heartbeat=MagicMock())

    def test_canonical_ensure_rebuilds_saved_raw_without_ocr_or_visual_model(self):
        from app.services import canonical_ingest_service as canonical
        from app.services.document_distillation_scope import canonical_hash
        saved = {"document_ir": {}, "raw_ocr_payload": self.raw, "raw_artifact_hash": canonical_hash(self.raw)}
        with patch.object(canonical, "fetch_one", side_effect=[None, None, None,
                 {"source_file_sha256": self.source_hash, "structure_repair_id": None}, {"file_sha256": self.source_hash}]), \
             patch.object(canonical, "execute"), patch.object(canonical.requests, "record_incremental_request_identity"), \
             patch.object(canonical.requests, "record_stage"), \
             patch.object(canonical.ir_repo, "load_document_ir", return_value=saved), \
             patch.object(canonical, "_parse_source", side_effect=AssertionError("must reuse raw")) as parse, \
             patch.object(canonical, "_build_ir_bundle", side_effect=RuntimeError("bundle-ready")) as build:
            with self.assertRaisesRegex(RuntimeError, "bundle-ready"):
                self.resolve()
        parse.assert_not_called()
        parsed = build.call_args.kwargs["parsed"]
        self.assertEqual(parsed.metadata["reused_parse_run_id"], "old")
        self.assertEqual(parsed.metadata["structured_content"], self.raw)
        with patch("app.services.document_visual_structure_service.prepare_document_ir_visual_structures",
                   side_effect=AssertionError("migration must not call visual models")) as visual:
            bundle = canonical._build_ir_bundle(**build.call_args.kwargs)
        visual.assert_not_called()
        self.assertEqual(bundle["document_ir"]["mineru_content_policy"], mineru.MINERU_CONTENT_POLICY)
        self.assertIn(self.body["content"]["text"], [b["text"] for b in bundle["document_ir"]["blocks"]])

    def test_canonical_ensure_replays_saved_raw_built_under_older_rules(self):
        from app.services import canonical_ingest_service as canonical
        from app.services.document_distillation_scope import canonical_hash
        saved = {"document_ir": {"mineru_content_policy": mineru.MINERU_CONTENT_POLICY},
                 "raw_ocr_payload": self.raw, "raw_artifact_hash": canonical_hash(self.raw)}
        with patch.object(canonical, "fetch_one", side_effect=[None, None, None,
                 {"source_file_sha256": self.source_hash, "structure_repair_id": None}, {"file_sha256": self.source_hash}]), \
             patch.object(canonical, "execute"), patch.object(canonical.requests, "record_incremental_request_identity"), \
             patch.object(canonical.requests, "record_stage"), \
             patch.object(canonical.ir_repo, "load_document_ir", return_value=saved), \
             patch.object(canonical, "_parse_source", side_effect=AssertionError("must reuse raw")) as parse, \
             patch.object(canonical, "_build_ir_bundle", side_effect=RuntimeError("bundle-ready")):
            with self.assertRaisesRegex(RuntimeError, "bundle-ready"):
                self.resolve()
        parse.assert_not_called()

    def test_canonical_ensure_cannot_replace_manual_repair_after_policy_change(self):
        from app.services import canonical_ingest_service as canonical
        with patch.object(canonical, "fetch_one", return_value={"parse_run_id": "manual",
                 "base_parse_fact_identity_hash": "old-fact", "parse_fact_identity_hash": "manual-fact"}) as fetch, \
             patch.object(canonical, "execute") as execute, \
             patch.object(canonical, "_parse_source") as parse:
            with self.assertRaisesRegex(canonical.CanonicalIngestError, "mineru_rebuild_preserve_manual_repair"):
                self.resolve()
        self.assertEqual(fetch.call_count, 1)
        execute.assert_not_called()
        parse.assert_not_called()

    def test_new_policy_does_not_activate_native_candidate_exclusion(self):
        from app.services.document_distillation_ir_service import _strict_candidate_isolation_active
        manifest = {"parse_policy_snapshot": {"visual_structure": {"policy": "local_trusted", "mode": "active",
            "table_candidate_isolation_mode": "active", "table_candidate_negative_benchmark_verified": True,
            "table_candidate_negative_benchmark_receipt": "sha256:" + "0" * 64}}}
        self.assertTrue(_strict_candidate_isolation_active(manifest))
        self.assertFalse(_strict_candidate_isolation_active({**manifest, "mineru_content_policy": mineru.MINERU_CONTENT_POLICY}))

    def test_legacy_doc_uses_existing_portable_parser(self):
        from app.parsing.non_pdf_parser import parse_non_pdf_document
        path = Path(self.tmp.name) / "source.doc"; path.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1"))
        expected = ParseResult(text="document", pages=[{"page_no": 1, "text": "document"}], total_pages=1, ocr_pages=0, parse_status="success")
        with patch("app.core.config.get_settings", return_value=SimpleNamespace(non_pdf_parser_backend="legacy")), \
             patch("app.parsing.anydoc_parser.parse_with_anydoc", return_value=expected) as parse:
            self.assertIs(parse_non_pdf_document(path), expected)
            parse.assert_called_once_with(path)
