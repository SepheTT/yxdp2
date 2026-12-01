from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services import document_ingest_contract as ingest_contract
from app.services import document_retrieval_projection_repository_service as projection_repo
from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_retrieval_projection_repository_service import (
    PROJECTION_FILE,
    RetrievalProjectionRepositoryError,
    persist_retrieval_projection,
    verify_retrieval_projection_artifact,
)
from app.services.document_retrieval_projection_service import (
    DEFAULT_V3_CHILD_MAX_TOKENS,
    DEFAULT_V3_PARENT_MAX_TOKENS,
    DEFAULT_V3_TOKEN_OVERLAP,
    DETERMINISTIC_UNICODE_TOKENIZER_VERSION,
    LEXICAL_ANALYZER_VERSION,
    TABLE_CONTINUATION_POLICY,
    ProjectionV3Error,
    analyze_search_text,
    build_document_retrieval_projection,
    build_document_retrieval_projection_v3,
    deterministic_unicode_token_spans,
    lexical_analyze_unicode_v1,
    rebuild_v3_evidence_text,
    retrieval_payload_v3,
    source_unit_token_windows,
    validate_document_retrieval_projection_v3,
)
from app.services.document_structure_annotation_repository_service import (
    ANNOTATION_FILE,
    StructureAnnotationRepositoryError,
    persist_structure_annotation,
    verify_structure_annotation_artifact,
)
from app.services.document_structure_annotation_service import (
    _deterministic_heading,
    build_document_structure_annotation,
    validate_document_structure_annotation,
)
from app.services.document_structure_contract import validate_figure_graph
from app.services.document_structure_serialization_service import render_figure_mermaid
from app.services.document_table_page_safety_service import (
    build_table_page_safety_receipt,
)


def _block(
    block_id: str,
    order: int,
    text: str,
    *,
    kind: str = "paragraph",
    role: str = "body",
    heading_level: int | None = None,
) -> dict:
    value = {
        "block_id": block_id,
        "page_no": 1,
        "page_order_index": order,
        "order_index": order,
        "block_kind": kind,
        "role_hint": role,
        "text": text,
        "text_hash": sha256_uri(text),
        "block_hash": canonical_hash([block_id, text]),
    }
    if heading_level is not None:
        value["heading_level"] = heading_level
    return value


def _document_ir() -> dict:
    blocks = [
        _block("h1", 1, "1 总则", kind="section_heading", role="heading", heading_level=1),
        _block("b1", 2, "范围正文。"),
        _block("h11", 3, "1.1 适应症", kind="section_heading", role="heading", heading_level=2),
        _block("b2", 4, "  奥美拉唑用于反流性食管炎。\n需结合患者情况。  "),
        _block("li1", 5, "（1）第一项", kind="list_item", role="list_item"),
        _block("li2", 6, "（2）第二项", kind="list_item", role="list_item"),
        # Parser level is deliberately ignored for an unnumbered heading.
        _block("hu", 7, "注意事项", kind="section_heading", role="heading", heading_level=4),
        _block("bu", 8, "平级章节正文。"),
        # Level 2 cannot be closed after an unnumbered flat boundary.  Only
        # this span is unresolved; the next level-1 heading recovers.
        _block(
            "hc",
            9,
            "2.1 冲突章节",
            kind="section_heading",
            role="heading",
            heading_level=3,
        ),
        _block("bc", 10, "冲突范围正文。"),
        _block("h3", 11, "3 表格", kind="section_heading", role="heading", heading_level=1),
        _block("b3", 12, "表格前正文。"),
    ]
    table = {
        "table_id": "t1",
        "page_no": 1,
        "page_numbers": [1],
        "page_order_index": 13,
        "caption": ["适应症"],
        "footnote": ["仅供核对"],
        "structure_status": "structured",
        "bbox": [0, 0, 10, 10],
    }
    cells = [
        {
            "cell_id": "c1",
            "table_id": "t1",
            "text": "药物",
            "header_path_json": [{"text": "药物"}],
        },
        {
            "cell_id": "c2",
            "table_id": "t1",
            "text": "反流性食管炎",
            "header_path_json": [{"text": "适应症"}],
        },
    ]
    rows = [
        {
            "row_id": "r1",
            "table_id": "t1",
            "row_index": 1,
            "page_no": 1,
            "page_order_index": 13,
            "cell_ids": ["c1", "c2"],
        }
    ]
    ir = {
        "schema_version": "document_ir/v3",
        "parse_run_id": "prun-1",
        "source_title": "PPI 指南",
        "parser_backend": "fixture-parser",
        "blocks": blocks,
        "tables": [table],
        "table_rows": rows,
        "table_cells": cells,
        "figures": [],
    }
    ir["ir_hash"] = canonical_hash(
        {"schema_version": ir["schema_version"], "blocks": blocks, "tables": [table], "rows": rows, "cells": cells}
    )
    return ir


def _annotation(ir: dict) -> dict:
    return build_document_structure_annotation(
        ir,
        source_document_id="doc-1",
        parse_run_id="prun-1",
        annotation_id="dsa-fixed",
    )


def _projection(ir: dict, annotation: dict) -> dict:
    return build_document_retrieval_projection_v3(
        ir,
        annotation,
        source_document_id="doc-1",
        parse_run_id="prun-1",
        projection_id="drp-fixed",
        embedding_identity={"model": "embed-local", "revision": "sha256:revision", "dimension": 1024},
        child_max_tokens=24,
        token_overlap=4,
        parent_max_tokens=96,
    )


