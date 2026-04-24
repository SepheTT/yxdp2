from __future__ import annotations

import os
import unittest
from typing import Any
from unittest.mock import patch

from app.graph.workflow import _node_postprocess_findings


class TestChartQcRuleGateObservability(unittest.TestCase):
    def _finding(self, finding_id: str, **overrides: Any) -> dict[str, Any]:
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
        findings: list[dict[str, Any]],
        context: dict[str, Any] | None = None,
        metrics: dict[str, Any] | None = None,
        flag_enabled: bool = True,
        expect_log: bool = True,
    ) -> tuple[dict[str, Any], list[str]]:
        from app.core.config import get_settings

        state: dict[str, Any] = {
            "run_id": "run-observe",
            "findings": findings,
            "warnings": [],
        }
        if context is not None:
            state["qc_verifier_context"] = context
        if metrics is not None:
            state["metrics"] = metrics
        env = {
            "JWT_SECRET": "test-secret",
            "CHART_QC_RULE_GATE_V2": "true" if flag_enabled else "false",
        }
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, env, clear=True):
            get_settings.cache_clear()
            try:
                if expect_log:
                    with self.assertLogs("app.graph.workflow", level="INFO") as logs:
                        result = _node_postprocess_findings(state)
                    log_output = logs.output
                else:
                    with patch("app.graph.workflow.logger.info") as mock_info:
                        result = _node_postprocess_findings(state)
                    mock_info.assert_not_called()
                    log_output = []
            finally:
                get_settings.cache_clear()
        return result, log_output

    def test_zero_suppressed_records_zero_metric_and_log(self) -> None:
        result, logs = self._run_node(
            findings=[self._finding("f-pathology")],
            context={"document_subtype_by_finding_id": {"f-pathology": "pathology_report"}},
        )

        self.assertEqual(result["metrics"]["rule_gate_v2_suppressed_count"], 0)
        self.assertTrue(any("rule_gate_v2_suppressed_count=0" in line for line in logs))

    def test_empty_findings_still_records_zero_metric_for_chart_qc_context(self) -> None:
        result, logs = self._run_node(
            findings=[],
            context={"document_subtype_by_finding_id": {}},
        )

        self.assertEqual(result["metrics"]["rule_gate_v2_suppressed_count"], 0)
        self.assertTrue(any("rule_gate_v2_suppressed_count=0" in line for line in logs))

    def test_one_suppressed_records_count_one(self) -> None:
        result, logs = self._run_node(
            findings=[self._finding("f-lab")],
            context={"document_subtype_by_finding_id": {"f-lab": "lab_report"}},
        )

        self.assertEqual(result["metrics"]["rule_gate_v2_suppressed_count"], 1)
        self.assertTrue(result["findings"][0]["suppressed_by_rule_gate"])
        self.assertTrue(any("rule_gate_v2_suppressed_count=1" in line for line in logs))

    def test_multiple_suppressed_records_count(self) -> None:
        result, logs = self._run_node(
            findings=[
                self._finding("f-lab"),
                self._finding("f-ecg"),
                self._finding("f-pathology"),
            ],
            context={
                "document_subtype_by_finding_id": {
                    "f-lab": "lab_report",
                    "f-ecg": "ecg_report",
                    "f-pathology": "pathology_report",
                }
            },
        )

        self.assertEqual(result["metrics"]["rule_gate_v2_suppressed_count"], 2)
        self.assertTrue(any("rule_gate_v2_suppressed_count=2" in line for line in logs))

    def test_existing_metrics_keys_are_preserved(self) -> None:
        result, _logs = self._run_node(
            findings=[self._finding("f-lab")],
            context={"document_subtype_by_finding_id": {"f-lab": "lab_report"}},
            metrics={"existing_metric": 7},
        )

        self.assertEqual(result["metrics"]["existing_metric"], 7)
        self.assertEqual(result["metrics"]["rule_gate_v2_suppressed_count"], 1)

    def test_unknown_report_warning_is_not_counted_as_suppressed(self) -> None:
        result, _logs = self._run_node(
            findings=[self._finding("f-unknown")],
            context={"document_subtype_by_finding_id": {"f-unknown": "unknown_report"}},
        )

        self.assertEqual(result["metrics"]["rule_gate_v2_suppressed_count"], 0)
        self.assertEqual(result["warnings"][0]["type"], "er34_subtype_unknown_report")
        self.assertNotIn("suppressed_by_rule_gate", result["findings"][0])

    def test_flag_false_does_not_record_metric_or_log(self) -> None:
        result, logs = self._run_node(
            findings=[self._finding("f-lab")],
            context={"document_subtype_by_finding_id": {"f-lab": "lab_report"}},
            flag_enabled=False,
            expect_log=False,
        )

        self.assertNotIn("metrics", result)
        self.assertEqual(logs, [])

    def test_missing_context_does_not_record_metric_or_log(self) -> None:
        result, logs = self._run_node(
            findings=[self._finding("f-lab")],
            context=None,
            expect_log=False,
        )

        self.assertNotIn("metrics", result)
        self.assertEqual(logs, [])


if __name__ == "__main__":
    unittest.main()
