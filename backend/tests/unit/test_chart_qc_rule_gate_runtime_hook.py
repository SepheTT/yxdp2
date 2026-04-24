from __future__ import annotations

import os
import unittest
from typing import Any
from unittest.mock import patch

from app.graph.workflow import _node_postprocess_findings


class TestChartQcRuleGateRuntimeHook(unittest.TestCase):
    def _finding(self, finding_id: str = "f-er34", **overrides: Any) -> dict[str, Any]:
        finding: dict[str, Any] = {
            "finding_id": finding_id,
            "finding_type": "issue",
            "risk_level": "medium",
            "_checkpoint_id": "ER-34",
            "_source_unit": "chart_qc_unit",
            "reasoning_path": "CT 记录提示 ER-34 数量核查存在不一致风险。",
            "recommendation": "请复核 ER-34 对应报告数量。",
            "conclusion": "[issue] ER-34 数量核查异常",
            "trigger_conditions": [{"checkpoint_id": "ER-34"}],
        }
        finding.update(overrides)
        return finding

    def _run_node(
        self,
        *,
        flag: str,
        findings: list[dict[str, Any]],
        qc_verifier_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from app.core.config import get_settings

        state: dict[str, Any] = {
            "findings": findings,
            "warnings": [],
            "qc_verifier_context": qc_verifier_context or {},
        }
        env = {
            "JWT_SECRET": "test-secret",
            "CHART_QC_RULE_GATE_V2": flag,
        }
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, env, clear=True):
            get_settings.cache_clear()
            try:
                return _node_postprocess_findings(state)
            finally:
                get_settings.cache_clear()

    def test_flag_false_leaves_er34_unchanged(self) -> None:
        finding = self._finding("f-er34-disabled")

        result = self._run_node(
            flag="false",
            findings=[finding],
            qc_verifier_context={"document_subtype_by_finding_id": {"f-er34-disabled": "lab_report"}},
        )

        output = result["findings"][0]
        self.assertNotIn("_suppressed_by_rule_gate", output)
        self.assertNotIn("suppressed_by_rule_gate", output)
        self.assertEqual(result["warnings"], [])

    def test_flag_true_suppresses_non_pathology_er34_from_context(self) -> None:
        finding = self._finding("f-er34-lab")

        result = self._run_node(
            flag="true",
            findings=[finding],
            qc_verifier_context={"document_subtype_by_finding_id": {"f-er34-lab": "lab_report"}},
        )

        output = result["findings"][0]
        self.assertEqual(output["finding_type"], "issue")
        self.assertEqual(output["verifier_status"], "suppressed")
        self.assertEqual(output["status"], "na")
        self.assertEqual(output["suppressed_reason"], "er34_subtype_not_applicable")
        self.assertTrue(output["_suppressed_by_rule_gate"])
        self.assertTrue(output["suppressed_by_rule_gate"])
        self.assertEqual(result["warnings"], [])

    def test_flag_true_passes_pathology_er34_through(self) -> None:
        finding = self._finding("f-er34-pathology")

        result = self._run_node(
            flag="true",
            findings=[finding],
            qc_verifier_context={"document_subtype_by_finding_id": {"f-er34-pathology": "pathology_report"}},
        )

        output = result["findings"][0]
        self.assertNotIn("_suppressed_by_rule_gate", output)
        self.assertNotIn("suppressed_by_rule_gate", output)
        self.assertEqual(result["warnings"], [])

    def test_missing_subtype_context_appends_warning_without_suppressing(self) -> None:
        finding = self._finding("f-er34-missing")

        result = self._run_node(flag="true", findings=[finding], qc_verifier_context={})

        output = result["findings"][0]
        self.assertNotIn("_suppressed_by_rule_gate", output)
        self.assertEqual(len(result["warnings"]), 1)
        self.assertEqual(result["warnings"][0]["node"], "er34_evaluator")
        self.assertEqual(result["warnings"][0]["type"], "er34_subtype_context_missing")
        self.assertEqual(result["warnings"][0]["finding_id"], "f-er34-missing")

    def test_unknown_report_appends_warning_without_suppressing(self) -> None:
        finding = self._finding("f-er34-unknown")

        result = self._run_node(
            flag="true",
            findings=[finding],
            qc_verifier_context={"document_subtype_by_finding_id": {"f-er34-unknown": "unknown_report"}},
        )

        output = result["findings"][0]
        self.assertNotIn("_suppressed_by_rule_gate", output)
        self.assertEqual(len(result["warnings"]), 1)
        self.assertEqual(result["warnings"][0]["type"], "er34_subtype_unknown_report")

    def test_blocked_finding_skips_evaluator_and_keeps_blocked_state(self) -> None:
        finding = self._finding("f-er34-blocked", blocked=True)

        result = self._run_node(
            flag="true",
            findings=[finding],
            qc_verifier_context={"document_subtype_by_finding_id": {"f-er34-blocked": "lab_report"}},
        )

        output = result["findings"][0]
        self.assertTrue(output["blocked"])
        self.assertNotIn("_suppressed_by_rule_gate", output)
        self.assertNotIn("suppressed_by_rule_gate", output)
        self.assertNotEqual(output.get("status"), "na")
        self.assertEqual(result["warnings"], [])


if __name__ == "__main__":
    unittest.main()

