from __future__ import annotations

import unittest

from app.services.document_structural_qa_guard import (
    StructuralAnswerGuardError,
    assert_structural_completeness_language,
    classify_structural_question,
    requests_structural_exhaustiveness,
)
from app.services.document_structural_receipt_service import (
    issue_structural_lookup_receipt,
    issue_structural_receipt,
    structural_result,
)


SCOPE = {
    "source_document_id": "doc-1",
    "parse_run_id": "run-1",
    "document_ir_hash": "sha256:ir",
    "structure_annotation_id": "annotation-1",
    "annotation_hash": "sha256:annotation",
    "projection_id": "projection-1",
}


class DocumentStructuralQaGuardTests(unittest.TestCase):
    def test_prose_question_does_not_trigger_structure_guard(self) -> None:
        self.assertIsNone(classify_structural_question("PPI 的常见不良反应是什么？"))

    def test_table_and_flow_keywords_route_early(self) -> None:
        self.assertEqual(classify_structural_question("表中空白格代表什么？"), "table_matrix")
        self.assertEqual(classify_structural_question("流程图下一步走哪个分支？"), "flow_path")

    def test_section_and_list_exhaustive_intents_are_explicit(self) -> None:
        self.assertEqual(
            classify_structural_question("请列出【诊断】章节的全部内容"),
            "section_enumeration",
        )
        self.assertEqual(
            classify_structural_question("禁忌证有哪些条目？"),
            "list_enumeration",
        )
        self.assertIsNone(classify_structural_question("这一章节主要讲什么？"))
        self.assertTrue(requests_structural_exhaustiveness("请列出表格中的所有项目"))
        self.assertFalse(requests_structural_exhaustiveness("比较表格中的 GERD 列"))

    def test_completeness_language_requires_complete_exhaustive_receipt(self) -> None:
        lookup = issue_structural_lookup_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={},
            returned_unit_ids=[],
            unit_hashes={},
        )
        lookup_result = structural_result(receipt=lookup, records=[])
        with self.assertRaisesRegex(StructuralAnswerGuardError, "receipt_required"):
            assert_structural_completeness_language("以上为全部内容。", lookup_result)
        with self.assertRaisesRegex(StructuralAnswerGuardError, "receipt_required"):
            assert_structural_completeness_language("仅有这些。", None)

        complete = issue_structural_receipt(
            kind="section",
            exact_document_scope=SCOPE,
            anchor_identity={},
            expected_unit_ids=[],
            returned_unit_ids=[],
        )
        complete_result = structural_result(receipt=complete, records=[])
        assert_structural_completeness_language("以上为完整清单。", complete_result)
        # Non-exhaustive wording does not require a completeness claim.
        assert_structural_completeness_language("命中一条记录。", None)


if __name__ == "__main__":
    unittest.main()
