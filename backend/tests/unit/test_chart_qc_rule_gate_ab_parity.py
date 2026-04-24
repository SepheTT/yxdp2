from __future__ import annotations

from dataclasses import asdict
import os
import unittest

from app.qc_verifier.rule_gate import (
    check_info_check_policy,
    check_label_rewrite_policy,
    check_rule_applicability,
    clamp_severity_confidence,
    merge_risk,
)


def snapshot() -> dict:
    return {
        "label": asdict(
            check_label_rewrite_policy(
                {"finding_type": "issue", "risk_level": "high", "reasoning_path": "方案合理，Hb稳定。"}
            )
        ),
        "semantic": asdict(
            check_rule_applicability(
                {
                    "finding_type": "needs_plan",
                    "reasoning_path": "判定不合理，必须停用。",
                    "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
                }
            )
        ),
        "info": asdict(check_info_check_policy({"rule_type": "info_check", "finding_type": "issue", "risk_level": "high"})),
        "clamp": asdict(clamp_severity_confidence({"risk_level": "low"}, on_recovery="needs_plan_recovery")),
        "risk": merge_risk("low", "medium", "high"),
    }


class TestChartQcRuleGateAbParity(unittest.TestCase):
    def test_rule_gate_outputs_do_not_depend_on_flag_in_p1_a1(self):
        os.environ["CHART_QC_RULE_GATE_V2"] = "false"
        left = snapshot()
        os.environ["CHART_QC_RULE_GATE_V2"] = "true"
        right = snapshot()
        self.assertEqual(left, right)


if __name__ == "__main__":
    unittest.main()