class DocumentStructureAnnotationBuilderTests(unittest.TestCase):
    def test_high_confidence_visual_table_candidate_is_excluded_from_projection(self):
        ir = _document_ir()
        target = next(block for block in ir["blocks"] if block["block_id"] == "b2")
        target["retrieval_exclusion_reason"] = "suspected_visual_table_review_required"
        ir["ir_hash"] = canonical_hash(ir)
        annotation = _annotation(ir)
        projection = _projection(ir, annotation)

        self.assertFalse(
            any((chunk.get("source_ref") or {}).get("block_id") == "b2" for chunk in projection["chunks"])
        )
        excluded = next(item for item in projection["excluded_units"] if item.get("unit_id") == "b2")
        self.assertEqual(excluded["reason"], "suspected_visual_table_review_required")

    def test_numbered_hierarchy_flat_parser_boundary_and_span_local_conflict(self):
        ir = _document_ir()
        annotation = _annotation(ir)
        replay = _annotation(copy.deepcopy(ir))
        self.assertEqual(annotation, replay)
        self.assertEqual(annotation["annotation_hash"], replay["annotation_hash"])
        self.assertEqual(
            annotation["annotation_identity_hash"],
            ingest_contract.structure_annotation_identity_hash(
                document_ir_hash=ir["ir_hash"]
            ),
        )
        validate_document_structure_annotation(annotation, document_ir=ir)

        nodes_by_heading = {
            node.get("heading_block_id"): node
            for node in annotation["structure_nodes"]
            if node.get("heading_block_id")
        }
        self.assertEqual(
            nodes_by_heading["h11"]["parent_node_id"],
            nodes_by_heading["h1"]["structure_node_id"],
        )
        self.assertEqual(nodes_by_heading["hu"]["node_kind"], "semantic_group")
        self.assertEqual(
            nodes_by_heading["hu"]["parent_node_id"],
            nodes_by_heading["h11"]["structure_node_id"],
        )
        self.assertIsNone(nodes_by_heading["hu"]["level"])
        self.assertEqual(nodes_by_heading["h1"]["eligibility"], "parent_expandable")
        self.assertEqual(nodes_by_heading["h11"]["eligibility"], "exhaustive_eligible")
        self.assertEqual(nodes_by_heading["hu"]["eligibility"], "parent_expandable")
        self.assertEqual(nodes_by_heading["hc"]["eligibility"], "unresolved")
        self.assertEqual(nodes_by_heading["h3"]["eligibility"], "parent_expandable")
        self.assertIn("start_page_number", nodes_by_heading["h1"])
        self.assertIn("end_page_order", nodes_by_heading["h1"])
        self.assertTrue(nodes_by_heading["h1"]["source_provenance_json"])

        units = {item["unit_id"]: item for item in annotation["unit_annotations"]}
        self.assertEqual(nodes_by_heading["h1"]["end_source_unit_id"], units["bu"]["source_unit_id"])
        self.assertEqual(
            units["hu"]["semantic_group_node_id"],
            nodes_by_heading["hu"]["structure_node_id"],
        )
        self.assertEqual(
            units["bu"]["semantic_group_node_id"],
            nodes_by_heading["hu"]["structure_node_id"],
        )
        self.assertEqual(units["bc"]["resolution_status"], "unresolved")
        self.assertEqual(
            units["bc"]["unresolved_reason"],
            "numbered_parent_prefix_conflict",
        )
        self.assertEqual(units["b3"]["resolution_status"], "resolved")
        self.assertIsNotNone(units["li1"]["list_group_node_id"])
        self.assertEqual(units["li1"]["list_group_node_id"], units["li2"]["list_group_node_id"])

    def test_annotation_hash_tamper_is_rejected(self):
        annotation = _annotation(_document_ir())
        annotation["unit_annotations"][0]["section_path_json"] = ["tampered"]
        with self.assertRaisesRegex(ValueError, "annotation_hash_mismatch"):
            validate_document_structure_annotation(annotation)

    def test_semantic_group_preserves_numbered_stack_for_next_sibling(self):
        ir = _document_ir()
        conflict_heading = next(block for block in ir["blocks"] if block["block_id"] == "hc")
        conflict_heading["text"] = "1.2 后续章节"
        conflict_heading["text_hash"] = sha256_uri(conflict_heading["text"])
        conflict_heading["block_hash"] = canonical_hash(
            [conflict_heading["block_id"], conflict_heading["text"]]
        )
        ir["ir_hash"] = canonical_hash(
            {
                "schema_version": ir["schema_version"],
                "blocks": ir["blocks"],
                "tables": ir["tables"],
                "rows": ir["table_rows"],
                "cells": ir["table_cells"],
            }
        )
        annotation = _annotation(ir)
        nodes = {
            node.get("heading_block_id"): node
            for node in annotation["structure_nodes"]
            if node.get("heading_block_id")
        }
        self.assertEqual(nodes["hu"]["node_kind"], "semantic_group")
        self.assertEqual(
            nodes["hc"]["parent_node_id"],
            nodes["h1"]["structure_node_id"],
        )
        self.assertNotEqual(nodes["hc"]["eligibility"], "unresolved")
        projection = _projection(ir, annotation)
        group_chunk = next(
            chunk for chunk in projection["chunks"] if chunk["source_ref"].get("block_id") == "bu"
        )
        parent = next(
            item
            for item in projection["semantic_parents"]
            if item["semantic_parent_id"] == group_chunk["semantic_parent_id"]
        )
        self.assertEqual(parent["structure_kind"], "semantic_group")

    def test_document_level_terminal_heading_is_flat_boundary(self):
        ir = _document_ir()
        ir["blocks"] = [
            _block("h1", 1, "1 总则", kind="section_heading", role="heading"),
            _block("h11", 2, "1.1 原则", kind="section_heading", role="heading"),
            _block("b11", 3, "原则正文。"),
            _block("hexpert", 4, "首席专家", kind="section_heading", role="heading"),
            _block("bexpert", 5, "专家名单。"),
            _block("hgroup", 6, "共识组(以姓氏拼音为序)", kind="section_heading", role="heading"),
            _block("bgroup", 7, "共识成员。"),
            _block("href", 8, "参考文献", kind="section_heading", role="heading"),
            _block("bref", 9, "[1] 示例文献。"),
        ]
        ir["tables"] = []
        ir["table_rows"] = []
        ir["table_cells"] = []
        ir["ir_hash"] = canonical_hash(
            {"schema_version": ir["schema_version"], "blocks": ir["blocks"]}
        )

        annotation = _annotation(ir)
        nodes = {
            node.get("heading_block_id"): node
            for node in annotation["structure_nodes"]
            if node.get("heading_block_id")
        }
        for block_id, label in (
            ("hexpert", "首席专家"),
            ("hgroup", "共识组(以姓氏拼音为序)"),
            ("href", "参考文献"),
        ):
            self.assertEqual(nodes[block_id]["node_kind"], "section")
            self.assertIsNone(nodes[block_id]["parent_node_id"])
            self.assertEqual(nodes[block_id]["path_json"], [label])
            self.assertEqual(nodes[block_id]["level"], 1)
        units = {item["unit_id"]: item for item in annotation["unit_annotations"]}
        self.assertEqual(units["bref"]["section_path_json"], ["参考文献"])

    def test_full_width_banner_is_detached_without_destroying_numbered_stack(self):
        ir = _document_ir()
        banner = _block(
            "hbanner",
            4,
            "English consensus title",
            kind="section_heading",
            role="heading",
        )
        banner.update(
            {
                "bbox": [100.0, 300.0, 740.0, 335.0],
                "bbox_space": "mineru_normalized_1000",
                "region_ordinal": None,
            }
        )
        ir["blocks"] = [
            _block("h1", 1, "1 概念", kind="section_heading", role="heading"),
            _block("h11", 2, "1.1 定义", kind="section_heading", role="heading"),
            _block("b11", 3, "定义正文。"),
            banner,
            _block("bbanner", 5, "English abstract."),
            _block("h12", 6, "1.2 诊断", kind="section_heading", role="heading"),
            _block("b12", 7, "诊断正文。"),
        ]
        ir["tables"] = []
        ir["table_rows"] = []
        ir["table_cells"] = []
        ir["ir_hash"] = canonical_hash(
            {"schema_version": ir["schema_version"], "blocks": ir["blocks"]}
        )

        annotation = _annotation(ir)
        nodes = {
            node.get("heading_block_id"): node
            for node in annotation["structure_nodes"]
            if node.get("heading_block_id")
        }
        self.assertEqual(nodes["hbanner"]["node_kind"], "section")
        self.assertIsNone(nodes["hbanner"]["parent_node_id"])
        self.assertEqual(nodes["hbanner"]["path_json"], ["English consensus title"])
        self.assertEqual(
            nodes["h12"]["parent_node_id"],
            nodes["h1"]["structure_node_id"],
        )
        self.assertNotEqual(nodes["h12"]["eligibility"], "unresolved")
        units = {item["unit_id"]: item for item in annotation["unit_annotations"]}
        self.assertEqual(
            units["bbanner"]["section_path_json"], ["English consensus title"]
        )

    def test_unnumbered_banner_before_numbered_root_is_flat(self):
        ir = _document_ir()
        ir["blocks"] = [
            _block("h3", 1, "三、旧部分", kind="section_heading", role="heading"),
            _block("b3", 2, "旧部分正文。"),
            _block("hbanner", 3, "新的部级标题", kind="section_heading", role="heading"),
            _block("hnew", 4, "一、新部分", kind="section_heading", role="heading"),
            _block("bnew", 5, "新部分正文。"),
        ]
        ir["tables"] = []
        ir["table_rows"] = []
        ir["table_cells"] = []
        ir["ir_hash"] = canonical_hash(
            {"schema_version": ir["schema_version"], "blocks": ir["blocks"]}
        )

        annotation = _annotation(ir)
        nodes = {
            node.get("heading_block_id"): node
            for node in annotation["structure_nodes"]
            if node.get("heading_block_id")
        }
        self.assertEqual(nodes["hbanner"]["node_kind"], "section")
        self.assertIsNone(nodes["hbanner"]["parent_node_id"])
        self.assertIsNone(nodes["hnew"]["parent_node_id"])
        self.assertNotIn(
            "新的部级标题", nodes["h3"].get("path_json") or []
        )

    def test_partial_source_fragment_revokes_exhaustive_eligibility(self):
        ir = _document_ir()
        body = next(block for block in ir["blocks"] if block["block_id"] == "b2")
        body["source_fragment_coverage_status"] = "partial"
        ir["ir_hash"] = canonical_hash(
            {
                "schema_version": ir["schema_version"],
                "blocks": ir["blocks"],
                "tables": ir["tables"],
                "rows": ir["table_rows"],
                "cells": ir["table_cells"],
            }
        )
        annotation = _annotation(ir)
        h11 = next(
            node
            for node in annotation["structure_nodes"]
            if node.get("heading_block_id") == "h11"
        )
        self.assertEqual(h11["eligibility"], "parent_expandable")
        self.assertIn("source_fragment_partial", h11["span_conflict_reasons"])
        b2 = next(
            item for item in annotation["unit_annotations"] if item["unit_id"] == "b2"
        )
        self.assertEqual(b2["resolution_status"], "resolved")
        self.assertEqual(b2["source_fragment_coverage_status"], "partial")

    def test_heading_only_numbered_span_is_not_exhaustive(self):
        ir = _document_ir()
        ir["blocks"] = [ir["blocks"][0], ir["blocks"][10]]
        ir["tables"] = []
        ir["table_rows"] = []
        ir["table_cells"] = []
        ir["ir_hash"] = canonical_hash(
            {
                "schema_version": ir["schema_version"],
                "blocks": ir["blocks"],
                "tables": [],
                "rows": [],
                "cells": [],
            }
        )

        annotation = _annotation(ir)

        self.assertEqual(
            [node["eligibility"] for node in annotation["structure_nodes"]],
            ["parent_expandable", "parent_expandable"],
        )

    def test_no_space_multilevel_numbering_preserves_sibling_hierarchy(self):
        self.assertEqual(_deterministic_heading("3.1共识意见")["numbering"], "3.1")
        self.assertEqual(_deterministic_heading("3.1共识意见")["level"], 2)
        self.assertEqual(_deterministic_heading("6.3.6共识意见")["numbering"], "6.3.6")
        self.assertEqual(_deterministic_heading("6.3.6共识意见")["level"], 3)
        self.assertIsNone(_deterministic_heading("2022年修订"))

        blocks = [
            _block("h3", 1, "3 流行病学", kind="section_heading", role="heading"),
            _block("h31", 2, "3.1共识意见", kind="section_heading", role="heading"),
            _block("b31", 3, "该节第一段正文。"),
            _block("h32", 4, "3.2共识意见", kind="section_heading", role="heading"),
            _block("b32", 5, "该节第二段正文。"),
            _block("h4", 6, "4 临床表现", kind="section_heading", role="heading"),
            _block("b4", 7, "第 4 章正文。"),
        ]
        ir = {
            "schema_version": "document_ir/v3",
            "parse_run_id": "prun-1",
            "source_title": "无空格编号指南",
            "parser_backend": "fixture-parser",
            "blocks": blocks,
            "tables": [],
            "table_rows": [],
            "table_cells": [],
            "figures": [],
        }
        ir["ir_hash"] = canonical_hash(
            {"schema_version": ir["schema_version"], "blocks": blocks}
        )

        annotation = _annotation(ir)
        by_heading = {
            node["heading_block_id"]: node
            for node in annotation["structure_nodes"]
            if node["node_kind"] == "section"
        }
        self.assertEqual(by_heading["h31"]["level"], 2)
        self.assertEqual(by_heading["h32"]["level"], 2)
        self.assertEqual(
            by_heading["h31"]["parent_node_id"],
            by_heading["h3"]["structure_node_id"],
        )
        self.assertEqual(
            by_heading["h32"]["parent_node_id"],
            by_heading["h3"]["structure_node_id"],
        )
        self.assertNotEqual(
            by_heading["h32"]["parent_node_id"],
            by_heading["h31"]["structure_node_id"],
        )
        units = {item["unit_id"]: item for item in annotation["unit_annotations"]}
        self.assertEqual(
            by_heading["h31"]["end_source_unit_id"],
            units["b31"]["source_unit_id"],
        )

    def test_source_heading_decimal_spacing_preserves_numbered_parent(self):
        self.assertEqual(
            _deterministic_heading("4 . 2 胃食管反流病")["numbering"],
            "4.2",
        )

        parent = _block(
            "h42",
            2,
            "4.2 胃食管反流病",
            kind="section_heading",
            role="heading",
        )
        parent["source_heading_label"] = "4 . 2"
        blocks = [
            _block("h4", 1, "4 治疗原则", kind="section_heading", role="heading"),
            parent,
            _block("h421", 3, "4.2.1 治疗原则", kind="section_heading", role="heading"),
            _block("b421", 4, "该节正文。"),
            _block("h43", 5, "4.3 幽门螺杆菌根除", kind="section_heading", role="heading"),
        ]
        ir = {
            "schema_version": "document_ir/v3",
            "parse_run_id": "prun-1",
            "source_title": "小数点空格指南",
            "parser_backend": "fixture-parser",
            "blocks": blocks,
            "tables": [],
            "table_rows": [],
            "table_cells": [],
            "figures": [],
        }
        ir["ir_hash"] = canonical_hash(
            {"schema_version": ir["schema_version"], "blocks": blocks}
        )

        annotation = _annotation(ir)
        nodes = {
            node["heading_block_id"]: node
            for node in annotation["structure_nodes"]
            if node["node_kind"] == "section"
        }
        self.assertEqual(nodes["h42"]["numbering"], "4.2")
        self.assertEqual(
            nodes["h421"]["parent_node_id"],
            nodes["h42"]["structure_node_id"],
        )
        self.assertEqual(
            nodes["h43"]["parent_node_id"],
            nodes["h4"]["structure_node_id"],
        )
        self.assertNotEqual(
            nodes["h43"]["parent_node_id"],
            nodes["h42"]["structure_node_id"],
        )

    def test_short_numbered_block_wins_over_visually_truncated_source_label(self):
        text = (
            "5.7 共识意见：LPRD 和 GERD 是两种独立的疾病，可独立存在也可同时存在。"
            "LPRD 不是 GERD 的严重状态。[证据等级：高质量；推荐级别：弱推荐]"
        )

        heading = _deterministic_heading(
            text,
            source_heading_label="5.7 共识意见：LPRD 和",
            source_heading_label_kind="first_visual_line",
        )

        self.assertIsNotNone(heading)
        self.assertEqual(heading["numbering"], "5.7")
        self.assertEqual(heading["label"], text)

    def test_em_separator_heading_span_wins_over_short_body_block(self):
        text = (
            "1.2.1 儿童患者质子泵抑制剂的应用 儿童处于生长发育阶段，"
            "肝脏、肾脏的发育尚不完全。"
        )

        heading = _deterministic_heading(
            text,
            source_heading_label="1.2.1 儿童患者质子泵抑制剂的应用",
            source_heading_label_kind="em_separator",
        )

        self.assertIsNotNone(heading)
        self.assertEqual(heading["numbering"], "1.2.1")
        self.assertEqual(
            heading["label"],
            "1.2.1 儿童患者质子泵抑制剂的应用",
        )

    def test_source_heading_label_preserves_long_numbered_heading(self):
        long_body = "正文" * 120
        block = _block(
            "h113",
            1,
            "1.1.3 特殊情况下的药物合理使用 " + long_body,
            kind="text_segment",
            role="body",
        )
        block["source_heading_label"] = "1.1.3 特殊情况下的药物合理使用"
        ir = {
            "schema_version": "document_ir/v3",
            "parse_run_id": "prun-1",
            "source_title": "长标题与正文同块",
            "parser_backend": "fixture-parser",
            "blocks": [
                _block("h1", 0, "1 总则", kind="section_heading", role="heading"),
                _block("h11", 1, "1.1 用药原则", kind="section_heading", role="heading"),
                {**block, "page_order_index": 2, "order_index": 2},
            ],
            "tables": [],
            "table_rows": [],
            "table_cells": [],
            "figures": [],
        }
        ir["ir_hash"] = canonical_hash(
            {"schema_version": ir["schema_version"], "blocks": ir["blocks"]}
        )

        annotation = _annotation(ir)
        node = next(
            item
            for item in annotation["structure_nodes"]
            if item.get("heading_block_id") == "h113"
        )
        self.assertEqual(node["label"], "1.1.3 特殊情况下的药物合理使用")
        self.assertEqual(node["eligibility"], "parent_expandable")
        unit = next(
            item for item in annotation["unit_annotations"] if item["unit_id"] == "h113"
        )
        self.assertEqual(unit["resolution_status"], "resolved")

    def test_explicit_table_reference_owns_section_but_keeps_table_parent(self):
        ir = _document_ir()
        body = next(block for block in ir["blocks"] if block["block_id"] == "b2")
        body["text"] += " 详见表1-1。"
        body["text_hash"] = sha256_uri(body["text"])
        body["block_hash"] = canonical_hash([body["block_id"], body["text"]])
        ir["tables"][0]["caption"] = ["表1-1 适应症"]
        ir["ir_hash"] = canonical_hash(
            {
                "schema_version": ir["schema_version"],
                "blocks": ir["blocks"],
                "tables": ir["tables"],
                "rows": ir["table_rows"],
                "cells": ir["table_cells"],
            }
        )

        annotation = _annotation(ir)
        units = {
            (item["unit_kind"], item["unit_id"]): item
            for item in annotation["unit_annotations"]
        }
        table_unit = units[("table", "t1")]
        body_unit = units[("block", "b2")]
        self.assertEqual(table_unit["resolution_status"], "resolved")
        self.assertEqual(table_unit["section_node_id"], body_unit["section_node_id"])
        self.assertEqual(
            table_unit["structure_source_kind"],
            "deterministic_table_reference/v1",
        )

        projection = _projection(ir, annotation)
        table_chunks = [
            chunk
            for chunk in projection["chunks"]
            if str((chunk.get("source_ref") or {}).get("table_id") or "") == "t1"
        ]
        self.assertTrue(table_chunks)
        self.assertTrue(all(chunk["semantic_parent_id"] for chunk in table_chunks))
        parent_ids = {chunk["semantic_parent_id"] for chunk in table_chunks}
        self.assertTrue(
            all(
                parent["structure_kind"] == "table"
                for parent in projection["semantic_parents"]
                if parent["semantic_parent_id"] in parent_ids
            )
        )
        body_chunk = next(
            chunk
            for chunk in projection["chunks"]
            if str((chunk.get("source_ref") or {}).get("block_id") or "") == "b2"
        )
        self.assertNotIn(body_chunk["semantic_parent_id"], parent_ids)

    def test_multicolumn_order_conflict_and_unproven_tail_fail_closed(self):
        def mineru_block(
            block_id: str,
            order: int,
            text: str,
            *,
            kind: str,
            status: str = "verified",
            reason: str | None = None,
        ) -> dict:
            bbox = [
                100.0,
                float(100 + order * 30),
                480.0,
                float(125 + order * 30),
            ]
            receipt = {
                "contract_version": "pdf_bbox_text_alignment/v1",
                "status": status,
                "reason": reason,
                "page_no": 9,
                "bbox": bbox,
                "bbox_space": "mineru_normalized_1000",
                "source_file_sha256": "pdf-sha",
                "parser_text_hash": sha256_uri(text),
                "source_page_text_hash": "sha256:page-9",
                "source_bbox_text_hash": "sha256:bbox",
                "normalized_similarity": 1.0 if status == "verified" else 0.82,
                "normalized_length_ratio": 1.0 if status == "verified" else 1.44,
                "verifier_engine": "pymupdf/test",
            }
            block = _block(
                block_id,
                order,
                text,
                kind=kind,
                role="heading" if kind == "section_heading" else "body",
            )
            block.update(
                {
                    "page_no": 9,
                    "bbox": bbox,
                    "bbox_space": "mineru_normalized_1000",
                    "source_ref": {
                        "source_type": "mineru_document_block",
                        "page_no": 9,
                        "bbox": bbox,
                        "source_boundary_receipt": receipt,
                    },
                    "source_boundary_status": status,
                    "source_boundary_reason": reason,
                    "source_boundary_receipt": receipt,
                }
            )
            return block

        blocks = [
            mineru_block("h6", 1, "6 Treatment", kind="section_heading"),
            mineru_block("h61", 2, "6.1 Consensus", kind="section_heading"),
            # Parser order put the left-column 5.7 after right-column 6.1.
            mineru_block("h57", 3, "5.7 Consensus", kind="section_heading"),
            mineru_block(
                "polluted",
                4,
                "5.7 body Figure 1 next-page tail",
                kind="text_segment",
                status="unresolved",
                reason="source_pdf_bbox_text_mismatch",
            ),
        ]
        ir = {
            "schema_version": "document_ir/v3",
            "parse_run_id": "prun-1",
            "source_title": "two-column fixture",
            "source_file_sha256": "pdf-sha",
            "parser_backend": "glm-ocr",
            "blocks": blocks,
            "tables": [],
            "table_rows": [],
            "table_cells": [],
            "figures": [],
        }
        ir["ir_hash"] = canonical_hash(
            {"schema_version": ir["schema_version"], "blocks": blocks}
        )

        annotation = _annotation(ir)
        nodes = {
            node["heading_block_id"]: node
            for node in annotation["structure_nodes"]
            if node["node_kind"] == "section"
        }
        units = {
            item["unit_id"]: item for item in annotation["unit_annotations"]
        }
        self.assertIsNone(nodes["h57"]["parent_node_id"])
        self.assertEqual(
            nodes["h57"]["conflict_reason"],
            "numbered_parent_prefix_conflict",
        )
        self.assertNotEqual(nodes["h6"]["eligibility"], "exhaustive_eligible")
        self.assertEqual(units["polluted"]["resolution_status"], "unresolved")

        projection = _projection(ir, annotation)
        self.assertFalse(
            any(
                "next-page tail" in chunk["evidence_text"]
                for chunk in projection["chunks"]
            )
        )
        excluded = {
            item["unit_id"]: item for item in projection["excluded_units"]
        }
        self.assertEqual(
            excluded["polluted"]["reason"],
            "source_boundary_unresolved:source_pdf_bbox_text_mismatch",
        )
        validate_document_retrieval_projection_v3(
            projection,
            document_ir=ir,
            structure_annotation=annotation,
        )
        verified_chunk = next(
            chunk
            for chunk in projection["chunks"]
            if chunk["source_ref"]["block_id"] == "h6"
        )
        self.assertEqual(verified_chunk["page_no"], 9)
        self.assertEqual(
            verified_chunk["source_ref"]["source_boundary_receipt"]["page_no"],
            9,
        )

        forged_ir = copy.deepcopy(ir)
        forged_block = next(
            block for block in forged_ir["blocks"] if block["block_id"] == "h6"
        )
        forged_block["source_boundary_receipt"]["page_no"] = 10
        with self.assertRaisesRegex(
            ValueError,
            "projection_source_boundary_receipt_mismatch",
        ):
            validate_document_retrieval_projection_v3(
                projection,
                document_ir=forged_ir,
                structure_annotation=annotation,
            )


