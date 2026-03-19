from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.review_service import _build_doctor_report


class ReviewServiceBlockedDoctorReportTests(unittest.TestCase):
    def test_blocked_run_returns_empty_items_and_actionable_markdown(self) -> None:
        detail = {
            "run_id": "run-1",
            "case_name": "case-a",
            "patient_id_masked": "P-1",
            "review_types": ["stroke_medication_review"],
            "status": "blocked",
            "final_outcome": "normal",
            "overall_risk_level": "high",
            "overall_summary": "知识库文献未绑定或未就绪，无法产出证据约束的分析结果。",
            "errors": [
                {
                    "node": "retrieve_evidence",
                    "message": "KB pre-flight failed (no_bindings): skill_kb_bindings=0 for skills ['s-1']",
                }
            ],
            # Even if raw findings are present in DB, blocked report should not expose them.
            "findings": [
                {
                    "finding_id": "f-1",
                    "finding_type": "needs_plan",
                    "reasoning_path": "中间态结果",
                    "recommendation": "中间态建议",
                }
            ],
        }

        report = _build_doctor_report(detail)

        self.assertEqual(report["counts"]["issue"], 0)
        self.assertEqual(report["counts"]["needs_plan"], 0)
        self.assertEqual(report["counts"]["ok"], 0)
        self.assertEqual(report["counts"]["insufficient"], 0)
        self.assertEqual(report["items"], [])
        self.assertIn("任务被阻断", report["headline"])
        self.assertIn("下一步建议", report["markdown"])
        self.assertIn("知识库绑定", report["markdown"])


if __name__ == "__main__":
    unittest.main()
