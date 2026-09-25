from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from app.services import document_distillation_ir_service as ir_service
from app.services import document_distillation_scope as scope_engine
from app.services import document_mineru_ir_service as mineru_ir
from app.services import document_source_coverage_service as coverage_service
from app.services import document_table_knowledge_schema as table_schema


def _manifest() -> dict:
    return {
        "run_id": "distill-run-1",
        "parse_run_id": "parse-run-1",
        "source_id": "document:file-1",
        "source_title": "联合用药共识",
        "source_file_sha256": "source-sha",
        "parse_strategy": "mineru_table_first",
    }


def _packet(blocks: list[dict] | None = None) -> dict:
    return {
        "source_id": "document:file-1",
        "source_title": "联合用药共识",
        "blocks": blocks
        or [
            {
                "block_id": "block-1",
                "page_no": 1,
                "locator": "page:1;paragraph:1",
                "block_kind": "text_segment",
                "text": "妊娠期应个体化选择药物。",
                "block_hash": "sha256:block",
            }
        ],
    }


def _parsed(structured: dict) -> SimpleNamespace:
    return SimpleNamespace(
        parse_sources=["mineru_table_first"],
        metadata={"structured_content": structured, "raw_ocr_structured_payload_hash": "sha256:raw"},
    )


class DocumentDistillationIrServiceTests(unittest.TestCase):
    def test_source_heading_label_records_proof_kind(self):
        self.assertEqual(
            mineru_ir._source_heading_label_fact(
                "1.2.1\u2003儿童患者质子泵抑制剂的应用\u2003儿童处于生长发育阶段"
            ),
            ("1.2.1 儿童患者质子泵抑制剂的应用", "em_separator"),
        )
        self.assertEqual(
            mineru_ir._source_heading_label_fact(
                "5.7 共识意见：LPRD 和\nGERD 是两种独立的疾病"
            ),
            ("5.7 共识意见：LPRD 和", "first_visual_line"),
        )

    def test_page_order_normalizes_table_page_map_for_deterministic_json(self):
        table = {
            "table_id": "table-1",
            "page_no": 2,
            "bbox": [10, 100, 490, 300],
            "page_order_index_by_page": {2: 7},
        }
        mineru_ir.assign_page_order_indices(
            blocks=[], tables=[table], source_path=None
        )
        self.assertEqual(["2"], list(table["page_order_index_by_page"]))
        json.dumps(table, ensure_ascii=False, sort_keys=True)

    def test_pdf_bbox_alignment_rejects_non_monotonic_cross_column_and_accepts_single_column(self):
        import fitz

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "two-column.pdf"
            document = fitz.open()
            page = document.new_page(width=600, height=800)
            page.insert_text((60, 100), "5.7 Consensus independent conditions")
            page.insert_text((330, 100), "6 Treatment right column")
            page.insert_text((60, 220), "Validated single column body")
            page2 = document.new_page(width=600, height=800)
            page2.insert_text((60, 100), "next page continuation tail")
            document.save(pdf_path)
            document.close()
            file_sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
            structured = {
                "schema_version": "mineru_structured_content/v1",
                "pages": [
                    {
                        "page_idx": 0,
                        "items": [
                            {
                                "item_id": "left-polluted",
                                "page_idx": 0,
                                "order_index": 1,
                                "type": "paragraph",
                                "bbox": [80, 90, 480, 150],
                                "content": {
                                    "text": (
                                        "5.7 Consensus independent conditions "
                                        "next page continuation tail "
                                        "6 Treatment right column"
                                    )
                                },
                            },
                            {
                                "item_id": "single-valid",
                                "page_idx": 0,
                                "order_index": 2,
                                "type": "paragraph",
                                "bbox": [80, 235, 480, 275],
                                "content": {
                                    "text": "Validated single column body"
                                },
                            },
                        ],
                    },
                    {"page_idx": 1, "items": []},
                ],
                "tables": [],
            }
            ir = ir_service.build_document_ir(
                manifest={**_manifest(), "source_file_sha256": file_sha},
                source_packet={"blocks": []},
                parsed=_parsed(structured),
                source_path=pdf_path,
            )

        polluted_fragments = [
            block for block in ir["blocks"] if block["source_item_id"] == "left-polluted"
        ]
        blocks = {block["source_item_id"]: block for block in ir["blocks"]}
        valid = blocks["single-valid"]
        self.assertEqual(len(polluted_fragments), 2)
        salvage, remainder = polluted_fragments
        self.assertEqual(salvage["source_boundary_status"], "verified")
        self.assertEqual(salvage["source_fragment_coverage_status"], "partial")
        self.assertEqual(salvage["text"], "5.7 Consensus independent conditions")
        self.assertEqual(remainder["source_boundary_status"], "unresolved")
        self.assertEqual(remainder["block_kind"], "source_remainder")
        self.assertEqual(remainder["source_fragment_coverage_status"], "discarded")
        self.assertEqual(
            remainder["source_boundary_reason"],
            "source_fragment_partial_remainder",
        )
        self.assertEqual(valid["source_boundary_status"], "verified")
        self.assertEqual(valid["source_boundary_receipt"]["page_no"], 1)
        self.assertEqual(
            valid["source_boundary_receipt"]["source_file_sha256"],
            file_sha,
        )

    def test_pdf_fragment_repair_splits_monotonic_columns_and_next_page(self):
        import fitz

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "two-column-continuation.pdf"
            document = fitz.open()
            page = document.new_page(width=600, height=800)
            left_lines = [
                "1.2.1 Left column heading",
                "left column body line two",
                "left column body line three",
            ]
            right_lines = [
                "right column continuation one",
                "right column continuation two",
                "right column continuation three",
            ]
            for index, text in enumerate(left_lines):
                page.insert_text((60, 100 + index * 20), text)
            for index, text in enumerate(right_lines):
                page.insert_text((330, 100 + index * 20), text)
            page2 = document.new_page(width=600, height=800)
            page2.insert_text((60, 100), "next page continuation tail")
            document.save(pdf_path)
            document.close()
            file_sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
            parser_text = " ".join(
                [*left_lines, *right_lines, "next page continuation tail"]
            )
            structured = {
                "schema_version": "mineru_structured_content/v1",
                "pages": [
                    {
                        "page_idx": 0,
                        "items": [
                            {
                                "item_id": "repairable",
                                "page_idx": 0,
                                "order_index": 1,
                                "type": "paragraph",
                                "bbox": [80, 90, 480, 150],
                                "content": {"text": parser_text},
                            }
                        ],
                    },
                    {"page_idx": 1, "items": []},
                ],
                "tables": [],
            }
            ir = ir_service.build_document_ir(
                manifest={**_manifest(), "source_file_sha256": file_sha},
                source_packet={"blocks": []},
                parsed=_parsed(structured),
                source_path=pdf_path,
            )

        fragments = [
            block for block in ir["blocks"] if block["source_item_id"] == "repairable"
        ]
        self.assertEqual(len(fragments), 3)
        self.assertEqual([block["page_no"] for block in fragments], [1, 1, 2])
        self.assertTrue(
            all(block["source_boundary_status"] == "verified" for block in fragments)
        )
        self.assertEqual(
            [block["source_fragment_index"] for block in fragments],
            [1, 2, 3],
        )
        self.assertEqual(
            [
                block["source_boundary_receipt"]["fragment_count"]
                for block in fragments
            ],
            [3, 3, 3],
        )
        self.assertEqual(
            "".join(mineru_ir._alignment_text_key(block["text"]) for block in fragments),
            mineru_ir._alignment_text_key(parser_text),
        )
        self.assertEqual(
            len({block["page_order_index"] for block in fragments if block["page_no"] == 1}),
            2,
        )
        self.assertEqual(ir["source_alignment_contract_version"], "pdf_bbox_text_alignment/v3")
        self.assertEqual(ir["source_fragment_repair_version"], "source_fragment_repair/v2")
        self.assertEqual(ir["page_order_contract_version"], "pdf_reading_regions/v6")

    def test_page_order_uses_verified_unit_bbox_gutter_when_native_blocks_are_sparse(self):
        blocks = []
        for index, (side, top) in enumerate(
            [
                ("left", 100),
                ("right", 100),
                ("left", 200),
                ("right", 200),
                ("left", 300),
                ("right", 300),
            ],
            start=1,
        ):
            blocks.append(
                {
                    "block_id": f"{side}-{index}",
                    "page_no": 1,
                    "order_index": index,
                    "bbox": (
                        [100, top, 450, top + 50]
                        if side == "left"
                        else [550, top, 900, top + 50]
                    ),
                    "role_hint": "body",
                }
            )
        mineru_ir.assign_page_order_indices(
            blocks=blocks,
            tables=[],
            source_path=None,
        )
        ordered = [
            block["block_id"]
            for block in sorted(blocks, key=lambda value: value["page_order_index"])
        ]
        self.assertTrue(all(value.startswith("left-") for value in ordered[:3]))
        self.assertTrue(all(value.startswith("right-") for value in ordered[3:]))
        self.assertEqual(
            [block["region_ordinal"] for block in sorted(blocks, key=lambda value: value["page_order_index"])],
            [0, 0, 0, 1, 1, 1],
        )

    def test_page_order_interleaves_full_width_bands_between_column_regions(self):
        blocks = [
            {"block_id": "left-top", "page_no": 1, "order_index": 1, "bbox": [100, 100, 450, 180], "role_hint": "body"},
            {"block_id": "right-top", "page_no": 1, "order_index": 2, "bbox": [550, 100, 900, 180], "role_hint": "body"},
            {"block_id": "banner", "page_no": 1, "order_index": 3, "bbox": [250, 240, 750, 280], "role_hint": "heading"},
            {"block_id": "left-bottom", "page_no": 1, "order_index": 4, "bbox": [100, 320, 450, 380], "role_hint": "body"},
            {"block_id": "right-bottom", "page_no": 1, "order_index": 5, "bbox": [550, 320, 900, 380], "role_hint": "body"},
        ]
        mineru_ir.assign_page_order_indices(
            blocks=blocks,
            tables=[],
            source_path=None,
        )
        ordered = [
            block["block_id"]
            for block in sorted(blocks, key=lambda value: value["page_order_index"])
        ]
        self.assertEqual(
            ordered,
            ["left-top", "right-top", "banner", "left-bottom", "right-bottom"],
        )

    def test_verified_column_assignment_is_not_reclassified_as_spanner(self):
        blocks = [
            {"block_id": "left-root", "page_no": 1, "order_index": 1, "bbox": [208, 784, 433, 800], "role_hint": "heading", "region_ordinal": 0},
            {"block_id": "right-heading", "page_no": 1, "order_index": 2, "bbox": [554, 120, 764, 136], "role_hint": "heading", "region_ordinal": 1},
            {"block_id": "left-body", "page_no": 1, "order_index": 3, "bbox": [206, 806, 539, 930], "role_hint": "body", "region_ordinal": 0},
            {"block_id": "right-body", "page_no": 1, "order_index": 4, "bbox": [552, 142, 885, 350], "role_hint": "body", "region_ordinal": 1},
        ]
        mineru_ir.assign_page_order_indices(
            blocks=blocks,
            tables=[],
            source_path=None,
        )
        ordered = [
            block["block_id"]
            for block in sorted(blocks, key=lambda value: value["page_order_index"])
        ]
        self.assertEqual(
            ordered,
            ["left-root", "left-body", "right-heading", "right-body"],
        )

    def test_small_gutter_protrusion_does_not_split_column_reading_order(self):
        blocks = [
            {"block_id": "left-lead", "page_no": 1, "order_index": 1, "bbox": [206, 120, 539, 650], "role_hint": "body"},
            {"block_id": "left-root", "page_no": 1, "order_index": 2, "bbox": [208, 784, 433, 800], "role_hint": "heading", "region_ordinal": 0},
            {"block_id": "right-child", "page_no": 1, "order_index": 3, "bbox": [554, 120, 764, 136], "role_hint": "heading", "region_ordinal": 1},
        ]
        with unittest.mock.patch.object(mineru_ir, "_pdf_text_geometry", return_value={}), unittest.mock.patch.object(
            mineru_ir, "_unit_bbox_gutter", return_value=533.0
        ):
            mineru_ir.assign_page_order_indices(
                blocks=blocks,
                tables=[],
                source_path=None,
            )
        ordered = [
            block["block_id"]
            for block in sorted(blocks, key=lambda value: value["page_order_index"])
        ]
        self.assertEqual(ordered, ["left-lead", "left-root", "right-child"])

    def test_unassigned_column_boxes_near_gutter_use_their_centres(self):
        blocks = [
            {"block_id": "left-continuation", "page_no": 1, "order_index": 1, "bbox": [109, 122, 451, 391], "role_hint": "body"},
            {"block_id": "left-heading", "page_no": 1, "order_index": 2, "bbox": [147, 397, 376, 413], "role_hint": "heading", "region_ordinal": 0},
            {"block_id": "right-continuation", "page_no": 1, "order_index": 3, "bbox": [457, 120, 789, 201], "role_hint": "body"},
            {"block_id": "right-heading", "page_no": 1, "order_index": 4, "bbox": [457, 462, 779, 479], "role_hint": "heading"},
            {"block_id": "full-width-figure", "page_no": 1, "order_index": 5, "bbox": [117, 697, 905, 888], "role_hint": "body"},
        ]
        with unittest.mock.patch.object(mineru_ir, "_pdf_text_geometry", return_value={}), unittest.mock.patch.object(
            mineru_ir, "_unit_bbox_gutter", return_value=470.0
        ):
            mineru_ir.assign_page_order_indices(
                blocks=blocks,
                tables=[],
                source_path=None,
            )
        ordered = [
            block["block_id"]
            for block in sorted(blocks, key=lambda value: value["page_order_index"])
        ]
        self.assertEqual(
            ordered,
            [
                "left-continuation",
                "left-heading",
                "right-continuation",
                "right-heading",
                "full-width-figure",
            ],
        )

    def test_verified_compound_block_splits_at_native_numbered_heading_lines(self):
        import fitz

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "compound-headings.pdf"
            document = fitz.open()
            page = document.new_page(width=600, height=800)
            page.insert_text((60, 100), "4.3.2 Proton pump therapy")
            page.insert_text((60, 120), "Therapy body continuation")
            page.insert_text((60, 150), "4.4 Acute upper bleeding")
            page.insert_text((60, 170), "Bleeding body continuation")
            document.save(pdf_path)
            document.close()
            file_sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
            parser_text = (
                "4.3.2 Proton pump therapy Therapy body continuation "
                "4.4 Acute upper bleeding Bleeding body continuation"
            )
            structured = {
                "schema_version": "mineru_structured_content/v1",
                "pages": [
                    {
                        "page_idx": 0,
                        "items": [
                            {
                                "item_id": "compound",
                                "page_idx": 0,
                                "order_index": 1,
                                "type": "paragraph",
                                "bbox": [80, 90, 600, 230],
                                "content": {"text": parser_text},
                            }
                        ],
                    }
                ],
                "tables": [],
            }
            ir = ir_service.build_document_ir(
                manifest={**_manifest(), "source_file_sha256": file_sha},
                source_packet={"blocks": []},
                parsed=_parsed(structured),
                source_path=pdf_path,
            )

        fragments = [
            block for block in ir["blocks"] if block["source_item_id"] == "compound"
        ]
        self.assertEqual(len(fragments), 2)
        self.assertEqual(
            [block["source_heading_label"].split()[0] for block in fragments],
            ["4.3.2", "4.4"],
        )
        self.assertTrue(
            all(block["source_boundary_status"] == "verified" for block in fragments)
        )
        self.assertTrue(
            all(
                block["source_fragment_coverage_status"] == "complete"
                for block in fragments
            )
        )
        self.assertEqual(
            "".join(mineru_ir._alignment_text_key(block["text"]) for block in fragments),
            mineru_ir._alignment_text_key(parser_text),
        )

    def test_pdf_without_native_text_fails_closed(self):
        receipt = mineru_ir.pdf_bbox_text_alignment_receipt(
            parser_text="OCR-only body",
            page_no=1,
            bbox=[100, 100, 400, 200],
            source_file_sha256="source-sha",
            page_geometry=None,
        )
        self.assertEqual(receipt["status"], "unresolved")
        self.assertEqual(
            receipt["reason"],
            "source_pdf_text_geometry_unavailable",
        )

    def test_new_mineru_figure_persists_deterministic_padded_crop(self):
        transform = ir_service._padded_figure_crop_transform([366, 520, 895, 872])
        self.assertEqual(
            {
                "kind": "normalized_1000_to_pdf_page_rect_padded_v1",
                "source_extent": [1000, 1000],
                "source_bbox": [366.0, 520.0, 895.0, 872.0],
                "effective_bbox": [350.0, 520.0, 911.0, 904.0],
                "padding_normalized": {"left": 16, "top": 0, "right": 16, "bottom": 32},
                "node_bbox_space": "crop_normalized_1000",
            },
            transform,
        )

    def test_padded_crop_clamps_to_page_boundaries_and_rejects_bad_bbox(self):
        transform = ir_service._padded_figure_crop_transform([5, 0, 995, 990])
        self.assertEqual([0.0, 0.0, 1000.0, 1000.0], transform["effective_bbox"])
        self.assertIsNone(ir_service._padded_figure_crop_transform([900, 10, 100, 20]))

    def test_native_document_packet_projects_structure_without_mineru_impersonation(self):
        packet = {
            "schema_version": "native_document_packet/v1",
            "parser_backend": "anydoc/0.1.8",
            "page_semantics": "logical_partition",
            "units": [
                {
                    "unit_id": "native-body",
                    "structural_path": "/blocks/0",
                    "kind": "paragraph",
                    "logical_partition": 1,
                    "order_index": 1,
                    "text": "阿司匹林 100 mg",
                    "text_hash": "sha256:body",
                    "emits_text": True,
                    "serialized_char_start": 0,
                    "serialized_char_end": 13,
                },
                {
                    "unit_id": "native-cell-1",
                    "structural_path": "/blocks/1/cells/0/0",
                    "kind": "table_cell",
                    "logical_partition": 1,
                    "order_index": 3,
                    "text": "药物",
                    "text_hash": "sha256:cell1",
                    "emits_text": True,
                    "serialized_char_start": 15,
                    "serialized_char_end": 17,
                },
                {
                    "unit_id": "native-cell-2",
                    "structural_path": "/blocks/1/cells/0/1",
                    "kind": "table_cell",
                    "logical_partition": 1,
                    "order_index": 4,
                    "text": "剂量",
                    "text_hash": "sha256:cell2",
                    "emits_text": True,
                    "serialized_char_start": 18,
                    "serialized_char_end": 20,
                },
            ],
            "tables": [
                {
                    "table_path": "/blocks/1",
                    "logical_partition": 1,
                    "header_rows": 1,
                    "kind": "data",
                    "structure_status": "structured",
                    "grid": [[
                        {"slot": "origin", "cell_path": "/blocks/1/cells/0/0", "rowspan": 1, "colspan": 1},
                        {"slot": "origin", "cell_path": "/blocks/1/cells/0/1", "rowspan": 1, "colspan": 1},
                    ]],
                    "cells": [],
                }
            ],
        }
        parsed = SimpleNamespace(
            parse_sources=["anydoc"],
            metadata={"native_document_packet": packet, "page_semantics": "logical_partition"},
        )
        ir = ir_service.build_document_ir(
            manifest={**_manifest(), "parse_strategy": "fast"},
            source_packet={**_packet(), "page_semantics": "logical_partition"},
            parsed=parsed,
        )
        self.assertEqual(ir["page_semantics"], "logical_partition")
        self.assertEqual(ir["parser_backend"], "anydoc/0.1.8")
        self.assertEqual([block["text"] for block in ir["blocks"]], ["阿司匹林 100 mg"])
        self.assertEqual(ir["metrics"]["structured_table_count"], 1)
        self.assertEqual(len(ir["table_cells"]), 2)
        self.assertEqual(ir["tables"][0]["parser"], "anydoc/0.1.8")
        scope_packet = ir_service.build_scope_source_packet(ir)
        self.assertEqual(scope_packet["page_semantics"], "logical_partition")
        self.assertTrue(all(block.get("source_ref", {}).get("page_semantics") == "logical_partition" for block in scope_packet["blocks"]))

    def test_selective_vlm_ocr_keeps_flat_blocks_from_non_ocr_pages(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [
                {
                    "page_idx": 1,
                    "items": [
                        {
                            "item_id": "ocr-page-2",
                            "type": "text",
                            "page_idx": 1,
                            "order_index": 0,
                            "content": {"text": "第二页 OCR 正文"},
                        }
                    ],
                }
            ],
            "tables": [],
        }
        packet = _packet(
            [
                {"block_id": "flat-1", "page_no": 1, "text": "第一页文本正文", "block_hash": "sha256:flat-1"},
                {"block_id": "flat-2", "page_no": 2, "text": "第二页压平文本", "block_hash": "sha256:flat-2"},
            ]
        )
        ir = ir_service.build_document_ir(
            manifest={**_manifest(), "parse_strategy": "vlm_ocr"},
            source_packet=packet,
            parsed=_parsed(structured),
        )
        self.assertEqual([block["page_no"] for block in ir["blocks"]], [1, 2, 2])
        self.assertEqual(
            [block["text"] for block in ir["blocks"]],
            ["第一页文本正文", "第二页 OCR 正文", "第二页压平文本"],
        )
        self.assertEqual(ir["blocks"][2]["block_kind"], "unmapped_source_text")

    def test_force_vlm_ocr_defensively_keeps_pages_missing_from_structured_sidecar(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [
                {
                    "page_idx": 1,
                    "items": [
                        {
                            "item_id": "ocr-page-2",
                            "type": "text",
                            "page_idx": 1,
                            "order_index": 0,
                            "content": {"text": "第二页 OCR 正文"},
                        }
                    ],
                }
            ],
            "tables": [],
        }
        packet = _packet(
            [
                {"block_id": "flat-1", "page_no": 1, "text": "第一页 OCR 正文", "block_hash": "sha256:flat-1"},
                {"block_id": "flat-2", "page_no": 2, "text": "第二页压平文本", "block_hash": "sha256:flat-2"},
                {"block_id": "flat-3", "page_no": 3, "text": "第三页 OCR 正文", "block_hash": "sha256:flat-3"},
            ]
        )
        ir = ir_service.build_document_ir(
            manifest={**_manifest(), "parse_strategy": "force_vlm_ocr"},
            source_packet=packet,
            parsed=_parsed(structured),
        )
        self.assertEqual([block["page_no"] for block in ir["blocks"]], [1, 2, 2, 3])
        self.assertEqual(
            [block["text"] for block in ir["blocks"]],
            ["第一页 OCR 正文", "第二页 OCR 正文", "第二页压平文本", "第三页 OCR 正文"],
        )
        self.assertEqual(ir["blocks"][2]["block_kind"], "unmapped_source_text")

    def test_force_vlm_ocr_keeps_flat_text_for_empty_structured_page(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 0, "items": []}],
            "tables": [],
        }
        ir = ir_service.build_document_ir(
            manifest={**_manifest(), "parse_strategy": "force_vlm_ocr"},
            source_packet=_packet(),
            parsed=_parsed(structured),
        )
        self.assertEqual([block["page_no"] for block in ir["blocks"]], [1])
        self.assertEqual(ir["blocks"][0]["text"], "妊娠期应个体化选择药物。")

    def test_empty_mineru_table_fails_soft_and_preserves_flat_text(self):
        table = {
            "item_id": "empty-table-1",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "bbox": [1, 20, 100, 80],
            "content": {"html": "", "table_type": "simple_table"},
        }
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 0, "items": [table]}],
            "tables": [table],
        }

        ir = ir_service.build_document_ir(
            manifest={**_manifest(), "parse_strategy": "mineru_table_first"},
            source_packet=_packet(),
            parsed=_parsed(structured),
        )

        self.assertEqual(len(ir["tables"]), 1)
        self.assertEqual(ir["tables"][0]["structure_status"], "needs_human_review")
        self.assertEqual(ir["tables"][0]["row_count"], 0)
        self.assertEqual(ir["tables"][0]["column_count"], 0)
        self.assertEqual(ir["tables"][0]["matrix_status"], "untrusted")
        self.assertEqual(
            ir["tables"][0]["structure_html"],
            '<table data-structure-status="needs_human_review"></table>',
        )
        self.assertEqual(ir["blocks"][0]["text"], "妊娠期应个体化选择药物。")
        self.assertEqual(ir["blocks"][0]["block_kind"], "unmapped_source_text")
        ledger = coverage_service.build_source_coverage_ledger(ir)
        self.assertFalse(ledger["coverage_complete"])
        self.assertEqual(
            {unit["coverage_status"] for unit in ledger["units"]},
            {"needs_human_review"},
        )

    def test_selective_table_only_page_preserves_unmapped_prose_for_review(self):
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "order_index": 2,
            "bbox": [1, 20, 100, 80],
            "content": {
                "html": (
                    "<table><tr><th>药物</th><th>推荐</th></tr>"
                    "<tr><td>A</td><td>是</td></tr></table>"
                )
            },
        }
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 0, "items": [table]}],
            "tables": [table],
        }
        packet = _packet(
            [
                {
                    "block_id": "flat-page-1",
                    "page_no": 1,
                    "locator": "page:1;paragraph:1",
                    "text": "孕期说明：应评估个体风险。\n药物 推荐 A 是",
                    "block_hash": "sha256:flat-page-1",
                }
            ]
        )

        ir = ir_service.build_document_ir(
            manifest={**_manifest(), "parse_strategy": "force_vlm_ocr"},
            source_packet=packet,
            parsed=_parsed(structured),
        )

        self.assertEqual(len(ir["blocks"]), 1)
        self.assertIn("孕期说明", ir["blocks"][0]["text"])
        self.assertEqual(ir["blocks"][0]["block_kind"], "unmapped_source_text")
        self.assertEqual(ir["blocks"][0]["role_hint"], "unmapped_source_text")
        ledger = coverage_service.build_source_coverage_ledger(ir)
        block_unit = next(unit for unit in ledger["units"] if unit["unit_type"] == "block")
        self.assertEqual(block_unit["coverage_status"], "needs_human_review")
        self.assertEqual(block_unit["reason"], "structured_page_text_unmapped")
        self.assertFalse(ledger["coverage_complete"])

        structural_packet, structure_map = scope_engine.build_structure_artifacts(
            ir_service.build_scope_source_packet(ir)
        )
        self.assertTrue(structural_packet["blocks"])
        fallback_nodes = [node for node in structure_map["nodes"] if node["role"] == "unmapped_source_text"]
        self.assertEqual(len(fallback_nodes), 1)
        self.assertFalse(fallback_nodes[0]["eligible_for_distillation"])
        self.assertEqual(fallback_nodes[0]["status"], "needs_structure_review")

    def test_selective_table_only_page_deduplicates_fully_covered_flat_table_text(self):
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "bbox": [1, 20, 100, 80],
            "content": {
                "html": (
                    "<table><tr><th>药物</th><th>推荐</th></tr>"
                    "<tr><td>A</td><td>是</td></tr></table>"
                )
            },
        }
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 0, "items": [table]}],
            "tables": [table],
        }
        packet = _packet(
            [
                {
                    "block_id": "flat-table-1",
                    "page_no": 1,
                    "text": "药物 推荐 A 是",
                    "block_hash": "sha256:flat-table-1",
                }
            ]
        )

        ir = ir_service.build_document_ir(
            manifest={**_manifest(), "parse_strategy": "vlm_ocr"},
            source_packet=packet,
            parsed=_parsed(structured),
        )

        self.assertEqual(ir["blocks"], [])
        self.assertEqual(ir["metrics"]["structured_table_count"], 1)

    def test_structured_coverage_key_does_not_erase_clinically_meaningful_symbols(self):
        positive = mineru_ir.coverage_text_key("血钾 1.5 mmol/L，发生率 5%")
        negative = mineru_ir.coverage_text_key("血钾 -1.5 mmol/L，发生率 5%")

        self.assertNotEqual(positive, negative)
        self.assertIn("-", negative)
        self.assertIn(".", negative)
        self.assertIn("%", negative)

    def test_structured_table_coverage_preserves_caption_body_footnote_order(self):
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "content": {
                "caption": ["表 1 妊娠用药"],
                "html": "<table><tr><th>药物</th><th>推荐</th></tr><tr><td>A</td><td>是</td></tr></table>",
                "footnote": ["注：个体化评估"],
            },
        }
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 0, "items": [table]}],
            "tables": [table],
        }

        coverage = mineru_ir.structured_text_coverage_by_page(structured)

        self.assertTrue(
            mineru_ir.text_is_covered_by_structured_page(
                "表 1 妊娠用药 药物 推荐 A 是 注：个体化评估",
                coverage[0],
            )
        )

    def test_structured_coverage_never_matches_across_cell_boundaries_without_source_separator(self):
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "content": {"html": "<table><tr><td>16</td><td>24</td></tr></table>"},
        }
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 0, "items": [table]}],
            "tables": [table],
        }
        coverage = mineru_ir.structured_text_coverage_by_page(structured)

        self.assertEqual(coverage[0], ("16", "24"))
        self.assertFalse(mineru_ir.text_is_covered_by_structured_page("62", coverage[0]))
        self.assertFalse(mineru_ir.text_is_covered_by_structured_page("1624", coverage[0]))
        self.assertTrue(mineru_ir.text_is_covered_by_structured_page("16 24", coverage[0]))

    def test_cross_cell_numeric_false_positive_becomes_auditable_fallback(self):
        table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "bbox": [1, 2, 3, 4],
            "content": {"html": "<table><tr><th>16</th><th>24</th></tr><tr><td>A</td><td>B</td></tr></table>"},
        }
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 0, "items": [table]}],
            "tables": [table],
        }
        packet = _packet(
            [
                {
                    "block_id": "independent-short-body",
                    "page_no": 1,
                    "text": "62",
                    "block_hash": "sha256:62",
                }
            ]
        )

        ir = ir_service.build_document_ir(
            manifest={**_manifest(), "parse_strategy": "vlm_ocr"},
            source_packet=packet,
            parsed=_parsed(structured),
        )

        self.assertEqual([block["text"] for block in ir["blocks"]], ["62"])
        self.assertEqual(ir["blocks"][0]["block_kind"], "unmapped_source_text")
        ledger = coverage_service.build_source_coverage_ledger(ir)
        block_unit = next(unit for unit in ledger["units"] if unit["unit_type"] == "block")
        self.assertEqual(block_unit["coverage_status"], "needs_human_review")
        self.assertEqual(block_unit["reason"], "structured_page_text_unmapped")

    def test_repeated_source_blocks_cannot_reuse_one_structured_fragment(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [
                {
                    "page_idx": 0,
                    "items": [
                        {
                            "item_id": "text-1",
                            "type": "text",
                            "page_idx": 0,
                            "content": {"text": "重复结论"},
                        }
                    ],
                }
            ],
            "tables": [],
        }
        packet = _packet(
            [
                {"block_id": "flat-1", "page_no": 1, "text": "重复结论", "block_hash": "sha256:1"},
                {"block_id": "flat-2", "page_no": 1, "text": "重复结论", "block_hash": "sha256:2"},
            ]
        )

        ir = ir_service.build_document_ir(
            manifest={**_manifest(), "parse_strategy": "vlm_ocr"},
            source_packet=packet,
            parsed=_parsed(structured),
        )

        self.assertEqual([block["text"] for block in ir["blocks"]], ["重复结论", "重复结论"])
        self.assertEqual(
            {block["block_kind"] for block in ir["blocks"]},
            {"text_segment", "unmapped_source_text"},
        )

    def test_table_caption_and_footnote_text_items_are_not_distilled_twice(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [
                {
                    "page_idx": 0,
                    "items": [
                        {"item_id": "caption", "type": "text", "page_idx": 0, "content": {"text": "表 1 妊娠用药"}},
                        {"item_id": "body", "type": "text", "page_idx": 0, "content": {"text": "正文保留"}},
                        {"item_id": "footnote", "type": "text", "page_idx": 0, "content": {"text": "注：个体化评估"}},
                    ],
                }
            ],
            "tables": [
                {
                    "item_id": "table-1",
                    "page_idx": 0,
                    "bbox": [1, 2, 30, 40],
                    "content": {
                        "html": "<table><tr><th>药物</th></tr><tr><td>A</td></tr></table>",
                        "caption": ["表 1 妊娠用药"],
                        "footnote": ["注：个体化评估"],
                    },
                }
            ],
        }
        packet = _packet(
            [
                {
                    "block_id": "body",
                    "page_no": 1,
                    "text": "正文保留",
                    "block_hash": "sha256:body",
                }
            ]
        )
        ir = ir_service.build_document_ir(manifest=_manifest(), source_packet=packet, parsed=_parsed(structured))
        self.assertEqual([block["text"] for block in ir["blocks"]], ["正文保留"])

    def test_mineru_page_items_are_authoritative_and_table_flattening_is_not_duplicated(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [
                {
                    "page_idx": 0,
                    "items": [
                        {
                            "item_id": "text-1",
                            "type": "text",
                            "page_idx": 0,
                            "order_index": 0,
                            "bbox": [1, 1, 10, 10],
                            "content": {"text": "这是正文"},
                        },
                        {
                            "item_id": "table-1",
                            "type": "table",
                            "page_idx": 0,
                            "order_index": 1,
                            "bbox": [1, 20, 100, 80],
                            "content": {"text": "药物 推荐 A 是"},
                        },
                    ],
                }
            ],
            "tables": [
                {
                    "item_id": "table-1",
                    "page_idx": 0,
                    "order_index": 1,
                    "bbox": [1, 20, 100, 80],
                    "content": {
                        "html": "<table><tr><th>药物</th><th>推荐</th></tr><tr><td>A</td><td>是</td></tr></table>"
                    },
                }
            ],
        }
        packet = _packet(
            [
                {
                    "block_id": "flattened-page",
                    "page_no": 1,
                    "text": "这是正文\n药物 推荐 A 是",
                    "block_hash": "sha256:flattened",
                }
            ]
        )
        ir = ir_service.build_document_ir(manifest=_manifest(), source_packet=packet, parsed=_parsed(structured))
        self.assertEqual([block["text"] for block in ir["blocks"]], ["这是正文"])
        self.assertEqual(ir["metrics"]["structured_table_count"], 1)

    def test_html_table_preserves_rowspan_colspan_and_source_locators(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "tables": [
                {
                    "item_id": "table-item-1",
                    "page_idx": 2,
                    "order_index": 1,
                    "bbox": [10, 20, 300, 180],
                    "content": {
                        "html": (
                            "<table><tr><th rowspan='2'>药物</th><th colspan='2'>妊娠</th></tr>"
                            "<tr><td>推荐</td><td>避免</td></tr></table>"
                        ),
                        "caption": ["表 1 妊娠期用药"],
                        "footnote": ["注：个体化评估"],
                        "image_source": "images/table-1.png",
                    },
                }
            ],
        }
        ir = ir_service.build_document_ir(manifest=_manifest(), source_packet=_packet(), parsed=_parsed(structured))

        self.assertEqual(ir["metrics"]["structured_table_count"], 1)
        self.assertEqual(ir["metrics"]["table_cell_count"], 4)
        coordinates = {
            (cell["row_index"], cell["column_index"], cell["rowspan"], cell["colspan"])
            for cell in ir["table_cells"]
        }
        self.assertIn((1, 1, 2, 1), coordinates)
        self.assertIn((1, 2, 1, 2), coordinates)
        self.assertIn((2, 2, 1, 1), coordinates)
        self.assertTrue(all(cell.get("row_id") for cell in ir["table_cells"]))
        self.assertTrue(all("table:" in cell["locator"] for cell in ir["table_cells"]))
        self.assertEqual(ir["tables"][0]["caption"], ["表 1 妊娠期用药"])
        self.assertEqual(ir["tables"][0]["footnote"], ["注：个体化评估"])

        scope_packet = ir_service.build_scope_source_packet(ir)
        row_blocks = [block for block in scope_packet["blocks"] if block.get("block_kind") == "table_row"]
        self.assertEqual(len(row_blocks), 2)
        self.assertEqual(row_blocks[0]["source_ref"]["source_type"], "document_table_row")
        self.assertTrue(row_blocks[0]["source_ref"]["cell_ids"])
        self.assertNotIn("表 1 妊娠期用药", row_blocks[0]["text"])
        self.assertNotIn("注：个体化评估", row_blocks[0]["text"])
        caption_blocks = [block for block in scope_packet["blocks"] if block.get("block_kind") == "table_caption"]
        self.assertEqual(len(caption_blocks), 1)
        self.assertEqual(caption_blocks[0]["text"], "表 1 妊娠期用药")
        footnote_blocks = [block for block in scope_packet["blocks"] if block.get("block_kind") == "table_footnote"]
        self.assertEqual(len(footnote_blocks), 1)
        self.assertIn("注：个体化评估", footnote_blocks[0]["text"])

        coverage = coverage_service.build_source_coverage_ledger(ir)
        table_unit = next(unit for unit in coverage["units"] if unit["unit_type"] == "table")
        self.assertEqual(table_unit["source_ref"]["footnote"], ["注：个体化评估"])
        footnote_unit = next(unit for unit in coverage["units"] if unit["unit_type"] == "table_footnote")
        self.assertEqual(footnote_unit["source_ref"]["footnote_id"], footnote_blocks[0]["source_ref"]["footnote_id"])
        footnote_backfill = coverage_service.backfill_extracted_units(
            coverage,
            [{"item_id": "footnote-item", "source_refs": [footnote_blocks[0]["source_ref"]]}],
        )
        statuses = {unit["unit_type"]: unit["coverage_status"] for unit in footnote_backfill["units"]}
        self.assertEqual(statuses["table_footnote"], "extracted")
        self.assertEqual(statuses["table"], "pending")
        self.assertEqual(statuses["table_row"], "pending")
        self.assertEqual(statuses["table_cell"], "pending")

        changed_structured = deepcopy(structured)
        changed_structured["tables"][0]["content"]["footnote"] = ["注：必须调整剂量"]
        changed_ir = ir_service.build_document_ir(
            manifest=_manifest(),
            source_packet=_packet(),
            parsed=_parsed(changed_structured),
        )
        self.assertNotEqual(ir["ir_hash"], changed_ir["ir_hash"])

    def test_multilevel_header_paths_are_expanded_for_data_cells(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "tables": [
                {
                    "item_id": "header-table",
                    "page_idx": 0,
                    "bbox": [1, 2, 100, 200],
                    "content": {
                        "html": (
                            "<table><tr><th rowspan='2'>药物</th><th colspan='2'>妊娠</th></tr>"
                            "<tr><th>推荐</th><th>避免</th></tr>"
                            "<tr><th>拉莫三嗪</th><td>优先</td><td>慎用</td></tr>"
                            "<tr><th>丙戊酸</th><td>次选</td><td>避免</td></tr></table>"
                        )
                    },
                }
            ],
        }
        ir = ir_service.build_document_ir(manifest=_manifest(), source_packet=_packet(), parsed=_parsed(structured))
        table = ir["tables"][0]
        self.assertEqual(table["header_rows_json"], [1, 2])
        by_text = {cell["text"]: cell for cell in ir["table_cells"]}
        self.assertEqual(
            [value["text"] for value in by_text["优先"]["header_path_json"]],
            ["妊娠", "推荐", "拉莫三嗪"],
        )
        self.assertEqual([value["text"] for value in by_text["拉莫三嗪"]["header_path_json"]], ["药物"])
        self.assertEqual(
            [value["text"] for value in by_text["次选"]["header_path_json"]],
            ["妊娠", "推荐", "丙戊酸"],
        )

    def test_asymmetric_rowspan_does_not_promote_data_values_to_headers(self):
        cells = mineru_ir.parse_html_table_cells(
            "<table>"
            "<tr><th rowspan='2'>类别</th><th>项目</th><th>值</th></tr>"
            "<tr><th>子项目</th><td>10</td></tr>"
            "<tr><th>A</th><td>a1</td><td>20</td></tr>"
            "</table>"
        )
        for index, cell in enumerate(cells, start=1):
            cell["cell_id"] = f"cell-{index}"

        header_rows = mineru_ir.assign_table_header_paths(cells)
        by_text = {cell["text"]: cell for cell in cells}

        self.assertEqual(header_rows, [1])
        self.assertFalse(by_text["10"]["is_header"])
        self.assertEqual([value["text"] for value in by_text["10"]["header_path_json"]], ["值", "子项目"])
        self.assertEqual([value["text"] for value in by_text["20"]["header_path_json"]], ["值", "A"])
        self.assertNotIn("10", [value["text"] for value in by_text["20"]["header_path_json"]])

    def test_empty_corner_cell_does_not_break_column_headers_or_cross_link_siblings(self):
        cells = mineru_ir.parse_html_table_cells(
            "<table>"
            "<tr><td></td><th>男</th><th>女</th></tr>"
            "<tr><th>剂量</th><td>10 mg</td><td>8 mg</td></tr>"
            "</table>"
        )
        for index, cell in enumerate(cells, start=1):
            cell["cell_id"] = f"cell-{index}"

        header_rows = mineru_ir.assign_table_header_paths(cells)
        by_text = {cell["text"]: cell for cell in cells if cell["text"]}

        self.assertEqual(header_rows, [1])
        self.assertEqual(
            [(value["axis"], value["text"]) for value in by_text["10 mg"]["header_path_json"]],
            [("column", "男"), ("row", "剂量")],
        )
        self.assertEqual(
            [(value["axis"], value["text"]) for value in by_text["8 mg"]["header_path_json"]],
            [("column", "女"), ("row", "剂量")],
        )
        self.assertNotIn("男", [value["text"] for value in by_text["女"]["header_path_json"]])

    def test_untyped_or_mixed_td_headers_fail_closed_for_human_review(self):
        for html in (
            "<table><tr><td>组别</td><td>男</td><td>女</td></tr><tr><td>剂量</td><td>10</td><td>8</td></tr></table>",
            "<table><tr><td>组别</td><th>男</th><th>女</th></tr><tr><th>剂量</th><td>10</td><td>8</td></tr></table>",
        ):
            with self.subTest(html=html):
                table = {
                    "item_id": "table-ambiguous",
                    "type": "table",
                    "page_idx": 0,
                    "order_index": 1,
                    "bbox": [1, 2, 30, 40],
                    "content": {"html": html},
                }
                tables, cells = mineru_ir.normalize_mineru_structured_content(
                    manifest=_manifest(),
                    structured_content={
                        "schema_version": "mineru_structured_content/v1",
                        "pages": [{"page_idx": 0, "items": [table]}],
                        "tables": [table],
                    },
                )

                self.assertEqual(tables[0]["header_rows_json"], [])
                self.assertEqual(tables[0]["structure_status"], "needs_human_review")
                self.assertTrue(mineru_ir.table_header_structure_needs_review(cells, []))

    def test_numbered_caption_promotes_complete_td_only_header_band(self):
        table = {
            "item_id": "table-captioned",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "bbox": [1, 2, 30, 40],
            "content": {
                "caption": ["表 7 药物相互作用"],
                "html": (
                    "<table>"
                    "<tr><td rowspan='2'>添加药物</td><td colspan='2'>原有药物</td></tr>"
                    "<tr><td>药物 A</td><td>药物 B</td></tr>"
                    "<tr><td>药物 C</td><td>下降</td><td>不变</td></tr>"
                    "</table>"
                ),
            },
        }

        tables, cells = mineru_ir.normalize_mineru_structured_content(
            manifest=_manifest(),
            structured_content={
                "schema_version": "mineru_structured_content/v1",
                "pages": [{"page_idx": 0, "items": [table]}],
                "tables": [table],
            },
        )

        self.assertEqual(tables[0]["header_rows_json"], [1, 2])
        self.assertEqual(tables[0]["structure_status"], "structured")
        by_text = {cell["text"]: cell for cell in cells}
        self.assertEqual(
            [header["text"] for header in by_text["下降"]["header_path_json"]],
            ["原有药物", "药物 A"],
        )

    def test_captioned_td_header_inference_rejects_incomplete_first_row(self):
        cells = mineru_ir.parse_html_table_cells(
            "<table><tr><td>组别</td><td colspan='2'></td></tr>"
            "<tr><td>A</td><td>10</td><td>8</td></tr></table>"
        )

        promoted = mineru_ir.promote_captioned_td_header_rows(cells, ["表 1 不完整表头"])

        self.assertEqual(promoted, [])
        self.assertFalse(any(cell["is_header"] for cell in cells))

    def test_ir_hash_is_content_based_not_run_identity_based(self):
        base = ir_service.build_document_ir(manifest=_manifest(), source_packet=_packet())
        repeated = ir_service.build_document_ir(
            manifest={**_manifest(), "run_id": "distill-run-2", "parse_run_id": "parse-run-2"},
            source_packet=_packet(),
        )
        self.assertEqual(base["ir_hash"], repeated["ir_hash"])

    def test_markdown_table_is_normalized_when_html_is_missing(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "tables": [
                {
                    "item_id": "markdown-table",
                    "page_idx": 0,
                    "bbox": [1, 2, 3, 4],
                    "content": {"text": "| 药物 | 推荐 |\n| --- | --- |\n| 左乙拉西坦 | 是 |"},
                }
            ],
        }
        tables, cells = mineru_ir.normalize_mineru_structured_content(
            manifest=_manifest(), structured_content=structured
        )
        self.assertEqual(tables[0]["structure_status"], "structured")
        self.assertEqual(len(cells), 4)
        self.assertEqual(cells[-1]["text"], "是")

    def test_same_caption_on_consecutive_pages_stitches_cross_page_table(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "tables": [
                {
                    "item_id": "part-1",
                    "page_idx": 0,
                    "bbox": [1, 1, 10, 10],
                    "content": {"html": "<table><tr><th>A</th></tr><tr><td>1</td></tr></table>", "caption": ["表 3 推荐矩阵"]},
                },
                {
                    "item_id": "part-2",
                    "page_idx": 1,
                    "bbox": [1, 1, 10, 10],
                    "content": {"html": "<table><tr><th>A</th></tr><tr><td>2</td></tr></table>", "caption": ["表 3 推荐矩阵"]},
                },
            ],
        }
        tables, cells = mineru_ir.normalize_mineru_structured_content(
            manifest=_manifest(), structured_content=structured
        )
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0]["page_numbers"], [1, 2])
        self.assertEqual(tables[0]["row_count"], 3)
        self.assertEqual(max(cell["row_index"] for cell in cells), 3)
        self.assertEqual([cell["text"] for cell in cells if cell["text"] == "A"], ["A"])
        self.assertEqual(tables[0]["deduplicated_header_rows"][0]["page_no"], 2)
        self.assertEqual(tables[0]["deduplicated_header_rows"][0]["row_count"], 1)

    def test_continuation_marker_does_not_merge_incompatible_columns(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "tables": [
                {
                    "item_id": "part-1",
                    "page_idx": 0,
                    "bbox": [1, 1, 10, 10],
                    "content": {"html": "<table><tr><td>A</td><td>B</td></tr></table>"},
                },
                {
                    "item_id": "part-2",
                    "page_idx": 1,
                    "bbox": [1, 1, 10, 10],
                    "content": {
                        "html": "<table><tr><td>A</td><td>B</td><td>C</td></tr></table>",
                        "table_type": "continued",
                    },
                },
            ],
        }
        tables, _cells = mineru_ir.normalize_mineru_structured_content(
            manifest=_manifest(),
            structured_content=structured,
        )
        self.assertEqual(len(tables), 2)

    def test_missing_bbox_fails_soft_to_human_review(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "tables": [
                {
                    "item_id": "no-bbox",
                    "page_idx": 0,
                    "content": {"html": "<table><tr><td>内容</td></tr></table>"},
                }
            ],
        }
        ir = ir_service.build_document_ir(manifest=_manifest(), source_packet=_packet(), parsed=_parsed(structured))
        self.assertEqual(ir["tables"][0]["structure_status"], "needs_human_review")
        ledger = coverage_service.build_source_coverage_ledger(ir)
        table_units = [unit for unit in ledger["units"] if unit["unit_type"] == "table"]
        self.assertEqual(table_units[0]["coverage_status"], "needs_human_review")
        self.assertFalse(ledger["coverage_complete"])

    def test_fast_table_candidate_creates_blocking_placeholder(self):
        packet = _packet(
            [
                {
                    "block_id": "table-like",
                    "page_no": 2,
                    "locator": "page:2;paragraph:1",
                    "block_kind": "table_like_text_candidate",
                    "text": "药物\t适应证\t推荐\nA\tB\tC",
                    "block_hash": "sha256:table-like",
                }
            ]
        )
        parsed = SimpleNamespace(parse_sources=["pymupdf"], metadata=None)
        ir = ir_service.build_document_ir(manifest={**_manifest(), "parse_strategy": "fast"}, source_packet=packet, parsed=parsed)
        self.assertEqual(ir["tables"][0]["structure_status"], "placeholder")
        self.assertEqual(ir["metrics"]["structured_table_count"], 0)
        ledger = coverage_service.build_source_coverage_ledger(ir)
        self.assertGreater(ledger["metrics"]["needs_human_review_count"], 0)
        self.assertFalse(ledger["coverage_complete"])

    def test_repeated_first_page_block_is_header_not_metadata(self):
        packet = _packet(
            [
                {"block_id": "h1", "page_no": 1, "locator": "page:1;paragraph:1", "text": "期刊页眉", "block_hash": "sha256:h1"},
                {"block_id": "b1", "page_no": 1, "locator": "page:1;paragraph:2", "text": "第一页正文", "block_hash": "sha256:b1"},
                {"block_id": "h2", "page_no": 2, "locator": "page:2;paragraph:1", "text": "期刊页眉", "block_hash": "sha256:h2"},
                {"block_id": "b2", "page_no": 2, "locator": "page:2;paragraph:2", "text": "第二页正文", "block_hash": "sha256:b2"},
            ]
        )
        ir = ir_service.build_document_ir(manifest=_manifest(), source_packet=packet)
        hints = {block["block_id"]: block["role_hint"] for block in ir["blocks"]}
        self.assertEqual(hints["h1"], "header")
        self.assertEqual(hints["h2"], "header")
        self.assertEqual(hints["b1"], "body")