class DocumentProjectionV3BuilderTests(unittest.TestCase):
    def test_ocr_accepted_body_is_projected_but_unresolved_body_is_not(self):
        ir = _document_ir()
        target = next(block for block in ir["blocks"] if block["block_id"] == "b2")
        bbox = [80.0, 80.0, 700.0, 140.0]
        receipt = {
            "contract_version": "ocr_accepted_unmappable_text_layer/v1",
            "status": "ocr_accepted", "reason": "text_layer_unmappable",
            "page_no": 1, "bbox": bbox, "source_file_sha256": "pdf-sha",
            "parser_text_hash": sha256_uri(target["text"]),
            "source_fragment_coverage_status": "complete", "verifier_engine": None,
        }
        target["bbox"] = bbox
        target["source_ref"] = {"source_type": "mineru_document_block", "page_no": 1,
                                "bbox": bbox, "source_boundary_receipt": receipt}
        target["source_boundary_status"] = "ocr_accepted"
        target["source_boundary_reason"] = "text_layer_unmappable"
        target["source_boundary_receipt"] = receipt
        ir["source_file_sha256"] = "pdf-sha"
        ir["ir_hash"] = canonical_hash(ir)
        annotation = _annotation(ir)
        admitted = _projection(ir, annotation)
        validate_document_retrieval_projection_v3(
            admitted, document_ir=ir, structure_annotation=annotation,
        )
        forged = copy.deepcopy(ir)
        forged_target = next(block for block in forged["blocks"] if block["block_id"] == "b2")
        forged_target["source_boundary_receipt"]["source_file_sha256"] = "wrong-source"
        forged_target["source_ref"]["source_boundary_receipt"]["source_file_sha256"] = "wrong-source"
        with self.assertRaises(ProjectionV3Error):
            validate_document_retrieval_projection_v3(
                admitted, document_ir=forged, structure_annotation=annotation,
            )
        self.assertIn("奥美拉唑", str(admitted["chunks"]))
        self.assertFalse(any(
            unit.get("unit_id") == "b2" and unit.get("eligibility") == "unresolved"
            for unit in annotation.get("unit_annotations") or []
        ))
        target["source_boundary_status"] = "unresolved"
        ir["ir_hash"] = canonical_hash(ir)
        rejected = _projection(ir, _annotation(ir))
        self.assertNotIn("奥美拉唑", str(rejected["chunks"]))

    def test_degraded_projection_excludes_whole_page_and_table_without_context_leak(self):
        ir = _document_ir()
        for cell in ir["table_cells"]:
            cell["page_no"] = 2
            cell["text"] = "EXCLUDED_TABLE_BETA"
        ir["tables"][0]["page_no"] = 2
        ir["tables"][0]["page_numbers"] = [1, 2]
        ir["table_rows"][0]["page_no"] = 2
        excluded_block = next(item for item in ir["blocks"] if item["block_id"] == "b2")
        excluded_block["page_no"] = 2
        excluded_block["text"] = "EXCLUDED_TABLE_BETA"
        excluded_block["text_hash"] = sha256_uri(excluded_block["text"])
        ir["ir_hash"] = canonical_hash(ir)
        annotation = _annotation(ir)
        normal = _projection(ir, annotation)
        receipt = build_table_page_safety_receipt(
            excluded_page_numbers=[2],
            checked_page_numbers=[2],
            checked_cell_count=2,
            minimum_similarity=0.1,
            threshold=0.9,
        )
        degraded = build_document_retrieval_projection_v3(
            ir,
            annotation,
            source_document_id="doc-1",
            parse_run_id="prun-1",
            projection_id="drp-fixed",
            embedding_identity={"model": "embed-local", "revision": "sha256:revision", "dimension": 1024},
            child_max_tokens=24,
            token_overlap=4,
            parent_max_tokens=96,
            table_page_safety=receipt,
        )

        self.assertNotEqual(normal["projection_identity_hash"], degraded["projection_identity_hash"])
        self.assertNotEqual(normal["projection_hash"], degraded["projection_hash"])
        self.assertFalse(any("EXCLUDED_TABLE_BETA" in item["evidence_text"] for item in degraded["chunks"]))
        self.assertFalse(any((item.get("source_ref") or {}).get("table_id") == "t1" for item in degraded["chunks"]))
        self.assertTrue(all(not item["search_context"] for item in degraded["chunks"]))
        self.assertTrue(all(item["semantic_parent_id"] is None for item in degraded["chunks"]))
        self.assertEqual(degraded["stats"]["table_page_safety"], receipt)
        validate_document_retrieval_projection_v3(
            degraded,
            document_ir=ir,
            structure_annotation=annotation,
        )

    def test_degraded_projection_retains_safe_table_without_context_leak(self):
        ir = _document_ir()
        for cell in ir["table_cells"]:
            cell["page_no"] = 1
        annotation = _annotation(ir)
        receipt = build_table_page_safety_receipt(
            excluded_page_numbers=[2],
            checked_page_numbers=[2],
            checked_cell_count=1,
            minimum_similarity=0.1,
            threshold=0.9,
        )

        degraded = build_document_retrieval_projection_v3(
            ir,
            annotation,
            source_document_id="doc-1",
            parse_run_id="prun-1",
            projection_id="drp-retained-safe-table",
            embedding_identity={
                "model": "embed-local",
                "revision": "sha256:revision",
                "dimension": 1024,
            },
            child_max_tokens=24,
            token_overlap=4,
            parent_max_tokens=96,
            table_page_safety=receipt,
        )

        table_chunks = [
            chunk
            for chunk in degraded["chunks"]
            if str(chunk.get("chunk_kind") or "").startswith("table_")
        ]
        self.assertTrue(table_chunks)
        self.assertTrue(all(not chunk["search_context"] for chunk in table_chunks))
        self.assertTrue(all(chunk["semantic_parent_id"] is None for chunk in table_chunks))
        self.assertTrue(all(chunk["resolution_status"] == "unresolved" for chunk in table_chunks))
        validate_document_retrieval_projection_v3(
            degraded,
            document_ir=ir,
            structure_annotation=annotation,
        )

    def test_degraded_projection_may_be_empty_when_every_authoritative_page_is_excluded(self):
        ir = _document_ir()
        excluded_pages = sorted(
            {
                int(item["page_no"])
                for item in [*(ir.get("blocks") or []), *(ir.get("tables") or [])]
                if isinstance(item, dict) and isinstance(item.get("page_no"), int)
            }
        )
        receipt = build_table_page_safety_receipt(
            excluded_page_numbers=excluded_pages,
            checked_page_numbers=excluded_pages,
            checked_cell_count=0,
            minimum_similarity=None,
            threshold=0.9,
        )
        annotation = _annotation(ir)
        projection = build_document_retrieval_projection_v3(
            ir,
            annotation,
            source_document_id="doc-1",
            parse_run_id="prun-1",
            projection_id="drp-empty-degraded",
            embedding_identity={
                "model": "embed-local",
                "revision": "sha256:revision",
                "dimension": 1024,
            },
            child_max_tokens=24,
            token_overlap=4,
            parent_max_tokens=96,
            table_page_safety=receipt,
        )

        self.assertEqual(projection["chunks"], [])
        self.assertEqual(projection["stats"]["chunk_count"], 0)
        self.assertEqual(projection["stats"]["table_page_safety"], receipt)
        validate_document_retrieval_projection_v3(
            projection,
            document_ir=ir,
            structure_annotation=annotation,
        )

    def test_untrusted_four_and_five_column_table_rows_remain_page_local_and_searchable(self):
        ir = _document_ir()
        tables = []
        rows = []
        cells = []
        for table_id, page_no, values in (
            ("t4", 8, ["7", "抗微生物药", "阿莫西林克拉维酸钾", "片剂：4∶1、7∶1"]),
            ("t5", 76, ["1", "清热剂", "牛黄解毒丸", "每丸重3克", "口服"]),
        ):
            cell_ids = []
            for column_index, value in enumerate(values, start=1):
                cell_id = f"{table_id}-c{column_index}"
                cell_ids.append(cell_id)
                cells.append(
                    {
                        "cell_id": cell_id,
                        "table_id": table_id,
                        "row_index": 1,
                        "column_index": column_index,
                        "text": value,
                        "header_path_json": [],
                    }
                )
            tables.append(
                {
                    "table_id": table_id,
                    "page_no": page_no,
                    "page_numbers": [page_no],
                    "page_order_index": 1,
                    "caption": [],
                    "footnote": [],
                    "row_count": 1,
                    "column_count": len(values),
                    "structure_status": "needs_human_review",
                    "matrix_status": "untrusted",
                    "bbox": [0, 0, 10, 10],
                }
            )
            rows.append(
                {
                    "row_id": f"{table_id}-r1",
                    "table_id": table_id,
                    "row_index": 1,
                    "page_no": page_no,
                    "page_order_index": 1,
                    "cell_ids": cell_ids,
                }
            )
        ir.update({"tables": tables, "table_rows": rows, "table_cells": cells})
        ir["ir_hash"] = canonical_hash(ir)

        annotation = _annotation(ir)
        projection = _projection(ir, annotation)
        row_chunks = [
            chunk for chunk in projection["chunks"] if chunk["chunk_kind"] == "table_row"
        ]

        self.assertEqual(
            {chunk["source_ref"]["table_id"] for chunk in row_chunks},
            {"t4", "t5"},
        )
        self.assertEqual(
            {chunk["source_ref"]["page_no"] for chunk in row_chunks},
            {8, 76},
        )
        self.assertTrue(any("阿莫西林克拉维酸钾" in chunk["evidence_text"] for chunk in row_chunks))
        self.assertTrue(any("牛黄解毒丸" in chunk["evidence_text"] for chunk in row_chunks))
        self.assertTrue(
            all("表格结构状态：needs_human_review" in chunk["search_text"] for chunk in row_chunks)
        )
        self.assertEqual(
            len({chunk["chunk_id"] for chunk in projection["chunks"]}),
            len(projection["chunks"]),
        )
        self.assertFalse(
            any(item.get("unit_kind") == "table" for item in projection["excluded_units"])
        )

    def test_accepted_figure_edges_embed_natural_language_and_replay_exact_evidence(self):
        ir = _document_ir()
        figure = {
            "figure_id": "fig-1",
            "page_no": 1,
            "page_order_index": 14,
            "bbox": [100, 100, 900, 900],
            "asset_hash": "sha256:asset",
            "graph_extraction_status": "structured",
            "graph_review_status": "accepted",
            "graph_hash": "",
        }
        nodes = [
            {"figure_id": "fig-1", "node_id": "n1", "node_kind": "start", "text": "检验值异常"},
            {"figure_id": "fig-1", "node_id": "n2", "node_kind": "terminal", "text": "调整治疗"},
        ]
        edges = [
            {"figure_id": "fig-1", "edge_id": "e1", "from_node_id": "n1", "to_node_id": "n2", "condition_label": "存在禁忌"},
        ]
        figure["graph_hash"] = validate_figure_graph(figure, nodes, edges)["graph_hash"]
        figure["structure_review"] = {
            "review_id": "repair-1",
            "graph_hash": figure["graph_hash"],
            "decision": "accepted",
            "reviewer_user_id": "admin-1",
        }
        figure["structure_mermaid"] = render_figure_mermaid(figure, nodes, edges)
        figure["structure_mermaid_hash"] = sha256_uri(figure["structure_mermaid"])
        ir.update({"figures": [figure], "figure_nodes": nodes, "figure_edges": edges})
        ir["ir_hash"] = canonical_hash(ir)
        annotation = _annotation(ir)
        projection = _projection(ir, annotation)
        edge_chunk = next(
            chunk
            for chunk in projection["chunks"]
            if (chunk.get("source_ref") or {}).get("unit_kind") == "figure_edge"
        )
        self.assertEqual(
            "流程连线：检验值异常 -> [存在禁忌] -> 调整治疗",
            edge_chunk["evidence_text"],
        )
        self.assertIn(
            "流程图路径：从“检验值异常”在“存在禁忌”条件下进入“调整治疗”。",
            edge_chunk["search_context"],
        )
        self.assertEqual("mermaid", edge_chunk["source_ref"]["paired_structure_kind"])
        self.assertEqual(figure["structure_mermaid_hash"], edge_chunk["source_ref"]["paired_structure_hash"])
        validate_document_retrieval_projection_v3(
            projection,
            document_ir=ir,
            structure_annotation=annotation,
        )

    def test_tokenizer_offsets_and_oversized_sentence_windows_are_exact(self):
        text = "Aβ 质子泵20mg。"
        tokens = deterministic_unicode_token_spans(text)
        self.assertEqual(
            [text[token["char_start"] : token["char_end"]] for token in tokens],
            [token["text"] for token in tokens],
        )
        self.assertIn("20mg", [token["text"] for token in tokens])
        analyzed = lexical_analyze_unicode_v1(text)
        self.assertEqual(analyzed["version"], "cjk_lexical_analyzer/v1")
        self.assertEqual(analyze_search_text(text), analyzed["text"])
        self.assertEqual(DETERMINISTIC_UNICODE_TOKENIZER_VERSION, "unicode_tokenizer/v1")
        self.assertEqual(LEXICAL_ANALYZER_VERSION, "cjk_lexical_analyzer/v1")
        self.assertEqual(DEFAULT_V3_CHILD_MAX_TOKENS, 384)
        self.assertEqual(DEFAULT_V3_TOKEN_OVERLAP, 48)
        self.assertEqual(DEFAULT_V3_PARENT_MAX_TOKENS, 1800)

        oversized = "甲乙丙丁戊己庚辛壬癸。"
        windows = source_unit_token_windows(oversized, max_tokens=5, overlap_tokens=2)
        self.assertGreater(len(windows), 1)
        self.assertTrue(all(window["split_kind"] == "oversized_sentence_token_window" for window in windows))
        for window in windows:
            self.assertEqual(
                window["text"],
                oversized[window["char_start"] : window["char_end"]],
            )

    def test_embedding_identity_is_complete_or_build_fails_closed(self):
        ir = _document_ir()
        annotation = _annotation(ir)
        for identity, code in (
            ({"revision": "r", "dimension": 3}, "embedding_identity_incomplete"),
            ({"model": "m", "dimension": 3}, "embedding_identity_incomplete"),
            ({"model": "m", "revision": "r"}, "embedding_identity_incomplete"),
        ):
            with self.subTest(code=code), self.assertRaisesRegex(ProjectionV3Error, code):
                build_document_retrieval_projection_v3(
                    ir,
                    annotation,
                    source_document_id="doc-1",
                    parse_run_id="prun-1",
                    projection_id="drp-fixed",
                    embedding_identity=identity,
                )

    def test_dual_text_table_parent_unresolved_and_determinism(self):
        ir = _document_ir()
        annotation = _annotation(ir)
        projection = _projection(ir, annotation)
        replay = _projection(copy.deepcopy(ir), copy.deepcopy(annotation))
        self.assertEqual(projection, replay)
        identity = ingest_contract.retrieval_projection_identity_hash(
            document_ir_hash=ir["ir_hash"], annotation_hash=annotation["annotation_hash"],
            embedding_model="embed-local", embedding_revision="sha256:revision",
            embedding_dimension=1024, child_max_tokens=24, token_overlap=4, parent_max_tokens=96,
        )
        for key, value in (
            ("body_source_policy", "position_bound_body/v1"),
            ("reading_group_policy", "verified-cross-page-reading/v1"),
            ("table_continuation_policy", TABLE_CONTINUATION_POLICY),
        ):
            identity = canonical_hash({"base_projection_identity_hash": identity, key: value})
        self.assertEqual(projection["projection_identity_hash"], identity)
        validate_document_retrieval_projection_v3(
            projection,
            document_ir=ir,
            structure_annotation=annotation,
        )

        body = next(chunk for chunk in projection["chunks"] if "奥美拉唑" in chunk["evidence_text"])
        self.assertEqual(body["retrieval_tier"], "canonical")
        self.assertIn("章节：1 总则 > 1.1 适应症", body["search_text"])
        self.assertNotIn("章节：", body["evidence_text"])
        self.assertEqual(rebuild_v3_evidence_text(ir, body), body["evidence_text"])
        self.assertIsNotNone(body["semantic_parent_id"])

        table_row = next(chunk for chunk in projection["chunks"] if chunk["chunk_kind"] == "table_row")
        self.assertIn("表格结构状态：structured", table_row["search_text"])
        self.assertIn("在“适应症”中，对于“药物”，“适应症”为“反流性食管炎”", table_row["search_text"])
        self.assertNotIn("表格结构状态", table_row["evidence_text"])
        self.assertNotIn("<table", table_row["search_text"])
        self.assertEqual(table_row["source_ref"]["retrieval_representation"], "natural_language_linearization")
        self.assertEqual(rebuild_v3_evidence_text(ir, table_row), table_row["evidence_text"])
        self.assertTrue(table_row["evidence_segments"])
        table_kinds = [
            chunk["chunk_kind"]
            for chunk in projection["chunks"]
            if str(chunk["paragraph_id"]).startswith("table:t1:")
        ]
        self.assertEqual(
            list(dict.fromkeys(table_kinds)),
            ["table_caption", "table_row", "table_footnote"],
        )

        unresolved = next(chunk for chunk in projection["chunks"] if "冲突范围正文" in chunk["evidence_text"])
        self.assertEqual(unresolved["resolution_status"], "unresolved")
        self.assertIsNone(unresolved["semantic_parent_id"])
        self.assertEqual(unresolved["search_text"], unresolved["evidence_text"])

        payload = retrieval_payload_v3(body, projection_write_token="pwt-1", is_searchable=False)
        self.assertEqual(payload["retrieval_tier"], "canonical")
        self.assertEqual(payload["text"], body["evidence_text"])
        self.assertNotIn("semantic_parents", payload)
        self.assertFalse(payload["is_searchable"])
        missing_tier = dict(body)
        missing_tier.pop("retrieval_tier")
        with self.assertRaises(KeyError):
            retrieval_payload_v3(
                missing_tier,
                projection_write_token="pwt-1",
                is_searchable=False,
            )

    def test_projection_hash_and_evidence_replay_detect_tamper(self):
        ir = _document_ir()
        projection = _projection(ir, _annotation(ir))
        tampered = copy.deepcopy(projection)
        tampered["chunks"][0]["search_text"] += " injected"
        with self.assertRaisesRegex(ProjectionV3Error, "projection_search_hash_mismatch"):
            validate_document_retrieval_projection_v3(tampered)

        source_tampered = copy.deepcopy(ir)
        source_tampered["blocks"][1]["text"] = "changed"
        with self.assertRaisesRegex(ProjectionV3Error, "projection_evidence_replay_mismatch"):
            validate_document_retrieval_projection_v3(projection, document_ir=source_tampered)

    def test_v2_api_and_table_text_remain_compatible(self):
        ir = _document_ir()
        v2 = build_document_retrieval_projection(
            ir,
            source_document_id="doc-1",
            parse_run_id="prun-1",
        )
        self.assertEqual(v2["schema_version"], "document_retrieval_projection/v2")
        row = next(chunk for chunk in v2["chunks"] if chunk["chunk_kind"] == "table_row")
        self.assertIn("表格结构状态：structured", row["text"])
        self.assertNotIn("search_text", row)


