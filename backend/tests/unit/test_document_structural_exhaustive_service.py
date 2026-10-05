from __future__ import annotations

import copy
import unittest

from app.services.document_structural_exhaustive_service import (
    execute_section_or_list_exhaustive,
)
from backend.tests.unit.test_document_rag_vnext_builders import (
    _annotation,
    _document_ir,
    _projection,
)


class DocumentStructuralExhaustiveServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ir = _document_ir()
        self.annotation = _annotation(self.ir)
        self.projection = _projection(self.ir, self.annotation)

    def test_exact_section_anchor_walks_closed_span_without_search_evidence(self) -> None:
        result = execute_section_or_list_exhaustive(
            document_ir=self.ir,
            structure_annotation=self.annotation,
            retrieval_projection=self.projection,
            kind="section",
            anchor_selector={"label": "1.1 适应症", "path": ["1 总则", "1.1 适应症"]},
        )
        self.assertEqual(result["contract_version"], "document_structural_result/v1")
        self.assertTrue(result["complete"])
        self.assertEqual(result["receipt"]["receipt_mode"], "exhaustive")
        self.assertEqual(result["receipt"]["predicate"]["operation"], "exact_annotation_span")
        self.assertEqual(len(result["records"]), 6)
        self.assertTrue(any("奥美拉唑" in item["evidence_text"] for item in result["records"]))
        for item in result["records"]:
            self.assertEqual(item["quote_text"], item["evidence_text"])
            if item["search_context"]:
                self.assertNotEqual(item["quote_text"], item["search_text"])

    def test_exact_list_group_returns_only_list_span(self) -> None:
        list_node = next(
            node for node in self.annotation["structure_nodes"] if node["node_kind"] == "list_group"
        )
        result = execute_section_or_list_exhaustive(
            document_ir=self.ir,
            structure_annotation=self.annotation,
            retrieval_projection=self.projection,
            kind="list",
            anchor_selector={"structure_node_id": list_node["structure_node_id"]},
        )
        self.assertTrue(result["complete"])
        self.assertEqual(len(result["records"]), 2)
        self.assertEqual(
            [item["evidence_text"] for item in result["records"]],
            ["（1）第一项", "（2）第二项"],
        )

    def test_ambiguous_and_unresolved_anchors_fail_closed(self) -> None:
        ambiguous = execute_section_or_list_exhaustive(
            document_ir=self.ir,
            structure_annotation=self.annotation,
            retrieval_projection=self.projection,
            kind="section",
            anchor_selector={},
        )
        self.assertEqual(ambiguous["status"], "needs_clarification")
        self.assertEqual(ambiguous["limitation"], "structural_anchor_ambiguous")
        self.assertIsNone(ambiguous["receipt"])

        unresolved = execute_section_or_list_exhaustive(
            document_ir=self.ir,
            structure_annotation=self.annotation,
            retrieval_projection=self.projection,
            kind="section",
            anchor_selector={"label": "2.1 冲突章节"},
        )
        self.assertFalse(unresolved["complete"])
        self.assertEqual(unresolved["limitation"], "structural_anchor_unresolved")

        parent_only = execute_section_or_list_exhaustive(
            document_ir=self.ir,
            structure_annotation=self.annotation,
            retrieval_projection=self.projection,
            kind="section",
            anchor_selector={"structure_node_id": next(node["structure_node_id"] for node in self.annotation["structure_nodes"] if node.get("heading_block_id") == "h1")},
        )
        self.assertFalse(parent_only["complete"])
        self.assertIsNone(parent_only["receipt"])
        self.assertEqual(
            parent_only["limitation"],
            "structural_anchor_not_exhaustive",
        )

    def test_tamper_and_multi_document_scope_are_not_exhaustive(self) -> None:
        tampered = copy.deepcopy(self.projection)
        tampered["chunks"][0]["evidence_text"] = "tampered"
        invalid = execute_section_or_list_exhaustive(
            document_ir=self.ir,
            structure_annotation=self.annotation,
            retrieval_projection=tampered,
            kind="section",
            anchor_selector={"label": "1.1 适应症"},
        )
        self.assertEqual(invalid["limitation"], "structural_artifact_verification_failed")
        self.assertFalse(invalid["complete"])

        multi = execute_section_or_list_exhaustive(
            document_ir=self.ir,
            structure_annotation=self.annotation,
            retrieval_projection=self.projection,
            kind="section",
            anchor_selector={"label": "1.1 适应症"},
            document_scope_count=2,
        )
        self.assertEqual(multi["limitation"], "multi_document_exhaustive_unsupported")


if __name__ == "__main__":
    unittest.main()