class DocumentSourceCoverageServiceTests(unittest.TestCase):
    def setUp(self):
        self.ir = ir_service.build_document_ir(manifest=_manifest(), source_packet=_packet())
        self.ir["parse_run_id"] = "parse-run-1"
        self.ledger = coverage_service.build_source_coverage_ledger(self.ir)

    def test_live_hash_changes_and_stale_write_conflicts(self):
        unit_id = self.ledger["units"][0]["coverage_unit_id"]
        initial_hash = self.ledger["coverage_state_hash"]
        updated = coverage_service.apply_coverage_updates(
            self.ledger,
            [{"coverage_unit_id": unit_id, "coverage_status": "no_eligible_knowledge"}],
            expected_coverage_state_hash=initial_hash,
            reviewer_user_id="reviewer-1",
            reviewed_at="2026-07-15T12:00:00+00:00",
        )
        self.assertNotEqual(initial_hash, updated["coverage_state_hash"])
        self.assertEqual(updated["units"][0]["reviewed_by"], "reviewer-1")
        with self.assertRaisesRegex(coverage_service.CoverageStateConflict, "coverage_state_conflict"):
            coverage_service.apply_coverage_updates(
                updated,
                [{"coverage_unit_id": unit_id, "coverage_status": "excluded_with_reason", "reason": "duplicate"}],
                expected_coverage_state_hash=initial_hash,
                reviewer_user_id="reviewer-2",
                reviewed_at="2026-07-15T12:01:00+00:00",
            )

    def test_manual_extracted_status_requires_candidate_item(self):
        with self.assertRaisesRegex(ValueError, "coverage_candidate_item_required"):
            coverage_service.apply_coverage_updates(
                self.ledger,
                [
                    {
                        "coverage_unit_id": self.ledger["units"][0]["coverage_unit_id"],
                        "coverage_status": "extracted",
                    }
                ],
                expected_coverage_state_hash=self.ledger["coverage_state_hash"],
                reviewer_user_id="reviewer-1",
                reviewed_at="2026-07-15T12:00:00+00:00",
            )

    def test_coverage_update_rejects_embedded_hash_that_does_not_match_units(self):
        tampered = deepcopy(self.ledger)
        tampered["units"][0]["reason"] = "tampered-without-rehash"
        with self.assertRaisesRegex(coverage_service.CoverageStateConflict, "coverage_state_hash_mismatch"):
            coverage_service.apply_coverage_updates(
                tampered,
                [],
                expected_coverage_state_hash=self.ledger["coverage_state_hash"],
                reviewer_user_id="reviewer-1",
                reviewed_at="2026-07-15T12:00:00+00:00",
            )

    def test_explicit_table_review_is_not_overwritten_by_child_derivation(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [],
            "tables": [
                {
                    "item_id": "table-1",
                    "page_idx": 0,
                    "bbox": [1, 2, 30, 40],
                    "content": {"html": "<table><tr><th>药物</th></tr><tr><td>A</td></tr></table>"},
                }
            ],
        }
        table_ir = ir_service.build_document_ir(manifest=_manifest(), source_packet=_packet(), parsed=_parsed(structured))
        ledger = coverage_service.build_source_coverage_ledger(table_ir)
        updates = []
        for unit in ledger["units"]:
            if unit["unit_type"] == "table":
                updates.append(
                    {
                        "coverage_unit_id": unit["coverage_unit_id"],
                        "coverage_status": "excluded_with_reason",
                        "reason": "human_reviewed_duplicate",
                    }
                )
            else:
                updates.append(
                    {
                        "coverage_unit_id": unit["coverage_unit_id"],
                        "coverage_status": "no_eligible_knowledge",
                    }
                )

        updated = coverage_service.apply_coverage_updates(
            ledger,
            updates,
            expected_coverage_state_hash=ledger["coverage_state_hash"],
            reviewer_user_id="reviewer-1",
            reviewed_at="2026-07-16T12:00:00+00:00",
        )
        table_unit = next(unit for unit in updated["units"] if unit["unit_type"] == "table")
        self.assertEqual(table_unit["coverage_status"], "excluded_with_reason")
        self.assertEqual(table_unit["reason"], "human_reviewed_duplicate")

        rederived = coverage_service.backfill_extracted_units(updated, [])
        table_unit = next(unit for unit in rederived["units"] if unit["unit_type"] == "table")
        self.assertEqual(table_unit["coverage_status"], "excluded_with_reason")
        self.assertEqual(table_unit["reason"], "human_reviewed_duplicate")

    def test_human_reason_matching_legacy_derived_text_is_still_preserved(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [],
            "tables": [
                {
                    "item_id": "table-1",
                    "page_idx": 0,
                    "bbox": [1, 2, 30, 40],
                    "content": {"html": "<table><tr><th>药物</th></tr><tr><td>A</td></tr></table>"},
                }
            ],
        }
        table_ir = ir_service.build_document_ir(manifest=_manifest(), source_packet=_packet(), parsed=_parsed(structured))
        ledger = coverage_service.build_source_coverage_ledger(table_ir)
        table_unit = next(unit for unit in ledger["units"] if unit["unit_type"] == "table")
        updated = coverage_service.apply_coverage_updates(
            ledger,
            [
                {
                    "coverage_unit_id": table_unit["coverage_unit_id"],
                    "coverage_status": "excluded_with_reason",
                    "reason": "derived_from_child_coverage",
                }
            ],
            expected_coverage_state_hash=ledger["coverage_state_hash"],
            reviewer_user_id="reviewer-1",
            reviewed_at="2026-07-16T12:00:00+00:00",
        )

        rederived = coverage_service.backfill_extracted_units(updated, [])
        reviewed_table = next(unit for unit in rederived["units"] if unit["unit_type"] == "table")
        self.assertEqual(reviewed_table["coverage_status"], "excluded_with_reason")
        self.assertEqual(reviewed_table["reason"], "derived_from_child_coverage")
        self.assertEqual(reviewed_table["reviewed_by"], "reviewer-1")

    def test_value_tier_only_update_does_not_freeze_table_parent_derivation(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [],
            "tables": [
                {
                    "item_id": "table-1",
                    "page_idx": 0,
                    "bbox": [1, 2, 30, 40],
                    "content": {"html": "<table><tr><th>药物</th></tr><tr><td>A</td></tr></table>"},
                }
            ],
        }
        table_ir = ir_service.build_document_ir(manifest=_manifest(), source_packet=_packet(), parsed=_parsed(structured))
        ledger = coverage_service.build_source_coverage_ledger(table_ir)
        table_unit = next(unit for unit in ledger["units"] if unit["unit_type"] == "table")
        updated = coverage_service.apply_coverage_updates(
            ledger,
            [{"coverage_unit_id": table_unit["coverage_unit_id"], "value_tier_override": "medium"}],
            expected_coverage_state_hash=ledger["coverage_state_hash"],
            reviewer_user_id="reviewer-1",
            reviewed_at="2026-07-16T12:00:00+00:00",
        )
        updated_table = next(unit for unit in updated["units"] if unit["unit_type"] == "table")
        self.assertIsNone(updated_table["reviewed_by"])
        self.assertEqual(updated_table["value_tier_override"], "medium")

    def test_value_tier_only_update_does_not_clear_structure_blocker(self):
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [],
            "tables": [
                {
                    "item_id": "table-1",
                    "page_idx": 0,
                    "content": {"html": "<table><tr><th>药物</th></tr><tr><td>A</td></tr></table>"},
                }
            ],
        }
        table_ir = ir_service.build_document_ir(manifest=_manifest(), source_packet=_packet(), parsed=_parsed(structured))
        ledger = coverage_service.build_source_coverage_ledger(table_ir)
        table_unit = next(unit for unit in ledger["units"] if unit["unit_type"] == "table")

        updated = coverage_service.apply_coverage_updates(
            ledger,
            [{"coverage_unit_id": table_unit["coverage_unit_id"], "value_tier_override": "medium"}],
            expected_coverage_state_hash=ledger["coverage_state_hash"],
            reviewer_user_id="reviewer-1",
            reviewed_at="2026-07-16T12:00:00+00:00",
        )
        updated_table = next(unit for unit in updated["units"] if unit["unit_type"] == "table")

        self.assertEqual(updated_table["coverage_status"], "needs_human_review")
        self.assertEqual(updated_table["reason"], "table_structure_unproven")
        self.assertEqual(updated_table["value_tier_override"], "medium")

    def test_direct_whole_table_item_does_not_bypass_child_coverage(self):
        ledger = coverage_service._with_report_and_hash(
            {
                "schema_version": coverage_service.COVERAGE_LEDGER_SCHEMA_VERSION,
                "parse_run_id": "parse-1",
                "units": [
                    {
                        "coverage_unit_id": "table",
                        "unit_type": "table",
                        "source_ref": {
                            "source_type": "document_table",
                            "parse_run_id": "parse-1",
                            "table_id": "table-1",
                            "coverage_derivation_policy": "child_units",
                        },
                        "coverage_status": "pending",
                        "reason": "",
                        "reviewed_by": None,
                        "reviewed_at": None,
                        "candidate_item_ids_json": [],
                        "spot_check_decision": None,
                        "value_tier_override": "high",
                    },
                    {
                        "coverage_unit_id": "row-1",
                        "unit_type": "table_row",
                        "source_ref": {
                            "source_type": "document_table_row",
                            "parse_run_id": "parse-1",
                            "table_id": "table-1",
                            "row_id": "row-1",
                            "cell_ids": ["cell-1"],
                        },
                        "coverage_status": "pending",
                        "reason": "",
                        "reviewed_by": None,
                        "reviewed_at": None,
                        "candidate_item_ids_json": [],
                        "spot_check_decision": None,
                        "value_tier_override": "high",
                    },
                ],
            }
        )

        updated = coverage_service.backfill_extracted_units(
            ledger,
            [
                {
                    "item_id": "whole-table-item",
                    "source_refs": [
                        {
                            "source_type": "document_table",
                            "parse_run_id": "parse-1",
                            "table_id": "table-1",
                        }
                    ],
                }
            ],
        )
        by_id = {unit["coverage_unit_id"]: unit for unit in updated["units"]}
        self.assertEqual(by_id["table"]["coverage_status"], "pending")
        self.assertEqual(by_id["row-1"]["coverage_status"], "pending")

    def test_direct_whole_table_item_does_not_bypass_structure_blocker(self):
        ledger = coverage_service._with_report_and_hash(
            {
                "schema_version": coverage_service.COVERAGE_LEDGER_SCHEMA_VERSION,
                "parse_run_id": "parse-1",
                "units": [
                    {
                        "coverage_unit_id": "table",
                        "unit_type": "table",
                        "source_ref": {
                            "source_type": "document_table",
                            "parse_run_id": "parse-1",
                            "table_id": "table-1",
                            "coverage_derivation_policy": "structure_blocked",
                        },
                        "coverage_status": "needs_human_review",
                        "reason": "table_structure_unproven",
                        "reviewed_by": None,
                        "reviewed_at": None,
                        "candidate_item_ids_json": [],
                        "spot_check_decision": None,
                        "value_tier_override": "high",
                    }
                ],
            }
        )

        updated = coverage_service.backfill_extracted_units(
            ledger,
            [
                {
                    "item_id": "whole-table-item",
                    "source_refs": [
                        {
                            "source_type": "document_table",
                            "parse_run_id": "parse-1",
                            "table_id": "table-1",
                        }
                    ],
                }
            ],
        )
        table = updated["units"][0]
        self.assertEqual(table["coverage_status"], "needs_human_review")
        self.assertEqual(table["reason"], "table_structure_unproven")
        self.assertEqual(table["candidate_item_ids_json"], [])

    def test_hash_covers_every_mutable_field(self):
        base = self.ledger["units"]
        base_hash = coverage_service.coverage_state_hash(base)
        for field in coverage_service.MUTABLE_COVERAGE_FIELDS:
            changed = [dict(unit) for unit in base]
            changed[0][field] = {"checked": True} if field == "spot_check_decision" else ["item-1"] if field == "candidate_item_ids_json" else "changed"
            with self.subTest(field=field):
                self.assertNotEqual(base_hash, coverage_service.coverage_state_hash(changed))

    def test_one_table_row_item_does_not_cover_sibling_rows_or_cells(self):
        def unit(unit_id, source_type, *, row_id=None, cell_ids=None):
            return {
                "coverage_unit_id": unit_id,
                "unit_type": "table" if source_type == "document_table" else source_type.removeprefix("document_table_"),
                "source_ref": {
                    "source_type": source_type,
                    "parse_run_id": "parse-1",
                    "table_id": "table-1",
                    "row_id": row_id,
                    "cell_ids": cell_ids or [],
                },
                "coverage_status": "pending",
                "reason": "",
                "reviewed_by": None,
                "reviewed_at": None,
                "candidate_item_ids_json": [],
                "spot_check_decision": None,
                "value_tier_override": "high",
            }

        ledger = coverage_service._with_report_and_hash(
            {
                "schema_version": coverage_service.COVERAGE_LEDGER_SCHEMA_VERSION,
                "parse_run_id": "parse-1",
                "units": [
                    unit("table", "document_table"),
                    unit("row-1", "document_table_row", row_id="row-1", cell_ids=["cell-1"]),
                    unit("row-2", "document_table_row", row_id="row-2", cell_ids=["cell-2"]),
                    unit("cell-1", "document_table_cell", row_id="row-1", cell_ids=["cell-1"]),
                    unit("cell-2", "document_table_cell", row_id="row-2", cell_ids=["cell-2"]),
                ],
            }
        )
        updated = coverage_service.backfill_extracted_units(
            ledger,
            [
                {
                    "item_id": "item-row-1",
                    "source_refs": [
                        {
                            "source_type": "document_table_row",
                            "parse_run_id": "parse-1",
                            "table_id": "table-1",
                            "row_id": "row-1",
                            "cell_ids": ["cell-1"],
                        }
                    ],
                }
            ],
        )
        statuses = {unit["coverage_unit_id"]: unit["coverage_status"] for unit in updated["units"]}
        self.assertEqual(statuses["table"], "pending")
        self.assertEqual(statuses["row-1"], "extracted")
        self.assertEqual(statuses["cell-1"], "extracted")
        self.assertEqual(statuses["row-2"], "pending")
        self.assertEqual(statuses["cell-2"], "pending")

        completed = coverage_service.backfill_extracted_units(
            ledger,
            [
                {
                    "item_id": f"item-{row_id}",
                    "source_refs": [
                        {
                            "source_type": "document_table_row",
                            "parse_run_id": "parse-1",
                            "table_id": "table-1",
                            "row_id": row_id,
                            "cell_ids": [cell_id],
                        }
                    ],
                }
                for row_id, cell_id in (("row-1", "cell-1"), ("row-2", "cell-2"))
            ],
        )
        completed_by_id = {unit["coverage_unit_id"]: unit for unit in completed["units"]}
        self.assertEqual(completed_by_id["table"]["coverage_status"], "extracted")
        self.assertEqual(completed_by_id["table"]["reason"], "derived_from_child_coverage")


