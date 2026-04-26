from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from app.graph.nodes.aggregate_findings import aggregate_findings
from app.graph.workflow import ReviewWorkflow, _node_postprocess_findings


_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "chart_qc"


class TestChartQcP1A3E2EAcceptance(unittest.TestCase):
    def _load_fixture(self, fixture_id: str) -> dict[str, Any]:
        return json.loads((_FIXTURE_DIR / f"{fixture_id}.json").read_text(encoding="utf-8"))

    def _er34_finding(self, fixture: dict[str, Any]) -> dict[str, Any]:
        document = fixture["documents"][0]
        fixture_id = fixture["fixture_id"]
        return {
            "finding_id": f"f-er34-{fixture_id}",
            "finding_type": "issue",
            "risk_level": "medium",
            "_checkpoint_id": "ER-34",
            "_source_unit": "chart_qc_unit",
            "_chart_document_id": f"chart-{document['document_id']}",
            "_source_file_id": f"source-{fixture_id}",
            "reasoning_path": f"CT 记录触发 ER-34 数量核查：{document['title']}",
            "recommendation": "请复核 ER-34 对应报告数量。",
            "conclusion": "[issue] ER-34 数量核查异常",
            "confidence_score": 0.86,
            "trigger_conditions": [
                {
                    "checkpoint_id": "ER-34",
                    "title": "ER-34 病理报告数量核查",
                    "chart_document_id": f"chart-{document['document_id']}",
                    "source_file_id": f"source-{fixture_id}",
                }
            ],
            "evidence": [
                {
                    "source_file_id": f"source-{fixture_id}",
                    "chart_document_id": f"chart-{document['document_id']}",
                    "source_kind": "case",
                    "source_id": document["document_id"],
                    "source_chunk_id": f"chunk-{fixture_id}",
                    "page_no": 1,
                    "quote_text": document["text"],
                }
            ],
        }

    def _run_runtime_and_aggregate(self, fixture_id: str) -> dict[str, Any]:
        from app.core.config import get_settings

        fixture = self._load_fixture(fixture_id)
        subtype = fixture["expected_verdicts"]["document_subtype"]
        finding = self._er34_finding(fixture)
        state: dict[str, Any] = {
            "run_id": f"run-{fixture_id}",
            "findings": [finding],
            "gating_missing_info": [],
            "runtime_options": {
                "strict_high_risk_gate": True,
                "cross_bucket_dedup": True,
            },
            "warnings": [],
            "qc_verifier_context": {
                "document_subtype_by_finding_id": {
                    finding["finding_id"]: subtype,
                }
            },
            "metrics": {},
        }
        env = {
            "JWT_SECRET": "test-secret",
            "CHART_QC_RULE_GATE_V2": "true",
        }
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, env, clear=True):
            get_settings.cache_clear()
            try:
                state = _node_postprocess_findings(state)
                state = aggregate_findings(state)
            finally:
                get_settings.cache_clear()
        return state

    def _ids_in_report_sections(self, state: dict[str, Any]) -> set[str]:
        ids: set[str] = set()
        for bucket in state.get("report_sections", {}).values():
            for finding in bucket:
                finding_id = finding.get("finding_id")
                if finding_id:
                    ids.add(finding_id)
        return ids

    def _persist_with_rule_gate_enabled(self, state: dict[str, Any]) -> None:
        from app.core.config import get_settings

        env = {
            "JWT_SECRET": "test-secret",
            "CHART_QC_RULE_GATE_V2": "true",
        }
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, env, clear=True):
            get_settings.cache_clear()
            try:
                ReviewWorkflow(conn=object())._persist_findings(state)
            finally:
                get_settings.cache_clear()

    @patch("app.graph.workflow.fetch_one", return_value=None)
    @patch("app.graph.workflow.execute")
    def test_non_pathology_er34_suppresses_filters_and_persists_to_qc_finding(self, mock_execute, _mock_fetch_one) -> None:
        state = self._run_runtime_and_aggregate("cbc")

        finding = state["findings"][0]
        self.assertEqual(finding["verifier_status"], "suppressed")
        self.assertEqual(finding["status"], "na")
        self.assertEqual(finding["suppressed_reason"], "er34_subtype_not_applicable")
        self.assertEqual(state["metrics"]["rule_gate_v2_suppressed_count"], 1)
        self.assertNotIn(finding["finding_id"], self._ids_in_report_sections(state))
        self.assertFalse(state.get("aggregated_findings"))

        self._persist_with_rule_gate_enabled(state)

        qc_finding_call = next(call for call in mock_execute.call_args_list if "INSERT INTO qc_finding(" in str(call.args[1]))
        params = qc_finding_call.args[2]
        self.assertEqual(params[0], "run-cbc::f-er34-cbc")
        self.assertEqual(params[5], "ER-34")
        self.assertEqual(params[10], "chart-doc-cbc-1")
        self.assertEqual(params[15], "na")
        self.assertEqual(params[16], "suppressed")
        self.assertEqual(params[17], "er34_subtype_not_applicable")
        self.assertTrue(params[26])

        emitted_sql = "\n".join(str(call.args[1]) for call in mock_execute.call_args_list)
        self.assertIn("INSERT INTO qc_evidence", emitted_sql)
        self.assertNotIn("findings.jsonl", emitted_sql)
        self.assertNotIn("qc_suppressed_log", emitted_sql)

    @patch("app.graph.workflow.fetch_one", return_value=None)
    @patch("app.graph.workflow.execute")
    def test_pathology_er34_passes_through_and_stays_in_issue_bucket(self, mock_execute, _mock_fetch_one) -> None:
        state = self._run_runtime_and_aggregate("true_pathology")

        finding = state["findings"][0]
        self.assertNotIn("_suppressed_by_rule_gate", finding)
        self.assertNotIn("suppressed_by_rule_gate", finding)
        self.assertEqual(state["metrics"]["rule_gate_v2_suppressed_count"], 0)
        self.assertIn(finding["finding_id"], self._ids_in_report_sections(state))
        self.assertEqual(
            [item.get("finding_id") for item in state["report_sections"]["issue"]],
            [finding["finding_id"]],
        )

        self._persist_with_rule_gate_enabled(state)

        emitted_sql = "\n".join(str(call.args[1]) for call in mock_execute.call_args_list)
        self.assertNotIn("INSERT INTO qc_finding(", emitted_sql)
        self.assertNotIn("INSERT INTO qc_evidence(", emitted_sql)


if __name__ == "__main__":
    unittest.main()
