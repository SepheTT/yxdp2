from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from app.core.database import dumps_json
from app.services import document_distillation_ir_service as ir_service
from app.services import document_mineru_ir_service as mineru_ir
from app.services.document_retrieval_projection_service import render_table_row
from app.services.document_parsed_content_service import table_source_identity_hash
from app.services.document_structure_repair_service import (
    DocumentStructureRepairError,
    _existing_table_source_receipts,
    _manual_table,
    _multi_page_word_receipts,
    _page_word_receipts,
    _source_fragments,
    build_repaired_ir_bundle,
    create_table_structure_repair,
    get_structure_repair,
    normalize_figure_graph_repair_payload,
    normalize_table_repair_payload,
)
from app.services.document_structure_contract import validate_figure_graph


def _base_ir() -> tuple[dict, dict, dict]:
    raw = {
        "schema_version": "mineru_structured_content/v1",
        "pages": [
            {
                "page_idx": 3,
                "items": [
                    {
                        "item_id": "mineru_p4_i22",
                        "type": "code",
                        "bbox": [92, 618, 904, 893],
                        "content": {
                            "text": (
                                "危险因素\t预防建议\n"
                                "(1)呼吸衰竭：机械通气超过48h\t使用PPIs\n"
                                "(2)凝血功能障碍\t使用PPIs"
                            )
                        },
                    }
                ],
            }
        ],
        "tables": [],
    }
    ir = {
        "schema_version": "document_ir/v3",
        "run_id": "run-base",
        "parse_run_id": "parse-base",
        "source_document_id": "doc-1",
        "source_id": "document:file-1",
        "source_title": "指南",
        "source_file_sha256": "sha-source",
        "parse_strategy": "mineru_table_first",
        "page_semantics": "physical_page",
        "parser_backend": "mineru",
        "parser_sources": ["mineru_table_first"],
        "source_alignment_contract_version": mineru_ir.PDF_BBOX_TEXT_ALIGNMENT_VERSION,
        "source_fragment_repair_version": mineru_ir.SOURCE_FRAGMENT_REPAIR_VERSION,
        "page_order_contract_version": mineru_ir.PDF_READING_ORDER_VERSION,
        "blocks": [
            {
                "block_id": "block-code",
                "source_item_id": "mineru_p4_i22",
                "page_no": 4,
                "page_order_index": 22,
                "order_index": 22,
                "block_kind": "code",
                "role_hint": "body",
                "text": raw["pages"][0]["items"][0]["content"]["text"],
                "text_hash": "sha256:text",
                "block_hash": "sha256:block",
                "source_boundary_status": "unresolved",
                "source_boundary_reason": "source_pdf_bbox_text_mismatch",
                "source_ref": {"source_item_id": "mineru_p4_i22"},
                "bbox": [92, 618, 904, 893],
            }
        ],
        "tables": [],
        "table_rows": [],
        "table_cells": [],
        "figures": [],
        "figure_nodes": [],
        "figure_edges": [],
        "metrics": {},
    }
    ir_service.rebuild_document_ir_derived_fields(ir)
    candidate = mineru_ir.detect_suspected_table_candidates(
        document_ir=ir,
        structured_content=raw,
        raw_artifact_hash="sha256:raw",
    )[0]
    return ir, raw, candidate