class DocumentTableKnowledgeSchemaTests(unittest.TestCase):
    def test_new_table_type_maps_to_existing_db_type_and_keeps_structured_subtype(self):
        item_type, payload, subtype = table_schema.normalize_table_knowledge_item(
            item_type="drug_interaction_matrix",
            normalized_payload={"columns": ["药物", "影响"]},
            source_refs=[
                {
                    "source_type": "document_table_row",
                    "parse_run_id": "parse-run-1",
                    "table_id": "table-1",
                    "row_id": "row-1",
                    "cell_ids": ["cell-1", "cell-2"],
                }
            ],
        )
        self.assertEqual(item_type, "evidence_summary")
        self.assertEqual(subtype, "drug_interaction_matrix")
        self.assertEqual(payload["table_knowledge_type"], "drug_interaction_matrix")
        self.assertEqual(payload["table_source"]["row_ids"], ["row-1"])

    def test_table_subtype_without_table_ref_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "table_knowledge_source_ref_required"):
            table_schema.normalize_table_knowledge_item(
                item_type="recommendation",
                normalized_payload={"table_knowledge_type": "drug_recommendation_matrix"},
                source_refs=[],
            )

    def test_table_footnote_can_be_a_first_class_table_fact(self):
        item_type, payload, subtype = table_schema.normalize_table_knowledge_item(
            item_type="table_fact",
            normalized_payload={},
            source_refs=[
                {
                    "source_type": "document_table_footnote",
                    "parse_run_id": "parse-run-1",
                    "table_id": "table-1",
                    "footnote_id": "dfootnote-1",
                }
            ],
        )
        self.assertEqual(item_type, "evidence_summary")
        self.assertEqual(subtype, "table_fact")
        self.assertEqual(payload["table_source"]["footnote_ids"], ["dfootnote-1"])

    def test_table_caption_can_be_a_first_class_table_fact(self):
        item_type, payload, subtype = table_schema.normalize_table_knowledge_item(
            item_type="table_fact",
            normalized_payload={},
            source_refs=[
                {
                    "source_type": "document_table_caption",
                    "parse_run_id": "parse-run-1",
                    "table_id": "table-1",
                    "caption_id": "dcaption-1",
                }
            ],
        )
        self.assertEqual(item_type, "evidence_summary")
        self.assertEqual(subtype, "table_fact")
        self.assertEqual(payload["table_source"]["caption_ids"], ["dcaption-1"])

    def test_existing_item_type_with_table_ref_defaults_to_table_fact(self):
        item_type, payload, subtype = table_schema.normalize_table_knowledge_item(
            item_type="recommendation",
            normalized_payload={"summary": "表格中的推荐"},
            source_refs=[
                {
                    "source_type": "document_table_row",
                    "parse_run_id": "parse-run-1",
                    "table_id": "table-1",
                    "row_id": "row-1",
                    "cell_ids": ["cell-1"],
                }
            ],
        )
        self.assertEqual(item_type, "recommendation")
        self.assertEqual(subtype, "table_fact")
        self.assertEqual(payload["table_knowledge_type"], "table_fact")


if __name__ == "__main__":
    unittest.main()
