from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.parsing.types import ParseResult
from app.services import document_distillation_ir_service as ir_service
from app.services import document_parse_orchestrator_service as orchestrator
from app.services import document_source_coverage_service as coverage_service


class DocumentParseOrchestratorServiceTests(unittest.TestCase):
    def test_table_preview_prefers_canonical_ir_shape_over_null_legacy_projection(self):
        document_ir = {
            "parse_run_id": "parse-1",
            "tables": [
                {
                    "table_id": "table-1",
                    "row_count": 7,
                    "column_count": 6,
                    "matrix_status": "untrusted",
                    "slot_map": [],
                }
            ],
            "table_cells": [],
        }
        with patch.object(
            orchestrator,
            "fetch_one",
            return_value={
                "table_id": "table-1",
                "row_count": None,
                "column_count": None,
                "matrix_status": "untrusted",
            },
        ), patch.object(orchestrator, "fetch_all", return_value=[]), patch.object(
            orchestrator, "load_document_ir"
        ) as load_ir:
            preview = orchestrator.load_document_table_preview(
                object(),
                parse_run_id="parse-1",
                table_id="table-1",
                document_ir=document_ir,
            )

        self.assertEqual(7, preview["row_count"])
        self.assertEqual(6, preview["column_count"])
        self.assertEqual("untrusted", preview["matrix_status"])
        load_ir.assert_not_called()

    def test_mineru_table_first_requires_explicit_authorization(self):
        with self.assertRaisesRegex(orchestrator.DocumentParseOrchestratorError, "ocr_transmission_not_authorized"):
            orchestrator.build_parse_plan(
                source_path=Path("/tmp/source.pdf"),
                requested_strategy="mineru_table_first",
                ocr_transmission_authorized=False,
            )

    def test_non_pdf_is_forced_to_local_fast_parse(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.docx"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=False,
        )
        self.assertEqual(plan["effective_strategy"], "fast")
        self.assertFalse(plan["external_transmission_required"])

    def test_txt_and_docx_plans_bind_their_versioned_parser_contracts(self):
        from app.parsing.non_pdf_parser import (
            DOCX_TEXT_PARSE_CONTRACT_VERSION,
            PLAIN_TEXT_PARSE_CONTRACT_VERSION,
        )

        txt_plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.txt"),
            requested_strategy="fast",
            ocr_transmission_authorized=False,
        )
        docx_plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.docx"),
            requested_strategy="fast",
            ocr_transmission_authorized=False,
        )

        self.assertEqual(
            txt_plan["parser_contract_version"],
            PLAIN_TEXT_PARSE_CONTRACT_VERSION,
        )
        self.assertNotEqual(txt_plan["parse_plan_hash"], docx_plan["parse_plan_hash"])
        self.assertEqual(
            docx_plan["parser_contract_version"],
            DOCX_TEXT_PARSE_CONTRACT_VERSION,
        )

    def test_mineru_table_first_routes_all_pages_and_preserves_plan(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=True,
        )
        result = ParseResult(
            text="正文",
            pages=[{"page_no": 1, "text": "正文", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [
                        {
                            "page_idx": 0,
                            "items": [
                                {
                                    "item_id": "text-1",
                                    "type": "text",
                                    "page_idx": 0,
                                    "content": {"text": "正文"},
                                }
                            ],
                        }
                    ],
                    "tables": [],
                }
            },
        )
        with patch.object(orchestrator, "parse_pdf_routed", return_value=result) as routed:
            parsed = orchestrator.execute_parse_plan(
                source_path=Path("/tmp/source.pdf"),
                plan=plan,
                trace_context={"run_id": "run-1"},
            )
        routed.assert_called_once_with(
            Path("/tmp/source.pdf"),
            parse_strategy="mineru_table_first",
            trace_context={"run_id": "run-1"},
        )
        self.assertEqual(parsed.parse_sources, ["mineru_table_first"])
        self.assertEqual(parsed.metadata["parse_plan"]["parse_plan_hash"], plan["parse_plan_hash"])

    def test_mineru_table_first_fails_when_structured_pages_are_missing(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=True,
        )
        result = ParseResult(
            text="只有压平文本",
            pages=[{"page_no": 1, "text": "只有压平文本", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={},
        )
        with patch.object(orchestrator, "parse_pdf_routed", return_value=result):
            with self.assertRaisesRegex(orchestrator.DocumentParseOrchestratorError, "mineru_structured_payload_missing"):
                orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

        result.metadata = {
            "structured_content": {
                "schema_version": "unknown/v1",
                "pages": [{"page_idx": 0, "items": []}],
                "tables": [],
            }
        }
        with patch.object(orchestrator, "parse_pdf_routed", return_value=result):
            with self.assertRaisesRegex(orchestrator.DocumentParseOrchestratorError, "mineru_structured_payload_missing"):
                orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

    def test_mineru_table_first_fails_when_structured_pages_do_not_cover_pdf(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=True,
        )
        result = ParseResult(
            text="第一页",
            pages=[
                {"page_no": 1, "text": "第一页", "source": "vlm_ocr"},
                {"page_no": 2, "text": "", "source": "ocr_failed"},
            ],
            total_pages=2,
            ocr_pages=1,
            parse_status="success",
            parse_failed_pages=1,
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [{"page_idx": 0, "items": []}],
                    "tables": [],
                }
            },
        )
        with patch.object(orchestrator, "parse_pdf_routed", return_value=result):
            with self.assertRaisesRegex(orchestrator.DocumentParseOrchestratorError, "mineru_page_coverage_incomplete"):
                orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

    def test_force_vlm_ocr_fails_when_structured_pages_do_not_cover_pdf(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="force_vlm_ocr",
            ocr_transmission_authorized=True,
        )
        result = ParseResult(
            text="三页 OCR 正文",
            pages=[
                {"page_no": 1, "text": "第一页", "source": "vlm_ocr"},
                {"page_no": 2, "text": "第二页", "source": "vlm_ocr"},
                {"page_no": 3, "text": "第三页", "source": "vlm_ocr"},
            ],
            total_pages=3,
            ocr_pages=3,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [{"page_idx": 1, "items": []}],
                    "tables": [],
                }
            },
        )
        with patch.object(orchestrator, "parse_pdf_routed", return_value=result):
            with self.assertRaisesRegex(
                orchestrator.DocumentParseOrchestratorError,
                "force_vlm_ocr_page_coverage_incomplete",
            ):
                orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

    def test_full_page_structured_parse_rejects_untrusted_selfhost_pagination(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=True,
        )
        result = ParseResult(
            text="正文",
            pages=[{"page_no": 1, "text": "正文", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [{"page_idx": 0, "items": []}],
                    "tables": [],
                    "pagination_trusted": False,
                    "fallback_reasons": ["ordered_coverage_below_threshold"],
                }
            },
        )
        with patch.object(orchestrator, "parse_pdf_routed", return_value=result):
            with self.assertRaisesRegex(orchestrator.DocumentParseOrchestratorError, "structured_pagination_untrusted"):
                orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

    def test_force_vlm_ocr_rejects_contentless_structured_page_for_nonempty_text(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="force_vlm_ocr",
            ocr_transmission_authorized=True,
        )
        result = ParseResult(
            text="正文",
            pages=[{"page_no": 1, "text": "正文", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [{"page_idx": 0, "items": []}],
                    "tables": [],
                }
            },
        )
        with patch.object(orchestrator, "parse_pdf_routed", return_value=result):
            with self.assertRaisesRegex(
                orchestrator.DocumentParseOrchestratorError,
                "force_vlm_ocr_page_coverage_incomplete",
            ):
                orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

    def test_full_page_table_content_routes_unmapped_prose_to_coverage_review(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=True,
        )
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "content": {
                "html": (
                    "<table><tr><th>药物</th><th>推荐</th></tr>"
                    "<tr><td>A</td><td>是</td></tr></table>"
                )
            },
        }
        result = ParseResult(
            text="孕期说明应评估个体风险 药物 推荐 A 是",
            pages=[{"page_no": 1, "text": "孕期说明应评估个体风险 药物 推荐 A 是", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [{"page_idx": 0, "items": [table]}],
                    "tables": [table],
                }
            },
        )

        with patch.object(orchestrator, "parse_pdf_routed", return_value=result):
            parsed = orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

        document_ir = ir_service.build_document_ir(
            manifest={
                "run_id": "run-1",
                "parse_run_id": "parse-1",
                "source_id": "document:file-1",
                "source_title": "共识",
                "source_file_sha256": "source-sha",
                "parse_strategy": "mineru_table_first",
            },
            source_packet={
                "blocks": [
                    {
                        "block_id": "flat-page-1",
                        "page_no": 1,
                        "text": result.pages[0]["text"],
                        "block_hash": "sha256:flat-page-1",
                    }
                ]
            },
            parsed=parsed,
        )
        fallback = next(block for block in document_ir["blocks"] if block["block_kind"] == "unmapped_source_text")
        self.assertIn("孕期说明", fallback["text"])
        ledger = coverage_service.build_source_coverage_ledger(document_ir)
        fallback_unit = next(unit for unit in ledger["units"] if unit["unit_type"] == "block")
        self.assertEqual(fallback_unit["coverage_status"], "needs_human_review")

    def test_full_page_table_only_text_is_covered_by_structured_html(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=True,
        )
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "content": {
                "html": (
                    "<table><tr><th>药物</th><th>推荐</th></tr>"
                    "<tr><td>A</td><td>是</td></tr></table>"
                )
            },
        }
        result = ParseResult(
            text="药物 推荐 A 是",
            pages=[{"page_no": 1, "text": "药物 推荐 A 是", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [{"page_idx": 0, "items": [table]}],
                    "tables": [table],
                }
            },
        )

        with patch.object(orchestrator, "parse_pdf_routed", return_value=result):
            parsed = orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

        self.assertEqual(parsed.parse_sources, ["mineru_table_first"])

    def test_empty_mineru_table_fails_closed_before_native_text_alignment(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=True,
        )
        empty_table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "content": {"html": "", "text": "", "table_type": "simple_table"},
        }
        result = ParseResult(
            text="国家基本药物目录 2026年版\n4",
            pages=[
                {
                    "page_no": 1,
                    "text": "国家基本药物目录 2026年版\n4",
                    "source": "vlm_ocr",
                }
            ],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [
                        {
                            "page_idx": 0,
                            "items": [
                                empty_table,
                                {
                                    "item_id": "header-1",
                                    "type": "page_header",
                                    "page_idx": 0,
                                    "order_index": 2,
                                    "content": {"text": "国家基本药物目录 2026年版"},
                                },
                            ],
                        }
                    ],
                    "tables": [empty_table],
                }
            },
        )
        with patch.object(orchestrator, "parse_pdf_routed", return_value=result), patch.object(
            orchestrator, "parse_pdf_fast"
        ) as native_parse:
            with self.assertRaises(orchestrator.DocumentParseOrchestratorError) as raised:
                orchestrator.execute_parse_plan(
                    source_path=Path("/tmp/source.pdf"),
                    plan=plan,
                )

        self.assertEqual(raised.exception.code, "structured_table_matrix_empty")
        self.assertEqual(
            raised.exception.detail,
            {
                "reason": "structured_table_matrix_empty",
                "page_numbers": [1],
                "suspect_item_count": 1,
                "retry_page_count": 0,
                "original_call_count": 0,
                "repair_http_attempt_limit": 0,
                "rotation_page_count": 0,
                "rotation_logical_call_count": 0,
                "rotation_http_attempt_limit": 0,
            },
        )
        native_parse.assert_not_called()

    def test_legacy_native_table_candidate_degraded_to_paragraph_fails_closed(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=True,
        )
        plan["parser_contract_version"] = "kb_parser/v14"
        plan["parse_plan_hash"] = orchestrator.canonical_hash({k: v for k, v in plan.items() if k != "parse_plan_hash"})
        paragraph = {
            "item_id": "paragraph-1",
            "type": "paragraph",
            "page_idx": 0,
            "order_index": 1,
            "content": {"text": "序号 品种名称 剂型"},
        }
        result = ParseResult(
            text="序号 品种名称 剂型",
            pages=[{"page_no": 1, "text": "序号 品种名称 剂型", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [{"page_idx": 0, "items": [paragraph]}],
                    "tables": [],
                }
            },
        )

        with patch.object(orchestrator, "parse_pdf_routed", return_value=result), patch.object(
            orchestrator, "_native_table_candidate_page_numbers", return_value={1}
        ), patch.object(orchestrator, "parse_pdf_fast") as native_parse:
            with self.assertRaises(orchestrator.DocumentParseOrchestratorError) as raised:
                orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

        self.assertEqual(raised.exception.code, "structured_table_candidate_missing")
        self.assertEqual(raised.exception.detail["page_numbers"], [1])
        self.assertEqual(raised.exception.detail["suspect_item_count"], 1)
        native_parse.assert_not_called()

    def test_no_table_code_and_numbered_prose_are_not_rejected_as_missing_tables(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=True,
        )
        cases = (
            ("code", "def one(): pass\ndef two(): pass\ndef three(): pass"),
            ("paragraph", "1 安装依赖\n2 运行服务\n3 检查日志"),
        )
        for item_type, text in cases:
            with self.subTest(item_type=item_type):
                item = {
                    "item_id": f"{item_type}-1",
                    "type": item_type,
                    "page_idx": 0,
                    "order_index": 1,
                    "bbox": [120.0, 180.0, 900.0, 880.0],
                    "content": {"text": text},
                }
                result = ParseResult(
                    text=text,
                    pages=[{"page_no": 1, "text": text, "source": "vlm_ocr"}],
                    total_pages=1,
                    ocr_pages=1,
                    parse_status="success",
                    parse_sources=["force_vlm_ocr"],
                    metadata={
                        "structured_content": {
                            "schema_version": "mineru_structured_content/v1",
                            "pages": [{"page_idx": 0, "items": [item]}],
                            "tables": [],
                            "table_candidate_pages": [],
                        }
                    },
                )
                native = ParseResult(
                    text=text,
                    pages=[{"page_no": 1, "text": text, "source": "pymupdf"}],
                    total_pages=1,
                    ocr_pages=0,
                    parse_status="success",
                    parse_sources=["pymupdf"],
                )

                with patch.object(orchestrator, "parse_pdf_routed", return_value=result), patch.object(
                    orchestrator, "_native_table_candidate_page_numbers", return_value=set()
                ), patch.object(orchestrator, "parse_pdf_fast", return_value=native):
                    parsed = orchestrator.execute_parse_plan(
                        source_path=Path("/tmp/source.pdf"),
                        plan=plan,
                    )

                self.assertEqual(parsed.parse_status, "success")
                self.assertEqual(parsed.parse_sources, ["mineru_table_first"])
                self.assertEqual(parsed.metadata["table_page_alignment"]["checked_cell_count"], 0)

    def test_page_top_table_content_divergence_fails_closed(self):
        page_table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table><tr><td>第一页内容</td></tr></table>"},
        }
        top_level_table = {
            **page_table,
            "content": {"html": "<table><tr><td>错误供体内容</td></tr></table>"},
        }

        with self.assertRaises(orchestrator.DocumentParseOrchestratorError) as raised:
            orchestrator._validate_mineru_table_page_contract(
                source_path=Path("/tmp/source.pdf"),
                structured_content={
                    "pages": [{"page_idx": 0, "items": [page_table]}],
                    "tables": [top_level_table],
                },
            )

        self.assertEqual(raised.exception.code, "structured_table_content_mismatch")
        self.assertEqual(raised.exception.detail["page_numbers"], [1])
        self.assertEqual(raised.exception.detail["suspect_item_count"], 1)

    def test_empty_page_table_item_with_full_top_level_table_fails_closed(self):
        page_table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table></table>"},
        }
        top_level_table = {
            **page_table,
            "content": {"html": "<table><tr><td>完整内容</td></tr></table>"},
        }

        with self.assertRaises(orchestrator.DocumentParseOrchestratorError) as raised:
            orchestrator._validate_mineru_table_page_contract(
                source_path=Path("/tmp/source.pdf"),
                structured_content={
                    "pages": [{"page_idx": 0, "items": [page_table]}],
                    "tables": [top_level_table],
                },
            )

        self.assertEqual(raised.exception.code, "structured_table_matrix_empty")
        self.assertEqual(raised.exception.detail["page_numbers"], [1])
        self.assertEqual(raised.exception.detail["suspect_item_count"], 1)

    def test_table_page_alignment_accepts_colon_variants_and_one_character_ocr_drift(self):
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "content": {
                "html": (
                    "<table><tr><td>片剂：4:1、7:1</td>"
                    "<td>大黄産虫丸水蜜丸每袋装3克</td></tr></table>"
                )
            },
        }
        native_text = "片剂：4∶1、7∶1 大黄䗪虫丸水蜜丸每袋装3克"
        native = ParseResult(
            text=native_text,
            pages=[{"page_no": 1, "text": native_text, "source": "pymupdf"}],
            total_pages=1,
            ocr_pages=0,
            parse_status="success",
            parse_sources=["pymupdf"],
        )

        with patch.object(orchestrator, "parse_pdf_fast", return_value=native):
            receipt = orchestrator._validate_mineru_table_page_contract(
                source_path=Path("/tmp/source.pdf"),
                structured_content={
                    "pages": [{"page_idx": 0, "items": [table]}],
                    "tables": [table],
                },
            )

        self.assertEqual(receipt["checked_page_numbers"], [1])
        self.assertEqual(receipt["checked_cell_count"], 2)
        self.assertGreaterEqual(receipt["minimum_similarity"], 0.90)
        self.assertEqual(receipt["threshold"], 0.90)

    def test_declared_table_without_native_comparable_text_fails_closed(self):
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table><tr><td>阿莫西林</td></tr></table>"},
        }
        native = ParseResult(
            text="",
            pages=[{"page_no": 1, "text": "", "source": "pymupdf"}],
            total_pages=1,
            ocr_pages=0,
            parse_status="success",
            parse_sources=["pymupdf"],
        )

        with TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.pdf"
            source_path.write_bytes(b"source-present")
            with patch.object(orchestrator, "parse_pdf_fast", return_value=native), patch.object(
                orchestrator, "_native_table_candidate_page_numbers", return_value={1}
            ):
                with self.assertRaises(orchestrator.DocumentParseOrchestratorError) as raised:
                    orchestrator._validate_mineru_table_page_contract(
                        source_path=source_path,
                        structured_content={
                            "pages": [{"page_idx": 0, "items": [table]}],
                            "tables": [table],
                            "table_candidate_pages": [0],
                        },
                    )

        self.assertEqual(raised.exception.code, "structured_table_page_alignment_unavailable")
        self.assertEqual(raised.exception.detail["page_numbers"], [1])
        self.assertEqual(raised.exception.detail["suspect_item_count"], 1)

    def test_table_alignment_key_restores_proven_mineru_latex_renderings(self):
        pairs = (
            (r"$\triangle$", "△"),
            (r"人干扰素 $\alpha 1b$ 注射液: $10\mu g$", "人干扰素α1b注射液∶10μg"),
            (r"维生素 $B_{12}$ Vitamin $B_{12}$", "维生素 B12 Vitamin B12"),
            (r"$FeSO_4 \cdot 7H_2O$", "FeSO4·7H2O"),
            (r"日剂量 $\leqslant 20$ mg", "日剂量≤20 mg"),
            (r"$x \geq 20$", "x≥20"),
            (r"作者 $^{\#a}$", "作者#a"),
        )
        for mineru_text, native_text in pairs:
            with self.subTest(mineru_text=mineru_text):
                self.assertEqual(
                    orchestrator._table_alignment_key(mineru_text),
                    orchestrator._table_alignment_key(native_text),
                )

        self.assertIn(
            r"\unknown",
            orchestrator._table_alignment_key(r"$\unknown{value}$"),
        )
        for unknown_prefix in (r"\mug", r"\triangleleft", r"\alphafoo", r"\leqslantfoo"):
            with self.subTest(unknown_prefix=unknown_prefix):
                self.assertIn(
                    unknown_prefix,
                    orchestrator._table_alignment_key(unknown_prefix),
                )
        self.assertNotEqual(
            orchestrator._table_alignment_key(r"$10\mug$"),
            orchestrator._table_alignment_key("10μg"),
        )

    def test_alignment_decoding_preserves_comparators_numbers_and_markers(self):
        for changed in ("≥20", "<20", "20", "≤200"):
            with self.subTest(changed=changed):
                self.assertNotEqual(
                    orchestrator._table_alignment_key(r"$\leqslant 20$"),
                    orchestrator._table_alignment_key(changed),
                )
        self.assertNotEqual(orchestrator._table_alignment_key(r"$^{\#a}$"), "a")

    def test_alignment_decodes_literal_text_groups_and_star_footnotes(self):
        pairs = (
            (r"$20 \text{ mg}^{\text{a}} \text{或} 40 \text{ mg}^{\text{b}}$", "20 mga或40 mgb"),
            (r"$5 \text{ mg}^{\text{a}} \text{或} 10 \text{ mg}^{\text{b}}$", "5 mga或10 mgb"),
            (r"$+^*$", "+*"),
        )
        for encoded, rendered in pairs:
            with self.subTest(encoded=encoded):
                self.assertEqual(
                    orchestrator._table_alignment_key(encoded),
                    orchestrator._table_alignment_key(rendered),
                )
        for changed in ("20 mg或40 mg", "200 mga或40 mgb", "20 mga或40 mcb"):
            with self.subTest(changed=changed):
                self.assertNotEqual(orchestrator._table_alignment_key(pairs[0][0]),
                                    orchestrator._table_alignment_key(changed))
        self.assertNotEqual(orchestrator._table_alignment_key(r"$+^*$"), "+")

    def test_alignment_does_not_decode_unknown_or_malformed_text_groups(self):
        for encoded, undecoded in (
            (r"$\textual{20 mg}$", r"\textual"),
            (r"$\text{20 mg$", r"\text"),
            (r"$\text{\unknown{20 mg}}$", r"\unknown"),
            (r"$\\text{20 mg}$", r"\\text"),
        ):
            with self.subTest(encoded=encoded):
                self.assertIn(undecoded, orchestrator._table_alignment_key(encoded))

    def test_ppi_table_display_encodings_do_not_exclude_correct_pages(self):
        encoded = (
            (2, r"$+^*$", "+*"),
            (4, r"$20 \text{ mg}^{\text{a}} \text{或} 40 \text{ mg}^{\text{b}}$", "20 mga或40 mgb"),
            (6, r"存在 $\geqslant 2$ 个危险因素", "存在≥2个危险因素"),
        )
        tables = [{"item_id": f"table-{page}", "type": "table", "page_idx": page - 1,
                   "content": {"html": f"<table><tr><td>{text}</td></tr></table>"}}
                  for page, text, _ in encoded]
        structured = {"pages": [{"page_idx": t["page_idx"], "items": [t]} for t in tables],
                      "tables": tables}
        original_hash = orchestrator.canonical_hash(structured)
        native = ParseResult(
            text="\n".join(text for _, _, text in encoded),
            pages=[{"page_no": page, "text": text, "source": "pymupdf"} for page, _, text in encoded],
            total_pages=6, ocr_pages=0, parse_status="success", parse_sources=["pymupdf"],
        )
        with patch.object(orchestrator, "parse_pdf_fast", return_value=native), patch.object(
            orchestrator, "_native_table_candidate_page_numbers", return_value={2, 4, 6}
        ):
            receipt = orchestrator._validate_mineru_table_page_contract(
                source_path=Path("/tmp/nonexistent-ppi-source.pdf"), structured_content=structured,
                allow_table_page_degradation=True,
            )
        self.assertEqual(receipt["contract_version"], "table_page_alignment/v1")
        self.assertEqual(receipt["checked_page_numbers"], [2, 4, 6])
        self.assertEqual(receipt["minimum_similarity"], 1.0)
        self.assertEqual(receipt["threshold"], 0.90)
        self.assertEqual(orchestrator.canonical_hash(structured), original_hash)

    def test_decoded_table_content_on_wrong_page_still_fails_closed(self):
        table = {"item_id": "table-1", "type": "table", "page_idx": 0,
                 "content": {"html": r"<table><tr><td>$\text{20 mg}^{\text{a}}$</td></tr></table>"}}
        native = ParseResult(
            text="其他页正文", pages=[{"page_no": 1, "text": "其他页正文", "source": "pymupdf"}],
            total_pages=1, ocr_pages=0, parse_status="success", parse_sources=["pymupdf"],
        )
        with patch.object(orchestrator, "parse_pdf_fast", return_value=native), patch.object(
            orchestrator, "_native_table_candidate_page_numbers", return_value={1}
        ):
            receipt = orchestrator._validate_mineru_table_page_contract(
                source_path=Path("/tmp/nonexistent-ppi-source.pdf"),
                structured_content={"pages": [{"page_idx": 0, "items": [table]}], "tables": [table]},
                allow_table_page_degradation=True,
            )
        self.assertEqual(receipt["excluded_page_numbers"], [1])
        self.assertEqual(receipt["threshold"], 0.90)

    def test_alignment_failure_receipt_separates_failed_pages_from_retry_pages(self):
        detail = orchestrator._structured_repair_failure_detail(
            {
                "structured_repair_events": [
                    {
                        "page_numbers": [6, 7, 8],
                        "suspect_item_count": 2,
                        "retry_page_count": 3,
                        "original_call_count": 1,
                        "repair_http_attempt_limit": 12,
                    }
                ]
            },
            reason="structured_table_page_alignment_failed",
            page_numbers=[8],
            suspect_item_count=1,
        )

        self.assertEqual(detail["page_numbers"], [8])
        self.assertEqual(detail["suspect_item_count"], 1)
        self.assertEqual(detail["retry_page_count"], 3)
        self.assertEqual(detail["repair_http_attempt_limit"], 12)

    def test_table_page_alignment_rejects_cross_page_table_content(self):
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "content": {
                "html": "<table><tr><td>阿莫西林克拉维酸钾</td></tr></table>"
            },
        }
        native = ParseResult(
            text="苯唑西林 注射剂",
            pages=[{"page_no": 1, "text": "苯唑西林 注射剂", "source": "pymupdf"}],
            total_pages=1,
            ocr_pages=0,
            parse_status="success",
            parse_sources=["pymupdf"],
        )

        with patch.object(orchestrator, "parse_pdf_fast", return_value=native):
            with self.assertRaises(orchestrator.DocumentParseOrchestratorError) as raised:
                orchestrator._validate_mineru_table_page_contract(
                    source_path=Path("/tmp/source.pdf"),
                    structured_content={
                        "pages": [{"page_idx": 0, "items": [table]}],
                        "tables": [table],
                    },
                )

        self.assertEqual(raised.exception.code, "structured_table_page_alignment_failed")
        self.assertEqual(raised.exception.detail["page_numbers"], [1])
        self.assertEqual(raised.exception.detail["suspect_item_count"], 1)

    def test_table_page_alignment_can_emit_signed_exclusion_receipt(self):
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table><tr><td>EXCLUDED_TABLE_BETA</td></tr></table>"},
        }
        native = ParseResult(
            text="SAFE_ALPHA",
            pages=[{"page_no": 1, "text": "SAFE_ALPHA", "source": "pymupdf"}],
            total_pages=1,
            ocr_pages=0,
            parse_status="success",
            parse_sources=["pymupdf"],
        )
        with (
            patch.object(orchestrator, "parse_pdf_fast", return_value=native),
            patch.object(orchestrator, "_native_table_candidate_page_numbers", return_value={1}),
        ):
            receipt = orchestrator._validate_mineru_table_page_contract(
                source_path=Path("/tmp/source.pdf"),
                structured_content={
                    "pages": [{"page_idx": 0, "items": [table]}],
                    "tables": [table],
                },
                allow_table_page_degradation=True,
            )

        self.assertEqual(receipt["contract_version"], "table_page_safety/v1")
        self.assertEqual(receipt["excluded_page_numbers"], [1])
        from app.services.document_table_page_safety_service import (
            validate_table_page_safety_receipt,
        )

        validate_table_page_safety_receipt(receipt)

    @staticmethod
    def _write_text_pdf(path: Path, *, unmappable: bool) -> None:
        """One text page; optionally re-encode its font with non-semantic glyph names."""
        import fitz

        with fitz.open() as pdf:
            page = pdf.new_page()
            # Longer than the fast parser's 50-character page text threshold.
            page.insert_text((72, 72), "Community acquired pneumonia guideline table 0123456789 ABCDEFGHIJ",
                             fontname="Times-Roman")
            if unmappable:
                xref = page.get_fonts(full=True)[0][0]
                differences = " ".join(f"{code} /G{code:02X}" for code in range(33, 127))
                pdf.xref_set_key(xref, "Encoding", f"<</Type/Encoding/Differences[{differences}]>>")
            pdf.save(str(path))

    def test_unmappable_text_layer_is_detected_from_font_dictionaries(self):
        with TemporaryDirectory() as temp_dir:
            garbled = Path(temp_dir) / "garbled.pdf"
            normal = Path(temp_dir) / "normal.pdf"
            self._write_text_pdf(garbled, unmappable=True)
            self._write_text_pdf(normal, unmappable=False)

            self.assertEqual(orchestrator._unmappable_text_layer_pages(garbled, {1}), {1})
            self.assertEqual(orchestrator._unmappable_text_layer_pages(normal, {1}), set())
            self.assertEqual(orchestrator._unmappable_text_layer_pages(garbled, {2}), set())
            self.assertEqual(
                orchestrator._unmappable_text_layer_pages(Path(temp_dir) / "missing.pdf", {1}), set()
            )

    def test_unmappable_text_layer_accepts_ocr_table_without_native_alignment(self):
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table><tr><td>阿莫西林克拉维酸钾</td></tr></table>"},
        }
        structured = {"pages": [{"page_idx": 0, "items": [table]}], "tables": [table]}
        with TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "garbled.pdf"
            self._write_text_pdf(source_path, unmappable=True)
            alignment = orchestrator._validate_mineru_table_page_contract(
                source_path=source_path, structured_content=structured,
            )
            receipt = orchestrator._validate_mineru_table_page_contract(
                source_path=source_path, structured_content=structured, allow_table_page_degradation=True,
            )

        self.assertEqual(alignment["ocr_unverified_page_numbers"], [1])
        self.assertEqual(receipt["ocr_unverified_page_numbers"], [1])
        self.assertEqual(alignment["checked_cell_count"], 0)
        self.assertNotIn("excluded_page_numbers", receipt)

    def test_unmappable_text_layer_still_rejects_empty_table(self):
        table = {"item_id": "table-1", "type": "table", "page_idx": 0,
                 "content": {"html": "<table></table>"}}
        structured = {"pages": [{"page_idx": 0, "items": [table]}], "tables": [table]}
        with TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "garbled.pdf"
            self._write_text_pdf(source_path, unmappable=True)
            receipt = orchestrator._validate_mineru_table_page_contract(
                source_path=source_path, structured_content=structured,
                allow_table_page_degradation=True,
            )
        self.assertEqual(receipt["excluded_page_numbers"], [1])
        self.assertEqual(receipt["reason_codes"], ["structured_table_matrix_empty"])
        self.assertEqual(receipt["ocr_unverified_page_numbers"], [1])

    def test_unmappable_text_layer_body_is_ocr_accepted(self):
        from app.services.document_mineru_ir_service import normalize_mineru_blocks
        from app.services.canonical_ingest_service import _document_ir_warning_codes
        from app.services.document_ingest_contract import WARNING_TEXT_LAYER_UNMAPPABLE_OCR_UNVERIFIED

        structured = {"schema_version": "mineru_structured_content/v1", "tables": [],
                      "pages": [{"page_idx": 0, "items": [{"item_id": "body-1",
                      "page_idx": 0, "type": "paragraph", "order_index": 0,
                      "bbox": [80, 80, 700, 140], "content": {"text": "可核对的中文正文"}}]}]}
        with TemporaryDirectory() as temp_dir:
            garbled = Path(temp_dir) / "garbled.pdf"
            normal = Path(temp_dir) / "normal.pdf"
            self._write_text_pdf(garbled, unmappable=True)
            self._write_text_pdf(normal, unmappable=False)
            manifest = {"source_file_sha256": "sha256:source"}
            accepted = normalize_mineru_blocks(manifest=manifest,
                                                structured_content=structured, source_path=garbled)
            ordinary = normalize_mineru_blocks(manifest=manifest,
                                                structured_content=structured, source_path=normal)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]["source_boundary_status"], "ocr_accepted")
        self.assertEqual(accepted[0]["source_fragment_coverage_status"], "complete")
        self.assertEqual(accepted[0]["source_boundary_receipt"]["reason"], "text_layer_unmappable")
        self.assertNotEqual(ordinary[0]["source_boundary_status"], "ocr_accepted")
        self.assertIn(WARNING_TEXT_LAYER_UNMAPPABLE_OCR_UNVERIFIED,
                      _document_ir_warning_codes({"blocks": accepted}))

    def test_item_declared_on_another_page_is_not_ocr_accepted(self):
        import fitz
        from app.services.document_mineru_ir_service import normalize_mineru_blocks

        with TemporaryDirectory() as temp_dir:
            first = Path(temp_dir) / "first.pdf"
            source = Path(temp_dir) / "two-pages.pdf"
            self._write_text_pdf(first, unmappable=True)
            with fitz.open(first) as pdf:
                page = pdf.new_page()
                page.insert_text((72, 72), "A readable second page with ordinary source text")
                pdf.save(source)
            structured = {"schema_version": "mineru_structured_content/v1", "tables": [],
                          "pages": [{"page_idx": 1, "items": [{"item_id": "wrong-page",
                          "page_idx": 0, "type": "paragraph", "order_index": 0,
                          "bbox": [80, 80, 700, 140], "content": {"text": "错页正文"}}]}]}
            blocks = normalize_mineru_blocks(
                manifest={"source_file_sha256": "sha256:source"},
                structured_content=structured, source_path=source,
            )
        self.assertEqual(len(blocks), 1)
        self.assertNotEqual(blocks[0]["source_boundary_status"], "ocr_accepted")

    def test_boolean_page_identity_is_not_ocr_accepted(self):
        from app.services.document_mineru_ir_service import normalize_mineru_blocks

        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "garbled.pdf"
            self._write_text_pdf(source, unmappable=True)
            structured = {"schema_version": "mineru_structured_content/v1", "tables": [],
                          "pages": [{"page_idx": 0, "items": [{"item_id": "bad-page",
                          "page_idx": False, "type": "paragraph", "order_index": 0,
                          "bbox": [80, 80, 700, 140], "content": {"text": "正文"}}]}]}
            blocks = normalize_mineru_blocks(
                manifest={"source_file_sha256": "sha256:source"},
                structured_content=structured, source_path=source,
            )
        self.assertEqual(len(blocks), 1)
        self.assertNotEqual(blocks[0]["source_boundary_status"], "ocr_accepted")

    def test_alignment_failure_on_readable_text_layer_keeps_failed_reason(self):
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table><tr><td>阿莫西林克拉维酸钾</td></tr></table>"},
        }
        with TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "normal.pdf"
            self._write_text_pdf(source_path, unmappable=False)
            with self.assertRaises(orchestrator.DocumentParseOrchestratorError) as raised:
                orchestrator._validate_mineru_table_page_contract(
                    source_path=source_path,
                    structured_content={"pages": [{"page_idx": 0, "items": [table]}], "tables": [table]},
                )

        self.assertEqual(raised.exception.code, "structured_table_page_alignment_failed")

    def test_full_page_gate_allows_structured_caption_and_footnote_absent_from_flat_table_text(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=True,
        )
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "content": {
                "caption": ["表 1 妊娠用药"],
                "html": (
                    "<table><tr><th>药物</th><th>推荐</th></tr>"
                    "<tr><td>A</td><td>是</td></tr></table>"
                ),
                "footnote": ["注：个体化评估"],
            },
        }
        result = ParseResult(
            text="药物 推荐 A 是",
            pages=[{"page_no": 1, "text": "药物 推荐 A 是", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [{"page_idx": 0, "items": [table]}],
                    "tables": [table],
                }
            },
        )

        with patch.object(orchestrator, "parse_pdf_routed", return_value=result):
            parsed = orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

        self.assertEqual(parsed.parse_sources, ["mineru_table_first"])

    def test_full_page_gate_defers_cross_cell_text_to_auditable_ir_coverage(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=True,
        )
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "content": {"html": "<table><tr><td>16</td><td>24</td></tr></table>"},
        }
        result = ParseResult(
            text="62",
            pages=[{"page_no": 1, "text": "62", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [{"page_idx": 0, "items": [table]}],
                    "tables": [table],
                }
            },
        )

        with patch.object(orchestrator, "parse_pdf_routed", return_value=result):
            parsed = orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

        document_ir = ir_service.build_document_ir(
            manifest={
                "run_id": "run-1",
                "parse_run_id": "parse-1",
                "source_id": "document:file-1",
                "source_title": "共识",
                "source_file_sha256": "source-sha",
                "parse_strategy": "mineru_table_first",
            },
            source_packet={
                "blocks": [
                    {
                        "block_id": "independent-short-body",
                        "page_no": 1,
                        "text": "62",
                        "block_hash": "sha256:62",
                    }
                ]
            },
            parsed=parsed,
        )
        self.assertEqual([block["text"] for block in document_ir["blocks"]], ["62"])
        self.assertEqual(document_ir["blocks"][0]["block_kind"], "unmapped_source_text")

    def test_empty_table_item_is_not_treated_as_page_content(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="force_vlm_ocr",
            ocr_transmission_authorized=True,
        )
        empty_table = {"item_id": "table-1", "type": "table", "page_idx": 0, "content": {}}
        result = ParseResult(
            text="正文",
            pages=[{"page_no": 1, "text": "正文", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [{"page_idx": 0, "items": [empty_table]}],
                    "tables": [empty_table],
                }
            },
        )

        with patch.object(orchestrator, "parse_pdf_routed", return_value=result):
            with self.assertRaisesRegex(
                orchestrator.DocumentParseOrchestratorError,
                "force_vlm_ocr_page_coverage_incomplete",
            ):
                orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

    def test_page_table_item_without_top_level_table_contract_fails_closed(self):
        plan = orchestrator.build_parse_plan(
            source_path=Path("/tmp/source.pdf"),
            requested_strategy="mineru_table_first",
            ocr_transmission_authorized=True,
        )
        table_item = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "content": {"html": "<table><tr><td>A</td></tr></table>"},
        }
        result = ParseResult(
            text="A",
            pages=[{"page_no": 1, "text": "A", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_sources=["force_vlm_ocr"],
            metadata={
                "structured_content": {
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [{"page_idx": 0, "items": [table_item]}],
                    "tables": [],
                }
            },
        )

        with patch.object(orchestrator, "parse_pdf_routed", return_value=result):
            with self.assertRaises(orchestrator.DocumentParseOrchestratorError) as raised:
                orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

        self.assertEqual(raised.exception.code, "structured_table_identity_mismatch")
        self.assertEqual(raised.exception.detail["page_numbers"], [1])

    def test_balanced_duplicate_table_identities_fail_closed(self):
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table><tr><td>阿莫西林</td></tr></table>"},
        }

        with self.assertRaises(orchestrator.DocumentParseOrchestratorError) as raised:
            orchestrator._validate_mineru_table_page_contract(
                source_path=Path("/tmp/source.pdf"),
                structured_content={
                    "pages": [{"page_idx": 0, "items": [table, dict(table)]}],
                    "tables": [table, dict(table)],
                },
            )

        self.assertEqual(raised.exception.code, "structured_table_identity_mismatch")
        self.assertEqual(raised.exception.detail["suspect_item_count"], 2)

    def test_parse_run_id_is_deterministic_per_distillation_run(self):
        manifest = {
            "run_id": "distill-1",
            "source_file_id": "file-1",
            "source_file_sha256": "sha",
            "parse_strategy": "fast",
        }
        self.assertEqual(orchestrator.parse_run_id_for(manifest), orchestrator.parse_run_id_for(dict(manifest)))
        self.assertNotEqual(
            orchestrator.parse_run_id_for(manifest),
            orchestrator.parse_run_id_for({**manifest, "run_id": "distill-2"}),
        )

    def test_persist_parse_run_rejects_source_file_hash_drift(self):
        manifest = {
            "run_id": "distill-1",
            "source_file_id": "file-1",
            "source_file_sha256": "expected-sha",
            "parse_strategy": "fast",
            "document_governance": {"document_id": "doc-1"},
        }
        with patch.object(orchestrator, "fetch_one", return_value={"file_sha256": "changed-sha"}):
            with self.assertRaisesRegex(orchestrator.DocumentParseOrchestratorError, "source_file_hash_mismatch"):
                orchestrator.persist_parse_run(
                    object(),
                    manifest=manifest,
                    parse_plan={"effective_strategy": "fast", "parse_plan_hash": "sha256:plan"},
                    parse_result=ParseResult("text", [{"page_no": 1, "text": "text"}], 1, 0, "success"),
                    document_ir={"parse_run_id": "parse-1", "ir_hash": "sha256:ir", "blocks": [], "tables": [], "table_cells": []},
                    coverage_ledger={"coverage_state_hash": "sha256:coverage", "units": []},
                    artifact_paths={},
                )

    def test_persist_parse_run_rejects_existing_artifact_hash_drift(self):
        manifest = {
            "run_id": "distill-1",
            "source_file_id": "file-1",
            "source_file_sha256": "source-sha",
            "parse_strategy": "fast",
            "document_governance": {"document_id": "doc-1"},
        }
        existing = {
            "source_file_sha256": "source-sha",
            "document_ir_hash": "sha256:old-ir",
            "coverage_state_hash": orchestrator.coverage_state_hash([]),
            "raw_artifact_hash": "",
            "table_asset_hash": orchestrator.canonical_hash([]),
        }
        with patch.object(
            orchestrator,
            "fetch_one",
            side_effect=[
                {"document_id": "doc-1"},
                {"file_sha256": "source-sha"},
                existing,
            ],
        ):
            with self.assertRaisesRegex(orchestrator.DocumentParseOrchestratorError, "parse_run_artifact_hash_mismatch"):
                orchestrator.persist_parse_run(
                    object(),
                    manifest=manifest,
                    parse_plan={"effective_strategy": "fast", "parse_plan_hash": "sha256:plan"},
                    parse_result=ParseResult("text", [{"page_no": 1, "text": "text"}], 1, 0, "success"),
                    document_ir={"parse_run_id": "parse-1", "ir_hash": "sha256:new-ir", "blocks": [], "tables": [], "table_cells": []},
                    coverage_ledger={"coverage_state_hash": orchestrator.coverage_state_hash([]), "units": []},
                    artifact_paths={},
                )

    def test_persist_parse_run_allows_live_coverage_hash_to_advance(self):
        manifest = {
            "run_id": "distill-1",
            "source_file_id": "file-1",
            "source_file_sha256": "source-sha",
            "parse_strategy": "fast",
            "document_governance": {"document_id": "doc-1"},
        }
        existing = {
            "distillation_run_id": "distill-1",
            "document_id": "doc-1",
            "source_file_id": "file-1",
            "source_file_sha256": "source-sha",
            "parse_strategy": "fast",
            "parse_plan_hash": "sha256:plan",
            "document_ir_hash": "sha256:ir",
            "coverage_state_hash": "sha256:reviewed-live-state",
            "raw_artifact_hash": "",
            "table_asset_hash": orchestrator.canonical_hash([]),
        }
        counts = {"block_count": 0, "table_count": 0, "cell_count": 0, "coverage_count": 0}
        with patch.object(
            orchestrator,
            "fetch_one",
            side_effect=[
                {"document_id": "doc-1"},
                {"file_sha256": "source-sha"},
                existing,
                counts,
            ],
        ):
            persisted = orchestrator.persist_parse_run(
                object(),
                manifest=manifest,
                parse_plan={"effective_strategy": "fast", "parse_plan_hash": "sha256:plan"},
                parse_result=ParseResult("text", [{"page_no": 1, "text": "text"}], 1, 0, "success"),
                document_ir={"parse_run_id": "parse-1", "ir_hash": "sha256:ir", "blocks": [], "tables": [], "table_cells": []},
                coverage_ledger={"coverage_state_hash": orchestrator.coverage_state_hash([]), "units": []},
                artifact_paths={},
            )
        self.assertEqual(persisted["coverage_state_hash"], "sha256:reviewed-live-state")

    def test_persist_parse_run_rejects_forged_initial_coverage_hash(self):
        manifest = {
            "run_id": "distill-1",
            "source_file_id": "file-1",
            "source_file_sha256": "source-sha",
            "parse_strategy": "fast",
            "document_governance": {"document_id": "doc-1"},
        }
        with patch.object(orchestrator, "fetch_one", return_value={"file_sha256": "source-sha"}):
            with self.assertRaisesRegex(orchestrator.DocumentParseOrchestratorError, "coverage_state_hash_mismatch"):
                orchestrator.persist_parse_run(
                    object(),
                    manifest=manifest,
                    parse_plan={"effective_strategy": "fast", "parse_plan_hash": "sha256:plan"},
                    parse_result=ParseResult("text", [{"page_no": 1, "text": "text"}], 1, 0, "success"),
                    document_ir={"parse_run_id": "parse-1", "ir_hash": "sha256:ir", "blocks": [], "tables": [], "table_cells": []},
                    coverage_ledger={"coverage_state_hash": "sha256:forged", "units": []},
                    artifact_paths={},
                )

    def test_persist_coverage_ledger_rejects_hash_or_unit_identity_drift(self):
        unit = {
            "coverage_unit_id": "coverage-1",
            "coverage_status": "pending",
            "reason": "",
            "reviewed_by": None,
            "reviewed_at": None,
            "candidate_item_ids_json": [],
            "spot_check_decision": None,
            "value_tier_override": None,
        }
        with self.assertRaisesRegex(orchestrator.DocumentParseOrchestratorError, "coverage_state_hash_mismatch"):
            orchestrator.persist_coverage_ledger(
                object(),
                parse_run_id="parse-1",
                ledger={"coverage_state_hash": "sha256:forged", "units": [unit]},
                expected_coverage_state_hash="sha256:old",
            )

        ledger = {
            "coverage_state_hash": orchestrator.coverage_state_hash([unit]),
            "units": [unit],
        }
        with patch.object(orchestrator, "fetch_one", return_value={"coverage_state_hash": "sha256:old"}), patch.object(
            orchestrator,
            "fetch_all",
            return_value=[{"coverage_unit_id": "coverage-other"}],
        ):
            with self.assertRaisesRegex(orchestrator.DocumentParseOrchestratorError, "coverage_unit_rows_mismatch"):
                orchestrator.persist_coverage_ledger(
                    object(),
                    parse_run_id="parse-1",
                    ledger=ledger,
                    expected_coverage_state_hash="sha256:old",
                )

    def test_persist_coverage_ledger_is_idempotent_after_db_commit(self):
        unit = {
            "coverage_unit_id": "coverage-1",
            "coverage_status": "extracted",
            "reason": "",
            "reviewed_by": None,
            "reviewed_at": None,
            "candidate_item_ids_json": ["item-1"],
            "spot_check_decision": None,
            "value_tier_override": "high",
        }
        supplied_hash = orchestrator.coverage_state_hash([unit])
        unit_hash = orchestrator.canonical_hash(
            {field: unit.get(field) for field in orchestrator.MUTABLE_COVERAGE_FIELDS}
        )
        with patch.object(
            orchestrator,
            "fetch_one",
            return_value={"coverage_state_hash": supplied_hash},
        ), patch.object(
            orchestrator,
            "fetch_all",
            return_value=[{"coverage_unit_id": "coverage-1", "state_hash": unit_hash}],
        ), patch.object(orchestrator, "execute") as execute:
            orchestrator.persist_coverage_ledger(
                object(),
                parse_run_id="parse-1",
                ledger={"coverage_state_hash": supplied_hash, "units": [unit]},
                expected_coverage_state_hash="sha256:stale-file-state",
            )
        execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