class DocumentStructureRepairServiceTests(unittest.TestCase):
    def test_build_bundle_replaces_an_existing_untrusted_table(self) -> None:
        base_ir, raw, candidate = _base_ir()
        candidate["resolved_blocks"] = [
            {"block_id": "block-code", "order_index": 22, "page_order_index": 22}
        ]
        source_repair = {
            "repair_id": "source-table",
            "repair_hash": "sha256:source-table",
            "raw_artifact_hash": "sha256:raw",
            "source_span_receipts_json": "[]",
        }
        source_payload = normalize_table_repair_payload(
            {
                "caption": ["表4"],
                "matrix": [["危险因素", "预防建议"], ["呼吸衰竭", "旧建议"]],
                "footnote": [],
            }
        )
        source_table, source_cells = _manual_table(
            repair=source_repair,
            candidate=candidate,
            payload=source_payload,
        )
        source_table["matrix_status"] = "untrusted"
        base_ir["tables"] = [source_table]
        base_ir["table_cells"] = source_cells
        ir_service.rebuild_document_ir_derived_fields(base_ir)
        source_identity = table_source_identity_hash(base_ir, source_table["table_id"])
        replacement_payload = normalize_table_repair_payload(
            {
                "caption": ["表4 修订"],
                "matrix": [["危险因素", "预防建议"], ["呼吸衰竭", "使用PPIs"]],
                "footnote": ["已核对"],
            }
        )
        repair = {
            "repair_id": "repair-existing-table",
            "repair_kind": "table",
            "repair_hash": "sha256:repair-existing-table",
            "source_document_id": "doc-1",
            "source_file_id": "file-1",
            "source_file_sha256": "sha-source",
            "base_parse_run_id": "parse-base",
            "base_document_ir_hash": base_ir["ir_hash"],
            "raw_artifact_hash": "sha256:raw",
            "source_item_id": source_table["table_id"],
            "candidate_hash": source_identity,
            "source_blocks_json": dumps_json(
                [{
                    "source_kind": "existing_table",
                    "table_id": source_table["table_id"],
                    "table_source_identity_hash": source_identity,
                }]
            ),
            "repair_payload_json": dumps_json(replacement_payload),
            "source_span_receipts_json": "[]",
        }
        loaded = {
            "document_ir": base_ir,
            "raw_ocr_payload": raw,
            "raw_artifact_hash": "sha256:raw",
            "manifest": {"parse_run_id": "parse-base"},
            "source_packet": {"blocks": []},
            "visual_structure_shadow": None,
        }
        with (
            patch("app.services.document_structure_repair_service.fetch_one", return_value=repair),
            patch("app.services.document_structure_repair_service.load_document_ir", return_value=loaded),
        ):
            bundle = build_repaired_ir_bundle(
                MagicMock(),
                repair_id=repair["repair_id"],
                document={
                    "doc_id": "doc-1",
                    "source_file_id": "file-1",
                    "file_sha256": "sha-source",
                    "active_parse_run_id": "parse-base",
                },
                new_parse_run_id="parse-repaired",
            )

        repaired = bundle["document_ir"]
        self.assertEqual(1, len(repaired["tables"]))
        self.assertNotEqual(source_table["table_id"], repaired["tables"][0]["table_id"])
        self.assertEqual("matrix_safe", repaired["tables"][0]["matrix_status"])
        self.assertIn("使用PPIs", [cell["text"] for cell in repaired["table_cells"]])
        self.assertNotIn("旧建议", [cell["text"] for cell in repaired["table_cells"]])

    def test_figure_graph_repair_requires_labeled_decision_branches(self):
        payload = {
            "nodes": [
                {"node_id": "n1", "node_kind": "start", "text": "开始"},
                {"node_id": "n2", "node_kind": "process", "text": "是否异常"},
                {"node_id": "n3", "node_kind": "terminal", "text": "处理"},
                {"node_id": "n4", "node_kind": "terminal", "text": "观察"},
            ],
            "edges": [
                {"edge_id": "e1", "from_node_id": "n1", "to_node_id": "n2"},
                {"edge_id": "e2", "from_node_id": "n2", "to_node_id": "n3", "condition_label": ""},
                {"edge_id": "e3", "from_node_id": "n2", "to_node_id": "n4", "condition_label": "否"},
            ],
        }
        with self.assertRaisesRegex(DocumentStructureRepairError, "figure_graph_decision_condition_required"):
            normalize_figure_graph_repair_payload(payload, figure_id="fig-1")
        payload["edges"][1]["condition_label"] = "是"
        normalized = normalize_figure_graph_repair_payload(payload, figure_id="fig-1")
        self.assertEqual("decision", normalized["nodes"][1]["node_kind"])
        self.assertTrue(str(normalized["graph_hash"]).startswith("sha256:"))

    def test_build_figure_graph_repair_creates_accepted_new_ir(self):
        base_ir, raw, _ = _base_ir()
        figure = {
            "figure_id": "fig-1",
            "page_no": 4,
            "bbox": [100, 100, 900, 900],
            "bbox_space": "mineru_normalized_1000",
            "asset_hash": "sha256:asset",
            "graph_extraction_status": "needs_human_review",
            "graph_review_status": "unreviewed",
            "graph_hash": "",
        }
        nodes = [
            {"figure_id": "fig-1", "node_id": "n1", "node_kind": "start", "text": "开始"},
            {"figure_id": "fig-1", "node_id": "n2", "node_kind": "process", "text": "旧处理"},
            {"figure_id": "fig-1", "node_id": "n3", "node_kind": "terminal", "text": "结束"},
        ]
        edges = [
            {"figure_id": "fig-1", "edge_id": "e1", "from_node_id": "n1", "to_node_id": "n2", "condition_label": ""},
            {"figure_id": "fig-1", "edge_id": "e2", "from_node_id": "n2", "to_node_id": "n3", "condition_label": ""},
        ]
        figure["graph_hash"] = validate_figure_graph(figure, nodes, edges)["graph_hash"]
        base_ir.update({"figures": [figure], "figure_nodes": nodes, "figure_edges": edges})
        ir_service.rebuild_document_ir_derived_fields(base_ir)
        normalized = normalize_figure_graph_repair_payload(
            {
                "nodes": [
                    {"node_id": "n1", "node_kind": "start", "text": "开始"},
                    {"node_id": "n2", "node_kind": "process", "text": "正确处理"},
                    {"node_id": "n3", "node_kind": "terminal", "text": "结束"},
                ],
                "edges": edges,
            },
            figure_id="fig-1",
        )
        repair = {
            "repair_id": "repair-figure",
            "repair_kind": "figure_graph",
            "repair_hash": "sha256:repair-figure",
            "created_by": "admin-1",
            "created_at": "2026-08-21T00:00:00Z",
            "source_document_id": "doc-1",
            "source_file_id": "file-1",
            "source_file_sha256": "sha-source",
            "base_parse_run_id": "parse-base",
            "base_document_ir_hash": base_ir["ir_hash"],
            "raw_artifact_hash": "sha256:raw",
            "source_item_id": "fig-1",
            "candidate_hash": figure["graph_hash"],
            "source_blocks_json": "[]",
            "repair_payload_json": dumps_json(normalized),
            "source_span_receipts_json": "[]",
        }
        loaded = {
            "document_ir": base_ir,
            "raw_ocr_payload": raw,
            "raw_artifact_hash": "sha256:raw",
            "manifest": {"parse_run_id": "parse-base"},
            "source_packet": {"blocks": []},
            "visual_structure_shadow": {"stale": True},
        }
        with (
            patch("app.services.document_structure_repair_service.fetch_one", return_value=repair),
            patch("app.services.document_structure_repair_service.load_document_ir", return_value=loaded),
        ):
            bundle = build_repaired_ir_bundle(
                MagicMock(),
                repair_id="repair-figure",
                document={
                    "doc_id": "doc-1",
                    "source_file_id": "file-1",
                    "file_sha256": "sha-source",
                    "active_parse_run_id": "parse-base",
                },
                new_parse_run_id="parse-figure-repaired",
            )
        repaired_figure = bundle["document_ir"]["figures"][0]
        self.assertEqual("accepted", repaired_figure["graph_review_status"])
        self.assertTrue(repaired_figure["qa_eligible"])
        self.assertEqual("parse-figure-repaired", repaired_figure["parse_run_id"])
        self.assertEqual(
            "parse-figure-repaired",
            repaired_figure["structure_review"]["parse_run_id"],
        )
        self.assertIn("正确处理", repaired_figure["structure_mermaid"])
        self.assertTrue(bundle["visual_structure_shadow"]["serving_disabled"])
        self.assertEqual(
            "repair-figure",
            bundle["visual_structure_shadow"]["superseded_by_repair_id"],
        )

    def test_exact_alignment_key_normalizes_common_latex_without_losing_operators(self):
        from app.services.document_structure_repair_service import _exact_alignment_key

        self.assertEqual(
            _exact_alignment_key(r"$\geq 7.0\,\mathrm{mmol/L}$"),
            "≥7.0mmol/L",
        )
        self.assertNotEqual(_exact_alignment_key(r"$\geq 7.0$"), _exact_alignment_key("7.0"))

    def test_strict_candidate_gate_is_narrower_than_the_review_detector(self) -> None:
        ir, raw, _candidate = _base_ir()

        selected = mineru_ir.strict_table_candidate_source_item_ids(
            document_ir=ir,
            structured_content=raw,
            raw_artifact_hash="sha256:raw",
        )

        self.assertEqual(selected, {"mineru_p4_i22"})

    def test_source_receipts_keep_success_shape_and_report_failure_location(self) -> None:
        import fitz

        with TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.pdf"
            document = fitz.open()
            page = document.new_page()
            page.insert_text(
                (72, 72),
                "Caption HeaderA HeaderB CellA CellB Footnote",
                fontname="helv",
            )
            document.save(source_path)
            document.close()

            payload = {
                "caption": ["Caption"],
                "matrix": [
                    ["HeaderA", "HeaderB"],
                    ["CellA", "CellB"],
                    ["CellA", "^"],
                    ["", "^"],
                ],
                "footnote": ["Footnote"],
            }
            receipts = _page_word_receipts(
                source_path,
                page_no=1,
                fragments=_source_fragments(payload),
            )
            self.assertEqual(6, len(receipts))
            self.assertEqual(
                {
                    "page_no",
                    "native_word_span",
                    "source_page_text_hash",
                    "normalized_fragment_hash",
                    "exact_fragment_hash",
                    "fragment_text_hash",
                },
                set(receipts[0]),
            )
            self.assertNotIn("location", receipts[0])

            cases = [
                (
                    {**payload, "caption": ["MissingCaption"]},
                    {"field": "caption", "index": 1},
                ),
                (
                    {
                        **payload,
                        "matrix": [
                            ["HeaderA", "HeaderB"],
                            ["MissingCell", "CellB"],
                        ],
                    },
                    {"field": "matrix", "row": 2, "column": 1},
                ),
                (
                    {**payload, "footnote": ["MissingFootnote"]},
                    {"field": "footnote", "index": 1},
                ),
            ]
            for bad_payload, expected_location in cases:
                with self.subTest(location=expected_location):
                    with self.assertRaises(DocumentStructureRepairError) as caught:
                        _page_word_receipts(
                            source_path,
                            page_no=1,
                            fragments=_source_fragments(bad_payload),
                        )
                    self.assertEqual("source_text_not_verified", str(caught.exception))
                    self.assertEqual(
                        {
                            "code": "source_text_not_verified",
                            "location": expected_location,
                        },
                        caught.exception.detail,
                    )

    def test_source_receipt_distinguishes_clinical_operators_and_decimals(self) -> None:
        import fitz

        with TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "threshold.pdf"
            document = fitz.open()
            page = document.new_page()
            page.insert_text((72, 72), ">=7.0 mmol/L", fontname="helv")
            document.save(source_path)
            document.close()

            accepted = _page_word_receipts(
                source_path,
                page_no=1,
                fragments=[{"text": ">=7.0 mmol/L", "location": {"field": "matrix", "row": 2, "column": 2}}],
            )
            self.assertEqual(1, len(accepted))
            for wrong in ("7.0 mmol/L", ">=70 mmol/L", ">=7,0 mmol/L"):
                with self.subTest(wrong=wrong):
                    with self.assertRaisesRegex(DocumentStructureRepairError, "source_text_not_verified"):
                        _page_word_receipts(
                            source_path,
                            page_no=1,
                            fragments=[{"text": wrong, "location": {"field": "matrix", "row": 2, "column": 2}}],
                        )

    def test_multi_page_receipts_bind_fragments_to_their_actual_source_pages(self) -> None:
        import fitz

        with TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "multi-page.pdf"
            document = fitz.open()
            first = document.new_page()
            first.insert_text((72, 72), "HeaderA HeaderB CellA", fontname="helv")
            second = document.new_page()
            second.insert_text((72, 72), "CellB Footnote", fontname="helv")
            document.save(source_path)
            document.close()

            receipts = _multi_page_word_receipts(
                source_path,
                page_numbers=[1, 2],
                fragments=[
                    {"text": "HeaderA", "location": {"field": "matrix", "row": 1, "column": 1}},
                    {"text": "CellB", "location": {"field": "matrix", "row": 2, "column": 2}},
                ],
            )

        self.assertEqual([1, 2], [receipt["page_no"] for receipt in receipts])
        with self.assertRaisesRegex(DocumentStructureRepairError, "source_page_unavailable"):
            _multi_page_word_receipts(source_path, page_numbers=[], fragments=[])

    def test_existing_table_receipt_uses_source_identity_not_normalized_cell_text(self) -> None:
        import fitz

        with TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "existing-table.pdf"
            document = fitz.open()
            page = document.new_page()
            page.insert_text((72, 72), "H. pylori a", fontname="helv")
            document.save(source_path)
            document.close()

            receipts = _existing_table_source_receipts(
                source_path,
                table={
                    "table_id": "table-1",
                    "page_numbers": [1],
                    "table_asset_hash": "sha256:asset",
                    "fragment_bboxes": [[92, 521, 904, 636]],
                    "source_item_ids": ["mineru_p1_i2"],
                    "source_fragment_ids": ["fragment-1"],
                },
                source_identity_hash="sha256:table-source",
                source_file_sha256="sha256:file",
            )

        self.assertEqual(1, len(receipts))
        self.assertEqual("existing_table_source", receipts[0]["source_kind"])
        self.assertEqual("admin_visual_review", receipts[0]["verification_mode"])
        self.assertEqual([1], receipts[0]["page_numbers"])
        self.assertEqual("sha256:table-source", receipts[0]["base_table_source_identity_hash"])

    def test_existing_table_receipt_rejects_missing_source_page(self) -> None:
        import fitz

        with TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "one-page.pdf"
            document = fitz.open()
            document.new_page()
            document.save(source_path)
            document.close()

            with self.assertRaisesRegex(DocumentStructureRepairError, "source_page_unavailable"):
                _existing_table_source_receipts(
                    source_path,
                    table={"table_id": "table-1", "page_numbers": [2]},
                    source_identity_hash="sha256:table-source",
                    source_file_sha256="sha256:file",
                )

    def test_ingest_conflict_returns_retryable_terminal_api_error(self) -> None:
        from app.services.document_ingest_request_service import IngestRequestConflict

        candidate = {
            "parse_run_id": "parse-base",
            "document_ir_hash": "sha256:ir",
            "raw_artifact_hash": "sha256:raw",
            "candidate_hash": "sha256:candidate",
            "source_document_id": "doc-1",
            "source_file_sha256": "sha256:file",
            "page_no": 4,
            "derived_blocks": [{"block_id": "block-1"}],
        }
        with (
            patch(
                "app.services.document_structure_repair_service.contract.unified_ingest_mode",
                return_value="active",
            ),
            patch(
                "app.services.document_structure_repair_service.get_structure_candidate",
                return_value=candidate,
            ),
            patch(
                "app.services.document_structure_repair_service.require_local_path"
            ),
            patch(
                "app.services.document_structure_repair_service._page_word_receipts",
                return_value=[],
            ),
            patch(
                "app.services.document_structure_repair_service.fetch_one",
                side_effect=[None, None],
            ),
            patch("app.services.document_structure_repair_service.execute"),
            patch(
                "app.services.kb_service.enqueue_canonical_ingest",
                side_effect=IngestRequestConflict("doc-1", "request-live", "ensure"),
            ),
        ):
            with self.assertRaises(DocumentStructureRepairError) as caught:
                create_table_structure_repair(
                    MagicMock(),
                    {
                        "doc_id": "doc-1",
                        "file_id": "file-1",
                        "file_sha256": "sha256:file",
                    },
                    source_item_id="mineru_p4_i22",
                    expected_parse_run_id="parse-base",
                    expected_document_ir_hash="sha256:ir",
                    expected_raw_artifact_hash="sha256:raw",
                    expected_candidate_hash="sha256:candidate",
                    payload={
                        "caption": [],
                        "matrix": [["危险因素", "建议"], ["呼吸衰竭", "使用PPIs"]],
                        "footnote": [],
                    },
                    created_by="admin-1",
                )

        self.assertEqual("document_ingest_in_progress", caught.exception.code)
        self.assertEqual(409, caught.exception.status)

    def test_completed_repair_is_stale_when_result_pair_is_not_active(self) -> None:
        repair_row = {
            "repair_id": "repair-1",
            "source_document_id": "doc-1",
            "base_parse_run_id": "parse-base",
            "request_id": "request-1",
            "request_status": "success",
        }
        with patch(
            "app.services.document_structure_repair_service.fetch_one",
            side_effect=[
                repair_row,
                {"parse_run_id": "parse-repaired"},
                {"projection_id": "projection-repaired", "status": "verified"},
                {
                    "active_parse_run_id": "parse-newer",
                    "active_retrieval_projection_id": "projection-newer",
                },
            ],
        ):
            result = get_structure_repair(
                MagicMock(),
                {"doc_id": "doc-1"},
                repair_id="repair-1",
            )

        self.assertEqual("success", result["request_status"])
        self.assertEqual("stale", result["status"])

    def test_code_item_is_candidate_until_a_table_consumes_it(self) -> None:
        document_ir, raw, candidate = _base_ir()

        self.assertEqual("parse-base", candidate["parse_run_id"])
        self.assertEqual("mineru_p4_i22", candidate["source_item_id"])
        self.assertIn("mineru_code_in_pdf", candidate["reason_codes"])

        document_ir["tables"] = [{"table_id": "table-1", "source_item_ids": ["mineru_p4_i22"]}]
        self.assertEqual(
            [],
            mineru_ir.detect_suspected_table_candidates(
                document_ir=document_ir,
                structured_content=raw,
                raw_artifact_hash="sha256:raw",
            ),
        )

    def test_payload_rejects_invalid_inheritance(self) -> None:
        with self.assertRaisesRegex(DocumentStructureRepairError, "table_header_cannot_inherit"):
            normalize_table_repair_payload(
                {"matrix": [["危险因素", "^"], ["因素", "建议"]]}
            )
        with self.assertRaisesRegex(DocumentStructureRepairError, "table_matrix_not_rectangular"):
            normalize_table_repair_payload(
                {"matrix": [["危险因素", "建议"], ["因素"]]}
            )

    def test_vertical_inheritance_stays_one_source_cell_but_renders_on_each_row(self) -> None:
        _, _, candidate = _base_ir()
        candidate["resolved_blocks"] = [
            {"block_id": "block-code", "order_index": 22, "page_order_index": 22}
        ]
        repair = {
            "repair_id": "repair-1",
            "repair_hash": "sha256:repair",
            "raw_artifact_hash": "sha256:raw",
            "source_span_receipts_json": "[]",
        }
        payload = normalize_table_repair_payload(
            {
                "caption": ["表4"],
                "matrix": [
                    ["危险因素", "预防建议"],
                    ["呼吸衰竭", "使用PPIs"],
                    ["凝血功能障碍", "^"],
                ],
                "footnote": ["a 独立危险因素"],
            }
        )
        table, cells = _manual_table(repair=repair, candidate=candidate, payload=payload)
        ir = {
            "schema_version": "document_ir/v3",
            "source_file_sha256": "sha-source",
            "page_semantics": "physical_page",
            "parser_backend": "mineru,manual_structure_repair",
            "source_alignment_contract_version": mineru_ir.PDF_BBOX_TEXT_ALIGNMENT_VERSION,
            "source_fragment_repair_version": mineru_ir.SOURCE_FRAGMENT_REPAIR_VERSION,
            "page_order_contract_version": mineru_ir.PDF_READING_ORDER_VERSION,
            "blocks": [],
            "tables": [table],
            "table_cells": cells,
            "figures": [],
            "figure_nodes": [],
            "figure_edges": [],
        }
        ir_service.rebuild_document_ir_derived_fields(ir)

        recommendation_cells = [cell for cell in cells if cell["text"] == "使用PPIs"]
        self.assertEqual(1, len(recommendation_cells))
        self.assertEqual(2, recommendation_cells[0]["rowspan"])
        row_three = next(row for row in ir["table_rows"] if row["row_index"] == 3)
        rendered = render_table_row(
            table,
            row_three,
            {str(cell["cell_id"]): cell for cell in cells},
        )
        self.assertIn("凝血功能障碍", rendered)
        self.assertIn("使用PPIs", rendered)

    def test_build_bundle_replaces_all_candidate_blocks_and_preserves_raw_source(self) -> None:
        base_ir, raw, candidate = _base_ir()
        payload = normalize_table_repair_payload(
            {
                "caption": ["表4"],
                "matrix": [
                    ["危险因素", "预防建议"],
                    ["呼吸衰竭", "使用PPIs"],
                    ["凝血功能障碍", "^"],
                ],
                "footnote": [],
            }
        )
        repair = {
            "repair_id": "repair-1",
            "repair_hash": "sha256:repair",
            "source_document_id": "doc-1",
            "source_file_id": "file-1",
            "source_file_sha256": "sha-source",
            "base_parse_run_id": "parse-base",
            "base_document_ir_hash": base_ir["ir_hash"],
            "raw_artifact_hash": "sha256:raw",
            "source_item_id": "mineru_p4_i22",
            "candidate_hash": candidate["candidate_hash"],
            "source_blocks_json": dumps_json(candidate["derived_blocks"]),
            "repair_payload_json": dumps_json(payload),
            "source_span_receipts_json": "[]",
        }
        loaded = {
            "document_ir": base_ir,
            "raw_ocr_payload": raw,
            "raw_artifact_hash": "sha256:raw",
            "manifest": {"parse_run_id": "parse-base"},
            "source_packet": {"blocks": []},
            "visual_structure_shadow": None,
        }
        with (
            patch(
                "app.services.document_structure_repair_service.fetch_one",
                return_value=repair,
            ),
            patch(
                "app.services.document_structure_repair_service.load_document_ir",
                return_value=loaded,
            ),
        ):
            bundle = build_repaired_ir_bundle(
                MagicMock(),
                repair_id="repair-1",
                document={
                    "doc_id": "doc-1",
                    "source_file_id": "file-1",
                    "file_sha256": "sha-source",
                    "active_parse_run_id": "parse-base",
                },
                new_parse_run_id="parse-repaired",
            )

        repaired = bundle["document_ir"]
        self.assertEqual([], repaired["blocks"])
        self.assertEqual("parse-repaired", repaired["parse_run_id"])
        self.assertEqual("matrix_safe", repaired["tables"][0]["matrix_status"])
        self.assertEqual(raw, bundle["raw_ocr_payload"])
        self.assertEqual(
            [],
            mineru_ir.detect_suspected_table_candidates(
                document_ir=repaired,
                structured_content=bundle["raw_ocr_payload"],
                raw_artifact_hash="sha256:raw",
            ),
        )


if __name__ == "__main__":
    unittest.main()