class DocumentVNextArtifactRepositoryTests(unittest.TestCase):
    def test_cached_projection_artifact_revalidates_changed_files_and_ir(self):
        ir = _document_ir()
        projection = _projection(ir, _annotation(ir))
        with tempfile.TemporaryDirectory() as raw:
            saved = persist_retrieval_projection(
                projection, projection_write_token="cache-test", storage_root=Path(raw))
            projection_path = Path(saved["record"]["artifact_path"])
            paths = {"generation_dir": str(projection_path.parent)}
            with projection_repo.reuse_verified_projection_artifacts(), patch.object(
                projection_repo, "validate_document_retrieval_projection_v3",
                wraps=validate_document_retrieval_projection_v3,
            ) as validate:
                loaded = verify_retrieval_projection_artifact(paths, document_ir=ir)
                loaded["chunks"].clear()
                self.assertEqual(verify_retrieval_projection_artifact(paths, document_ir=ir), projection)
                self.assertEqual(validate.call_count, 1)
                with self.assertRaisesRegex(RetrievalProjectionRepositoryError, "record_artifact_mismatch"):
                    projection_repo.load_retrieval_projection(
                        {"artifact_path": str(projection_path), "projection_hash": "changed"}, document_ir=ir)
                self.assertEqual(validate.call_count, 1)
                with self.assertRaisesRegex(RetrievalProjectionRepositoryError, "projection_document_ir_hash_mismatch"):
                    verify_retrieval_projection_artifact(paths, document_ir={**ir, "ir_hash": "changed"})
                self.assertEqual(validate.call_count, 2)

                stamp = projection_path.stat()
                os.utime(projection_path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000_000))
                self.assertEqual(verify_retrieval_projection_artifact(paths, document_ir=ir), projection)
                self.assertEqual(validate.call_count, 3)

                stamp = projection_path.stat()
                original = projection_path.read_bytes()
                tampered = original.replace(b'"projection_hash": "sha256:', b'"projection_hash": "shb256:', 1)
                self.assertNotEqual(original, tampered)
                self.assertEqual(len(original), len(tampered))
                projection_path.write_bytes(tampered)
                os.utime(projection_path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                with self.assertRaisesRegex(RetrievalProjectionRepositoryError, "artifact_hash_mismatch"):
                    verify_retrieval_projection_artifact(paths, document_ir=ir)
                projection_path.write_bytes(tampered + b" ")
                with self.assertRaisesRegex(RetrievalProjectionRepositoryError, "artifact_hash_mismatch"):
                    verify_retrieval_projection_artifact(paths, document_ir=ir)

    def test_annotation_and_projection_artifacts_replay_and_detect_tamper(self):
        ir = _document_ir()
        annotation = _annotation(ir)
        projection = _projection(ir, annotation)
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            annotation_saved = persist_structure_annotation(
                annotation,
                projection_write_token="pwt-1",
                storage_root=root / "annotations",
            )
            annotation_replayed = persist_structure_annotation(
                annotation,
                projection_write_token="pwt-1",
                storage_root=root / "annotations",
            )
            self.assertEqual(annotation_saved["artifact_paths"], annotation_replayed["artifact_paths"])
            self.assertEqual(
                annotation_saved["record"]["schema_version"],
                "document_structure_annotation/v2",
            )
            self.assertEqual(
                verify_structure_annotation_artifact(
                    annotation_saved["artifact_paths"], document_ir=ir
                ),
                annotation,
            )
            projection_saved = persist_retrieval_projection(
                projection,
                projection_write_token="pwt-1",
                storage_root=root / "projections",
            )
            projection_replayed = persist_retrieval_projection(
                projection,
                projection_write_token="pwt-1",
                storage_root=root / "projections",
            )
            self.assertEqual(projection_saved["artifact_paths"], projection_replayed["artifact_paths"])
            self.assertEqual(projection_saved["record"]["write_token"], "pwt-1")
            self.assertEqual(
                verify_retrieval_projection_artifact(
                    projection_saved["artifact_paths"],
                    document_ir=ir,
                    structure_annotation=annotation,
                ),
                projection,
            )

            annotation_path = Path(annotation_saved["artifact_paths"]["files"][ANNOTATION_FILE])
            value = json.loads(annotation_path.read_text(encoding="utf-8"))
            value["metrics"]["resolved_unit_count"] += 1
            annotation_path.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaisesRegex(StructureAnnotationRepositoryError, "artifact_hash_mismatch"):
                verify_structure_annotation_artifact(annotation_saved["artifact_paths"])

            projection_path = Path(projection_saved["artifact_paths"]["files"][PROJECTION_FILE])
            value = json.loads(projection_path.read_text(encoding="utf-8"))
            value["chunks"][0]["evidence_text"] = "tampered"
            projection_path.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaisesRegex(RetrievalProjectionRepositoryError, "artifact_hash_mismatch"):
                verify_retrieval_projection_artifact(projection_saved["artifact_paths"])

    def test_verified_identity_with_different_hash_is_nondeterministic(self):
        ir = _document_ir()
        annotation = _annotation(ir)
        projection = _projection(ir, annotation)
        with tempfile.TemporaryDirectory() as raw:
            with self.assertRaisesRegex(StructureAnnotationRepositoryError, "annotation_nondeterministic"):
                persist_structure_annotation(
                    annotation,
                    projection_write_token="pwt-1",
                    storage_root=Path(raw) / "annotations",
                    find_by_identity=lambda _run, _identity: {
                        "status": "verified",
                        "annotation_hash": "sha256:different",
                    },
                )
            with self.assertRaisesRegex(RetrievalProjectionRepositoryError, "projection_nondeterministic"):
                persist_retrieval_projection(
                    projection,
                    projection_write_token="pwt-1",
                    storage_root=Path(raw) / "projections",
                    find_by_identity=lambda _doc, _run, _identity: {
                        "status": "verified",
                        "projection_hash": "sha256:different",
                    },
                )


if __name__ == "__main__":
    unittest.main()
