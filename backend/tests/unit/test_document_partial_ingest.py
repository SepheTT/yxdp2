"""Offline regressions for blank pages and locally attributable table failures."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pymupdf as fitz

from app.parsing import vlm_ocr_parser as parser
from app.parsing.types import ParseResult
from app.services import document_parse_orchestrator_service as orchestrator
from app.services import document_table_page_safety_service as safety
from app.services import document_ingest_contract as contract


def paragraph(index: int, text: str) -> dict:
    return {"item_id": f"text-{index}", "type": "text", "page_idx": index,
            "order_index": 0, "bbox": [0, 0, 1000, 1000], "content": {"text": text}}


class DocumentPartialIngestTests(unittest.TestCase):
    def setUp(self):
        serial = patch.object(parser, "_batch_concurrency", return_value=1)
        serial.start()
        self.addCleanup(serial.stop)
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "source.pdf"

    def make_pdf(self, texts):
        with fitz.open() as pdf:
            for text in texts:
                page = pdf.new_page()
                if text:
                    page.insert_text((72, 72), text)
            pdf.save(self.path)

    def parsed(self):
        texts = ["SAFE_FIRST", "EXCLUDED_TABLE_BETA", "SAFE_LAST"]
        self.make_pdf(texts)
        table = {"item_id": "bad-table", "type": "table", "page_idx": 1,
                 "order_index": 0, "content": {"html": "<table></table>"}}
        return ParseResult(
            text="\n\n".join(texts),
            pages=[{"page_no": i + 1, "text": text, "source": "vlm_ocr"} for i, text in enumerate(texts)],
            total_pages=3, ocr_pages=3, parse_status="success",
            metadata={"structured_content": {
                "schema_version": "mineru_structured_content/v1", "pagination_trusted": True,
                "pages": [{"page_idx": i, "items": [table if i == 1 else paragraph(i, text)]}
                          for i, text in enumerate(texts)], "tables": [table],
            }},
        )

    def execute(self, parsed, *, degradation=True):
        plan = orchestrator.build_parse_plan(
            source_path=self.path, requested_strategy="mineru_table_first", ocr_transmission_authorized=True,
        )
        # Preserve the historical whole-page receipt replay tests. New source-
        # bound admission is exercised by test_mineru_content_admission.
        plan["parser_contract_version"] = "kb_parser/v14"
        plan["parse_plan_hash"] = orchestrator.canonical_hash({k: v for k, v in plan.items() if k != "parse_plan_hash"})
        with patch.object(orchestrator, "parse_pdf_routed", return_value=parsed):
            return orchestrator.execute_parse_plan(
                source_path=self.path, plan=plan, allow_table_page_degradation=degradation,
            )

    def test_50_physical_pages_keep_two_blanks_without_ocr_or_page_shift(self):
        self.make_pdf(["" if i in {5, 49} else f"PAGE_{i + 1}" for i in range(50)])

        def batch(doc, indexes, path, **kwargs):
            texts = [doc[i].get_text().strip() for i in indexes]
            return parser._OcrBatchOutput(texts=texts, structured_content={
                "schema_version": "mineru_structured_content/v1", "pagination_trusted": True,
                "pages": [{"page_idx": i, "items": [paragraph(i, text)]} for i, text in enumerate(texts)],
                "tables": [],
            })

        settings = SimpleNamespace(vlm_ocr_enabled=True, vlm_ocr_internal_token="test", vlm_ocr_max_pages=100)
        with patch.object(parser, "get_settings", return_value=settings), \
             patch.object(parser, "_ocr_batch", side_effect=batch) as calls, \
             patch.object(parser, "_retry_single_page_rotations") as rotate:
            parsed = parser.parse_pdf_with_vlm(self.path, force_all_pages=True)
        self.assertEqual(parsed.parse_status, "success")
        self.assertEqual(parsed.total_pages, 50)
        self.assertEqual(parsed.parse_failed_pages, 0)
        self.assertEqual(parsed.ocr_pages, 48)
        self.assertEqual([p["page_no"] for p in parsed.pages], list(range(1, 51)))
        self.assertEqual([p["page_no"] for p in parsed.pages if p["source"] == "confirmed_blank"], [6, 50])
        sent = [idx for call in calls.call_args_list for idx in call.args[1]]
        self.assertEqual(sent, [i for i in range(50) if i not in {5, 49}])
        rotate.assert_not_called()
        accepted = self.execute(parsed)
        self.assertEqual(accepted.metadata["structured_content"]["pages"][6]["items"][0]["content"]["text"], "PAGE_7")

    def test_batch_local_item_ids_become_unique_across_batches(self):
        # The OCR adapter numbers items per submitted PDF (mineru_p{local}_i{n}),
        # so every batch restarts at mineru_p1_*. Identity must stay unique
        # document-wide while page items and top-level tables stay paired.
        self.make_pdf([f"PAGE_{i + 1}" for i in range(30)])

        def batch(doc, indexes, path, **kwargs):
            texts = [doc[i].get_text().strip() for i in indexes]
            table = {"item_id": "mineru_p1_i2", "type": "table", "page_idx": 0, "order_index": 1,
                     "content": {"html": "<table><tr><td>T</td></tr></table>"}}
            pages = [{"page_idx": local, "items": [
                {**paragraph(local, text), "item_id": f"mineru_p{local + 1}_i1"},
                *([table] if local == 0 else []),
            ]} for local, text in enumerate(texts)]
            return parser._OcrBatchOutput(texts=texts, structured_content={
                "schema_version": "mineru_structured_content/v1", "pagination_trusted": True,
                "pages": pages, "tables": [table],
            })

        settings = SimpleNamespace(vlm_ocr_enabled=True, vlm_ocr_internal_token="test", vlm_ocr_max_pages=100)
        with patch.object(parser, "get_settings", return_value=settings), \
             patch.object(parser, "_batch_max_pages", return_value=24), \
             patch.object(parser, "_ocr_batch", side_effect=batch) as calls:
            parsed = parser.parse_pdf_with_vlm(self.path, force_all_pages=True)

        self.assertEqual(len(calls.call_args_list), 2)
        structured = parsed.metadata["structured_content"]
        page_ids = [(page["page_idx"], item["item_id"]) for page in structured["pages"] for item in page["items"]]
        self.assertEqual(len({item_id for _page, item_id in page_ids}), len(page_ids))
        page_tables = {(page["page_idx"], item["item_id"]) for page in structured["pages"]
                       for item in page["items"] if item["type"] == "table"}
        top_tables = {(table["page_idx"], table["item_id"]) for table in structured["tables"]}
        self.assertEqual(page_tables, top_tables)
        self.assertEqual({page_idx for page_idx, _ in top_tables}, {0, 24})

    def test_faint_vector_image_annotation_and_extraction_failure_are_not_blank(self):
        with fitz.open() as pdf:
            page = pdf.new_page()
            self.assertTrue(parser._is_confirmed_blank_page(page, ""))
            page.draw_line((70, 70), (80, 70), color=(0.99, 0.99, 0.99), width=0.1)
            self.assertFalse(parser._is_confirmed_blank_page(page, ""))
            page = pdf.new_page()
            page.add_text_annot((72, 72), "VISIBLE_NOTE")
            self.assertFalse(parser._is_confirmed_blank_page(page, ""))
            page = pdf.new_page()
            pixmap = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 2, 2), False)
            pixmap.clear_with(255)
            page.insert_image(fitz.Rect(20, 20, 100, 100), pixmap=pixmap)
            self.assertFalse(parser._is_confirmed_blank_page(page, ""))
        self.assertFalse(parser._is_confirmed_blank_page(SimpleNamespace(), ""))

    def test_local_empty_table_excludes_only_its_page_and_preserves_raw_parse(self):
        parsed = self.parsed()
        original = copy.deepcopy(parsed)
        accepted = self.execute(parsed)
        receipt = accepted.metadata["table_page_safety"]
        self.assertEqual(receipt["excluded_page_numbers"], [2])
        self.assertEqual(receipt["reason_codes"], ["structured_table_matrix_empty"])
        filtered = safety.filter_parse_result_for_table_page_safety(accepted)
        self.assertEqual([p["page_no"] for p in filtered.pages], [1, 2, 3])
        self.assertEqual([p["text"] for p in filtered.pages], ["SAFE_FIRST", "", "SAFE_LAST"])
        self.assertEqual(filtered.metadata["structured_content"]["tables"], [])
        self.assertEqual(parsed.metadata["structured_content"], original.metadata["structured_content"])
        self.assertEqual(parsed.text, original.text)

    def test_local_content_conflict_missing_candidate_and_duplicate_isolate_page(self):
        parsed = self.parsed()
        structured = parsed.metadata["structured_content"]
        page_table = structured["pages"][1]["items"][0]
        page_table["content"] = {"html": "<table><tr><td>A</td></tr></table>"}
        structured["tables"] = [{**page_table, "content": {"html": "<table><tr><td>B</td></tr></table>"}}]
        for variant, expected in [("conflict", "structured_table_content_mismatch"),
                                  ("missing", "structured_table_candidate_missing"),
                                  ("duplicate", "structured_table_identity_mismatch")]:
            with self.subTest(variant=variant):
                sample = copy.deepcopy(parsed)
                payload = sample.metadata["structured_content"]
                if variant == "missing":
                    payload["tables"] = []
                    payload["pages"][1]["items"] = [paragraph(1, "EXCLUDED_TABLE_BETA")]
                    payload["table_candidate_pages"] = [1]
                elif variant == "duplicate":
                    payload["tables"] *= 2
                result = self.execute(sample)
                self.assertEqual(result.metadata["table_page_safety"]["excluded_page_numbers"], [2])
                self.assertIn(expected, result.metadata["table_page_safety"]["reason_codes"])

    def test_untrusted_pagination_and_cross_page_identity_still_fail(self):
        parsed = self.parsed()
        for failure in ["pagination", "item_page", "missing_page"]:
            with self.subTest(failure=failure):
                sample = copy.deepcopy(parsed)
                payload = sample.metadata["structured_content"]
                if failure == "pagination":
                    payload["pagination_trusted"] = False
                    payload["fallback_reason"] = "ordered_coverage_below_threshold"
                elif failure == "item_page":
                    payload["pages"][1]["items"][0]["page_idx"] = 0
                else:
                    payload["pages"].pop()
                with self.assertRaises(orchestrator.DocumentParseOrchestratorError) as raised:
                    self.execute(sample)
                if failure == "pagination":
                    self.assertEqual(raised.exception.code, "structured_pagination_untrusted")
                    self.assertEqual(raised.exception.detail["pagination_failure_reasons"], ["ordered_coverage_below_threshold"])

    def test_opt_out_and_no_usable_content_still_fail(self):
        parsed = self.parsed()
        with self.assertRaisesRegex(orchestrator.DocumentParseOrchestratorError, "structured_table_matrix_empty"):
            self.execute(copy.deepcopy(parsed), degradation=False)
        for idx in [0, 2]:
            parsed.pages[idx]["text"] = ""
            parsed.metadata["structured_content"]["pages"][idx]["items"] = []
        with self.assertRaisesRegex(orchestrator.DocumentParseOrchestratorError, "document_no_usable_content"):
            self.execute(parsed)

    def test_repair_failure_preserves_provider_pagination_and_precise_reason(self):
        for trust in [True, False]:
            payload = parser._mark_structured_repair_failed(
                {"pagination_trusted": trust}, page_numbers=[3, 4], suspect_item_count=1,
            )
            self.assertIs(payload["pagination_trusted"], trust)
            detail = orchestrator._structured_repair_failure_detail(payload, reason="structured_table_matrix_empty", page_numbers=[5])
            self.assertEqual(detail["page_numbers"], [5])
            self.assertEqual(detail["retry_page_count"], 2)
            self.assertEqual(detail["table_repair_failure_reasons"], ["single_page_table_repair_failed"])

    def test_failed_optional_repair_preserves_primary_batch_for_local_isolation(self):
        parsed = self.parsed()
        with fitz.open(self.path) as doc, patch.object(parser, "_ocr_prepared_batch", side_effect=RuntimeError("VLM OCR returned failed")):
            output = parser._repair_provider_structured_output(
                doc=doc, page_indices=[0, 1, 2], original_path=self.path,
                texts=[page["text"] for page in parsed.pages],
                structured_content=parsed.metadata["structured_content"], trace_context=None,
            )
        self.assertEqual(output.texts, [page["text"] for page in parsed.pages])
        parsed.metadata["structured_content"] = output.structured_content
        receipt = self.execute(parsed).metadata["table_page_safety"]
        self.assertEqual(receipt["excluded_page_numbers"], [2])
        self.assertEqual(output.structured_content["structured_repair_events"][0]["reason"], "single_page_table_repair_request_failed")

    def test_parser_identity_changes_only_for_full_page_strategies(self):
        for strategy in ["mineru_table_first", "force_vlm_ocr", "fast", "vlm_ocr"]:
            args = dict(source_file_sha256="abc", effective_parse_strategy=strategy, parse_policy_snapshot={})
            before = contract.parse_fact_identity_hash(**args, parser_contract_version="kb_parser/v12")
            after = contract.parse_fact_identity_hash(**args)
            self.assertEqual(before == after, strategy in {"fast", "vlm_ocr"})
            before_input = contract.parse_input_identity_hash(**args, parser_backend_version="kb_parser/v12")
            self.assertEqual(before_input == contract.parse_input_identity_hash(**args), strategy in {"fast", "vlm_ocr"})

    def test_canonical_ir_projection_and_persisted_raw_keep_exclusion_boundary(self):
        from app.services import canonical_ingest_service as canonical
        from app.services import document_ir_repository_service as repository
        from app.services import document_visual_structure_service as visual
        from app.services.document_structure_annotation_service import build_document_structure_annotation
        from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3

        parsed = self.execute(self.parsed())
        raw = copy.deepcopy(parsed.metadata["structured_content"])
        # The OCR response is a fixture; all IR, coverage, annotation,
        # projection and artifact hash/serialization code below is real.
        with patch.object(visual, "prepare_document_ir_visual_structures") as visual_calls:
            bundle = canonical._build_ir_bundle(
                conn=None, source_path=self.path,
                document={"doc_id": "doc-1", "source_file_id": "file-1", "file_sha256": "a" * 64},
                parse_run_id="prun-1", parsed=parsed,
                parse_plan=parsed.metadata["parse_plan"], parse_policy_snapshot={}, created_by="test",
            )
        visual_calls.assert_not_called()
        ir = bundle["document_ir"]
        self.assertNotIn("EXCLUDED_TABLE_BETA", json.dumps(ir))
        self.assertNotIn("EXCLUDED_TABLE_BETA", json.dumps(bundle["source_packet"]))
        self.assertEqual({b["page_no"] for b in ir["blocks"]}, {1, 3})
        annotation = build_document_structure_annotation(ir, source_document_id="doc-1", parse_run_id="prun-1", annotation_id="dsa-1")
        projection = build_document_retrieval_projection_v3(
            ir, annotation, source_document_id="doc-1", parse_run_id="prun-1", projection_id="drp-1",
            embedding_identity={"model": "test", "revision": "test", "dimension": 16},
            table_page_safety=bundle["table_page_safety"],
        )
        projected_text = json.dumps(projection)
        self.assertIn("SAFE_FIRST", projected_text)
        self.assertIn("SAFE_LAST", projected_text)
        self.assertNotIn("EXCLUDED_TABLE_BETA", projected_text)
        self.assertEqual(projection["stats"]["table_page_safety"]["excluded_page_numbers"], [2])
        warnings = canonical._document_ir_warning_codes(ir, table_page_safety=bundle["table_page_safety"])
        self.assertIn("table_pages_excluded", warnings)
        with patch.dict("os.environ", {"DOCUMENT_IR_STORAGE_ROOT": str(Path(self.temp.name) / "artifacts")}):
            persisted = repository.persist_document_ir(
                source_document_id="doc-1", parse_run_id="prun-1", projection_write_token="test-token",
                manifest=bundle["manifest"], source_packet=bundle["source_packet"], document_ir=ir,
                structural_packet=bundle["structural_packet"], structure_map=bundle["structure_map"],
                raw_ocr_payload=parsed.metadata["structured_content"], table_page_safety=bundle["table_page_safety"],
            )
            loaded = repository.verify_document_ir_artifacts(persisted["artifact_paths"], expected_document_ir_hash=ir["ir_hash"])
        self.assertEqual(loaded[repository.RAW_OCR_FILE], raw)
        self.assertEqual(loaded[repository.TABLE_PAGE_SAFETY_FILE]["reason_codes"], ["structured_table_matrix_empty"])


if __name__ == "__main__":
    unittest.main()
