from __future__ import annotations

import inspect
import os
import unittest
from unittest.mock import patch

from app.core.config import get_settings


class TestQcReportWorkflowWiring(unittest.TestCase):
    def tearDown(self) -> None:
        get_settings.cache_clear()

    def test_workflow_wires_phase_d_nodes_after_generate_report(self) -> None:
        from app.graph.workflow import ReviewWorkflow

        source = inspect.getsource(ReviewWorkflow._build_graph)
        self.assertIn('graph.add_edge("generate_report", "build_report_inputs")', source)
        self.assertIn('graph.add_edge("build_report_inputs", "compile_chart_qc_report")', source)
        self.assertIn('graph.add_edge("compile_chart_qc_report", "project_compiler_shadow")', source)
        self.assertIn('graph.add_edge("project_compiler_shadow", "finalize")', source)
        self.assertNotIn('graph.add_edge("generate_report", "finalize")', source)

    def test_compile_node_noops_under_legacy(self) -> None:
        from app.graph.nodes.compile_chart_qc_report import compile_chart_qc_report

        state = {
            "run_id": "rr",
            "review_types": ["chart_qc"],
            "skill_meta_bundle": {"chart_qc": {"capability_type": "chart_qc"}},
            "report_inputs": {"review_run_id": "rr"},
        }
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_COMPILER": "legacy"}, clear=False):
            get_settings.cache_clear()
            out = compile_chart_qc_report(state)
        self.assertIs(out, state)
        self.assertNotIn("compiled_report", state)

    @patch("app.graph.nodes.compile_chart_qc_report.compile_report_from_state", return_value={"review_run_id": "rr"})
    def test_compile_node_runs_under_new_primary(self, _mock_compile) -> None:
        from app.graph.nodes.compile_chart_qc_report import compile_chart_qc_report

        state = {
            "run_id": "rr",
            "review_types": ["chart_qc"],
            "skill_meta_bundle": {"chart_qc": {"capability_type": "chart_qc"}},
            "report_inputs": {"review_run_id": "rr"},
        }
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_COMPILER": "new_primary"}, clear=False):
            get_settings.cache_clear()
            out = compile_chart_qc_report(state)
        self.assertIs(out, state)
        self.assertEqual(state["compiled_report"], {"review_run_id": "rr"})

    def test_finalize_does_not_read_compiled_report(self) -> None:
        from app.graph.nodes import finalize_run

        source = inspect.getsource(finalize_run.finalize_run)
        self.assertNotIn("compiled_report", source)


if __name__ == "__main__":
    unittest.main()
