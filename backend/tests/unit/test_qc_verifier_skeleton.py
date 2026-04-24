from __future__ import annotations

from dataclasses import fields
from pathlib import Path
import unittest


class TestQcVerifierSkeleton(unittest.TestCase):
    def test_verdict_fields_and_actions_are_explicit(self):
        from app.qc_verifier import _actions
        from app.qc_verifier.rule_gate import RuleGateVerdict

        self.assertEqual(
            [field.name for field in fields(RuleGateVerdict)],
            [
                "action",
                "cause",
                "reason",
                "reasoning_path",
                "warning",
                "target_risk_level",
                "confidence_floor",
                "target_finding_type",
                "reclassified_from",
                "suppressed_reason",
            ],
        )
        self.assertIn(_actions.TAG_INSUFFICIENT_INDICATOR, _actions.ALL_ACTIONS)
        self.assertIn(_actions.SUPPRESS, _actions.ALL_ACTIONS)
        self.assertFalse(hasattr(RuleGateVerdict(), "mutations"))
        self.assertFalse(hasattr(RuleGateVerdict(), "status"))

    def test_package_does_not_import_active_nodes(self):
        root = Path(__file__).resolve().parents[2] / "app" / "qc_verifier"
        offenders = []
        for path in root.glob("*.py"):
            if "from app.graph.nodes" in path.read_text(encoding="utf-8"):
                offenders.append(path.name)
        self.assertEqual(offenders, [])

    def test_all_expected_utils_exist(self):
        from app.qc_verifier import rule_gate
        from app.qc_verifier.er34_gate import check_er34_hard_gate

        for name in [
            "check_evidence_integrity",
            "check_label_rewrite_policy",
            "check_rule_applicability",
            "check_info_check_policy",
            "clamp_severity_confidence",
            "is_finding_skippable_for_llm_assess",
            "merge_risk",
        ]:
            self.assertTrue(callable(getattr(rule_gate, name)))
        self.assertTrue(callable(check_er34_hard_gate))


if __name__ == "__main__":
    unittest.main()

