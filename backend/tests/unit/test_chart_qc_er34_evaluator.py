from __future__ import annotations

import unittest

from app.qc_verifier import _actions
from app.qc_verifier.er34_evaluator import evaluate_chart_qc_rule_gate_v2


def er34_finding(**overrides):
    finding = {
        "finding_id": "f-er34",
        "_checkpoint_id": "ER-34",
        "trigger_conditions": [{"checkpoint_id": "ER-34"}],
    }
    finding.update(overrides)
    return finding


class TestChartQcEr34Evaluator(unittest.TestCase):
    def test_disabled_passes_through_all_inputs(self):
        verdict = evaluate_chart_qc_rule_gate_v2(
            er34_finding(_document_subtype="lab_report"),
            enabled=False,
        )
        self.assertEqual(verdict.action, _actions.PASS_THROUGH)
        self.assertIsNone(verdict.warning)

    def test_non_er34_passes_through(self):
        verdict = evaluate_chart_qc_rule_gate_v2(
            {"_checkpoint_id": "ER-35", "_document_subtype": "lab_report"},
            enabled=True,
        )
        self.assertEqual(verdict.action, _actions.PASS_THROUGH)

    def test_er34_missing_or_blank_subtype_warns_without_suppressing(self):
        for finding in (er34_finding(), er34_finding(_document_subtype=""), er34_finding(_document_subtype="  ")):
            with self.subTest(finding=finding):
                verdict = evaluate_chart_qc_rule_gate_v2(finding, enabled=True)
                self.assertEqual(verdict.action, _actions.PASS_THROUGH)
                self.assertEqual(verdict.cause, "er34_subtype_context_missing")
                self.assertIsInstance(verdict.warning, dict)
                self.assertEqual(verdict.warning["node"], "er34_evaluator")
                self.assertEqual(verdict.warning["type"], "er34_subtype_context_missing")
                self.assertEqual(verdict.warning["finding_id"], "f-er34")

    def test_er34_unknown_report_warns_without_suppressing(self):
        verdict = evaluate_chart_qc_rule_gate_v2(
            er34_finding(_document_subtype="unknown_report"),
            enabled=True,
        )
        self.assertEqual(verdict.action, _actions.PASS_THROUGH)
        self.assertEqual(verdict.cause, "er34_subtype_unknown_report")
        self.assertEqual(verdict.warning["type"], "er34_subtype_unknown_report")

    def test_er34_pathology_is_applicable(self):
        verdict = evaluate_chart_qc_rule_gate_v2(
            er34_finding(_document_subtype="pathology_report"),
            enabled=True,
        )
        self.assertEqual(verdict.action, _actions.PASS_THROUGH)
        self.assertEqual(verdict.cause, "er34_applicable")

    def test_er34_non_pathology_is_suppressed(self):
        for subtype in ("lab_report", "imaging_report", "ecg_report"):
            with self.subTest(subtype=subtype):
                verdict = evaluate_chart_qc_rule_gate_v2(er34_finding(_document_subtype=subtype), enabled=True)
                self.assertEqual(verdict.action, _actions.SUPPRESS)
                self.assertEqual(verdict.suppressed_reason, "er34_subtype_not_applicable")

    def test_context_map_branch_is_covered_without_runtime_join(self):
        verdict = evaluate_chart_qc_rule_gate_v2(
            er34_finding(finding_id="f-map"),
            enabled=True,
            qc_verifier_context={"document_subtype_by_finding_id": {"f-map": "lab_report"}},
        )
        self.assertEqual(verdict.action, _actions.SUPPRESS)


if __name__ == "__main__":
    unittest.main()
