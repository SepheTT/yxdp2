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
        self.assertIn('graph.add_node("blocked_compiler_mismatch"', source)
        self.assertIn('"compiler_mismatch": "blocked_compiler_mismatch"', source)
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

    @patch("app.graph.nodes.compile_chart_qc_report.compile_report_from_state", side_effect=RuntimeError("boom"))
    def test_compile_node_blocks_under_new_primary_on_failure(self, _mock_compile) -> None:
        from app.graph.nodes.compile_chart_qc_report import compile_chart_qc_report

        state = {
            "run_id": "rr",
            "review_types": ["chart_qc"],
            "skill_meta_bundle": {"chart_qc": {"capability_type": "chart_qc"}},
            "report_inputs": {"review_run_id": "rr"},
            "warnings": [],
        }
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_COMPILER": "new_primary"}, clear=False):
            get_settings.cache_clear()
            compile_chart_qc_report(state)
        self.assertTrue(state["flags"]["blocked"])
        self.assertEqual(state["warnings"][0]["kind"], "compiler_primary_failure")
        self.assertEqual(state["report"]["final_outcome"], "blocked")

    @patch("app.graph.nodes.project_compiler_shadow.project_shadow_report", side_effect=RuntimeError("projection boom"))
    def test_projection_node_blocks_under_new_primary_on_failure(self, _mock_project) -> None:
        from app.graph.nodes.project_compiler_shadow import project_compiler_shadow

        state = {
            "run_id": "rr",
            "review_types": ["chart_qc"],
            "skill_meta_bundle": {"chart_qc": {"capability_type": "chart_qc"}},
            "compiled_report": {"review_run_id": "rr", "qc_run_id": "qc"},
            "warnings": [],
        }
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_COMPILER": "new_primary"}, clear=False):
            get_settings.cache_clear()
            project_compiler_shadow(state, object())
        self.assertTrue(state["flags"]["blocked"])
        self.assertEqual(state["warnings"][0]["kind"], "compiler_primary_failure")
        self.assertEqual(state["report"]["final_outcome"], "blocked")

    def test_v2_contract_blocks_under_legacy_compiler(self) -> None:
        from app.graph.workflow import _check_skills_blocked, _node_set_blocked_compiler_mismatch

        state = {"facts_contract_id": "chart_qc_inpatient_v2"}
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_COMPILER": "legacy"}, clear=False):
            get_settings.cache_clear()
            self.assertEqual(_check_skills_blocked(state), "compiler_mismatch")
            blocked = _node_set_blocked_compiler_mismatch(state)

        self.assertTrue(blocked["flags"]["blocked"])
        self.assertEqual(blocked["final_outcome"], "blocked")
        self.assertEqual(blocked["warnings"][0]["kind"], "compiler_facts_contract_mismatch")

    def test_v2_contract_continues_under_new_primary_compiler(self) -> None:
        from app.graph.workflow import _check_skills_blocked

        state = {"facts_contract_id": "chart_qc_inpatient_v2"}
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_COMPILER": "new_primary"}, clear=False):
            get_settings.cache_clear()
            self.assertEqual(_check_skills_blocked(state), "continue")

    def test_finalize_does_not_read_compiled_report(self) -> None:
        from app.graph.nodes import finalize_run

        source = inspect.getsource(finalize_run.finalize_run)
        self.assertNotIn("compiled_report", source)


if __name__ == "__main__":
    unittest.main()
