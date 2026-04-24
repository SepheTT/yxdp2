from __future__ import annotations

import unittest

from app.graph.nodes.finding_postprocess import sync_finding_surface_with_type


class TestSyncSurfaceSuppressed(unittest.TestCase):
    def test_suppressed_finding_surface_is_not_rewritten_as_insufficient(self):
        finding = {
            "finding_type": "insufficient",
            "_suppressed_by_rule_gate": True,
            "reasoning_path": "原始 ER-34 不适用推理",
            "conclusion": "[issue] 原始 ER-34 结论",
            "recommendation": "请补齐病理诊断报告与医嘱数量的一致性证据",
        }
        sync_finding_surface_with_type(finding)
        self.assertEqual(finding["reasoning_path"], "原始 ER-34 不适用推理")
        self.assertEqual(finding["conclusion"], "[issue] 原始 ER-34 结论")
        self.assertNotIn("缺失关键信息", finding["reasoning_path"])

    def test_public_suppressed_field_also_guards_sync(self):
        finding = {
            "finding_type": "insufficient",
            "suppressed_by_rule_gate": True,
            "reasoning_path": "原始推理",
            "conclusion": "原始结论",
        }
        sync_finding_surface_with_type(finding)
        self.assertEqual(finding["reasoning_path"], "原始推理")
        self.assertEqual(finding["conclusion"], "原始结论")


if __name__ == "__main__":
    unittest.main()
