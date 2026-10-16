from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class ReasoningUnitWorkbenchFixTests(unittest.TestCase):
    def test_guardrails_do_not_zero_out_high_risk_platform_findings_with_default_confidence(self) -> None:
        from app.llm.guardrails import apply_output_guardrails

        findings = [
            {
                "finding_id": "f-platform-1",
                "finding_type": "needs_plan",
                "risk_level": "high",
                "confidence_score": 0.72,
                "reasoning_path": "结论：[needs_plan] 消化道出血后恢复抗血小板的时间点仍需明确",
                "recommendation": "建议在出院小结中明确门诊复评时点与恢复方案。",
                "_source_unit": "出血后抗栓再平衡",
            }
        ]

        guarded = apply_output_guardrails(findings, {})
        self.assertEqual(guarded[0]["finding_type"], "needs_plan")
        self.assertNotIn("_guardrail_warnings", guarded[0])






















if __name__ == "__main__":
    unittest.main()
