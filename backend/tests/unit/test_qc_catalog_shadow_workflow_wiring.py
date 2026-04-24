from __future__ import annotations

import inspect
import os
import unittest
from unittest.mock import patch

from app.core.config import get_settings


class TestQcCatalogShadowWorkflowWiring(unittest.TestCase):
    def tearDown(self) -> None:
        get_settings.cache_clear()

    def test_workflow_wires_shadow_between_postprocess_and_aggregate(self) -> None:
        from app.graph.workflow import ReviewWorkflow

        source = inspect.getsource(ReviewWorkflow._build_graph)
        self.assertIn('graph.add_edge("postprocess_findings", "evaluate_catalog_shadow")', source)
        self.assertIn('graph.add_edge("evaluate_catalog_shadow", "aggregate_findings")', source)
        self.assertNotIn('graph.add_edge("postprocess_findings", "aggregate_findings")', source)

    def test_off_mode_returns_state_unchanged(self) -> None:
        from app.graph.nodes.evaluate_catalog_shadow import evaluate_catalog_shadow

        state = {"run_id": "rr", "findings": []}
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_CATALOG_SHADOW_EVAL": "off"}, clear=False):
            get_settings.cache_clear()
            out = evaluate_catalog_shadow(state)

        self.assertIs(out, state)
        self.assertNotIn("catalog_shadow", state)

    def test_shadow_run_sets_catalog_shadow_only(self) -> None:
        from app.graph.nodes.evaluate_catalog_shadow import evaluate_catalog_shadow

        state = {"run_id": "rr", "findings": [{"finding_id": "f"}]}
        payload = {"review_run_id": "rr", "shadow_findings": [], "shadow_summary": {}, "warnings": []}
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_CATALOG_SHADOW_EVAL": "shadow_run"}, clear=False):
            get_settings.cache_clear()
            with patch("app.graph.nodes.evaluate_catalog_shadow.load_active_catalog", return_value={}), patch(
                "app.graph.nodes.evaluate_catalog_shadow.evaluate_shadow_catalog",
                return_value=payload,
            ), patch("app.graph.nodes.evaluate_catalog_shadow._write_sidecar") as mock_write:
                out = evaluate_catalog_shadow(state)

        self.assertIs(out, state)
        self.assertEqual(state["catalog_shadow"], payload)
        self.assertEqual(state["findings"], [{"finding_id": "f"}])
        mock_write.assert_called_once_with(payload)

    def test_shadow_failure_is_soft(self) -> None:
        from app.graph.nodes.evaluate_catalog_shadow import evaluate_catalog_shadow

        state = {"run_id": "rr", "findings": [{"finding_id": "f"}]}
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_CATALOG_SHADOW_EVAL": "shadow_run"}, clear=False):
            get_settings.cache_clear()
            with patch("app.graph.nodes.evaluate_catalog_shadow.load_active_catalog", side_effect=RuntimeError("boom")):
                out = evaluate_catalog_shadow(state)

        self.assertIs(out, state)
        self.assertNotIn("catalog_shadow", state)
        self.assertNotIn("errors", state)
        self.assertEqual(state["findings"], [{"finding_id": "f"}])
        self.assertEqual(len(state["warnings"]), 1)
        self.assertEqual(state["warnings"][0]["kind"], "catalog_shadow_failure")

    def test_sidecar_failure_does_not_leak_catalog_shadow(self) -> None:
        from app.graph.nodes.evaluate_catalog_shadow import evaluate_catalog_shadow

        state = {"run_id": "rr", "findings": [{"finding_id": "f"}]}
        payload = {"review_run_id": "rr", "shadow_findings": [], "shadow_summary": {}, "warnings": []}
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_CATALOG_SHADOW_EVAL": "shadow_run"}, clear=False):
            get_settings.cache_clear()
            with patch("app.graph.nodes.evaluate_catalog_shadow.load_active_catalog", return_value={}), patch(
                "app.graph.nodes.evaluate_catalog_shadow.evaluate_shadow_catalog",
                return_value=payload,
            ), patch(
                "app.graph.nodes.evaluate_catalog_shadow._write_sidecar",
                side_effect=OSError("disk full"),
            ):
                out = evaluate_catalog_shadow(state)

        self.assertIs(out, state)
        self.assertNotIn("catalog_shadow", state)
        self.assertNotIn("errors", state)
        self.assertEqual(state["findings"], [{"finding_id": "f"}])
        self.assertEqual(state["warnings"][0]["kind"], "catalog_shadow_failure")


if __name__ == "__main__":
    unittest.main()
