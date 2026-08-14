from __future__ import annotations

import unittest
from pathlib import Path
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
            with self.assertRaisesRegex(
                orchestrator.DocumentParseOrchestratorError,
                "mineru_page_coverage_incomplete",
            ):
                orchestrator.execute_parse_plan(source_path=Path("/tmp/source.pdf"), plan=plan)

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
