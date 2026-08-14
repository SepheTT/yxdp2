from __future__ import annotations

import unittest

from app.services.document_structural_qa_guard import classify_structural_question


class DocumentStructuralQaGuardTests(unittest.TestCase):
    def test_prose_question_does_not_trigger_structure_guard(self) -> None:
        self.assertIsNone(classify_structural_question("PPI 的常见不良反应是什么？"))

    def test_table_and_flow_keywords_route_early(self) -> None:
        self.assertEqual(classify_structural_question("表中空白格代表什么？"), "table_matrix")
        self.assertEqual(classify_structural_question("流程图下一步走哪个分支？"), "flow_path")


if __name__ == "__main__":
    unittest.main()
