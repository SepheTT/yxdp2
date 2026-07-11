from __future__ import annotations

import unittest

from app.services import document_distillation_scope as scope


def _block(block_id: str, page_no: int, text: str) -> dict:
    return {
        "block_id": block_id,
        "source_doc_id": "doc-1",
        "source_title": "Guideline",
        "page_no": page_no,
        "paragraph_id": f"page_{page_no}",
        "locator": f"page:{page_no}",
        "block_kind": "text_segment",
        "text": text,
        "block_hash": scope.sha256_uri(text),
    }


class DocumentDistillationStructureTests(unittest.TestCase):
    def test_mixed_body_and_bibliography_page_is_split_and_bibliography_continues(self):
        packet = {
            "source_id": "doc-1",
            "source_title": "Guideline",
            "blocks": [
                _block("page-1", 1, "临床问题 1 是否监测？\n推荐意见 1 应进行监测。\n参考文献\n[1] Example"),
                _block("page-2", 2, "[2] Continued citation\n[3] Another citation"),
            ],
        }
        structural_packet, structure_map = scope.build_structure_artifacts(packet)
        roles = [block["source_role"] for block in structural_packet["blocks"]]
        self.assertIn("clinical_question", roles)
        self.assertIn("recommendation", roles)
        self.assertEqual(roles[-2:], ["bibliography", "bibliography"])
        bibliography = [node for node in structure_map["nodes"] if node["role"] == "bibliography"]
        self.assertEqual(len(bibliography), 1)
        self.assertEqual(bibliography[0]["page_numbers"], [1, 2])
        self.assertFalse(bibliography[0]["eligible_for_distillation"])

    def test_numbered_questions_and_recommendations_are_counted_without_page_sampling(self):
        text = "\n".join(
            f"临床问题 {index} 问题正文\n推荐意见 {index} 推荐正文"
            for index in range(1, 14)
        ) + "\n推荐意见 14 推荐正文\n推荐意见 15 推荐正文\n推荐意见 16 推荐正文"
        _packet, structure_map = scope.build_structure_artifacts(
            {"source_id": "doc-1", "source_title": "Guideline", "blocks": [_block("page-1", 1, text)]}
        )
        self.assertEqual(structure_map["metrics"]["clinical_question_count"], 13)
        self.assertEqual(structure_map["metrics"]["numbered_recommendation_count"], 16)

    def test_year_header_is_not_misclassified_as_a_numbered_section(self):
        _packet, structure_map = scope.build_structure_artifacts(
            {
                "source_id": "doc-1",
                "source_title": "Guideline",
                "blocks": [_block("page-1", 1, "2023 年 9 月\n2 神经系统不良反应\n正文")],
            }
        )
        labels = [node["label"] for node in structure_map["nodes"]]
        self.assertNotIn("2023 年 9 月", labels)
        self.assertIn("2 神经系统不良反应", labels)

    def test_guideline_methodology_section_and_children_are_excluded_from_full_scope(self):
        _packet, structure_map = scope.build_structure_artifacts(
            {
                "source_id": "doc-1",
                "source_title": "Guideline",
                "blocks": [_block("page-1", 1, "1 指南制订过程及方法\n1.1 总体流程\n方法正文\n2 临床建议\n临床正文")],
            }
        )
        by_label = {node["label"]: node for node in structure_map["nodes"]}
        self.assertEqual(by_label["1 指南制订过程及方法"]["role"], "methodology")
        self.assertEqual(by_label["1.1 总体流程"]["role"], "methodology")
        self.assertFalse(by_label["1.1 总体流程"]["eligible_for_distillation"])
        self.assertTrue(by_label["2 临床建议"]["eligible_for_distillation"])

    def test_scope_full_excludes_bibliography_and_selected_rejects_unknown_nodes(self):
        packet, structure_map = scope.build_structure_artifacts(
            {
                "source_id": "doc-1",
                "source_title": "Guideline",
                "blocks": [_block("page-1", 1, "推荐意见 1 正文\n参考文献\n[1] Citation")],
            }
        )
        contract = scope.build_scope_contract(structure_map, {"mode": "full"}, confirmed_by="user", confirmed_at="now")
        selected_roles = {
            node["role"]
            for node in structure_map["nodes"]
            if node["structure_node_id"] in contract["selected_structure_node_ids"]
        }
        self.assertEqual(selected_roles, {"recommendation"})
        with self.assertRaisesRegex(ValueError, "scope_structure_node_unknown"):
            scope.build_scope_contract(
                structure_map,
                {"mode": "selected", "selected_structure_node_ids": ["unknown"]},
                confirmed_by="user",
                confirmed_at="now",
            )
        self.assertTrue(packet["blocks"])


if __name__ == "__main__":
    unittest.main()
