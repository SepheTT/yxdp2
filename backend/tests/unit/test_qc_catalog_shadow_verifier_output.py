from __future__ import annotations

import os
import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core.config import get_settings
from app.qc_rules.loader import load_active_catalog
from app.qc_rules.shadow_evaluator import evaluate_shadow_catalog


def _state() -> dict:
    return {
        "run_id": "rr-shadow-c2",
        "findings": [],
        "document_sections_bundle": {
            "chart_qc": {
                "section_files": [
                    {
                        "index": 0,
                        "section_type": "lab_report",
                        "instance_name": "血常规报告",
                        "text": "血常规提示 WBC 18.5。",
                        "chart_document_id": "doc-lab",
                        "source_file_id": "sf-lab",
                    }
                ]
            }
        },
        "qc_verifier_context": {},
    }


class TestQcCatalogShadowVerifierOutput(unittest.TestCase):
    def tearDown(self) -> None:
        get_settings.cache_clear()

    def test_shadow_payload_includes_verifier_output_without_changing_old_shape(self) -> None:
        payload = evaluate_shadow_catalog(_state(), load_active_catalog(include_inactive=True))

        self.assertIn("verifier_findings", payload)
        self.assertIn("verifier_summary", payload)
        self.assertIn("shadow_findings", payload)
        self.assertTrue(payload["shadow_findings"])
        self.assertIn(payload["shadow_findings"][0]["shadow_verdict"], {"applicable", "na", "suppressed", "hard_gate_fail", "blocked"})
        for key in ("pass", "fail", "na", "blocked", "confirmed", "suppressed"):
            self.assertIn(key, payload["verifier_summary"]["form_qc"])

    def test_catalog_ab_script_still_uses_shadow_findings(self) -> None:
        script_path = Path(__file__).resolve().parents[2] / "scripts" / "qc_catalog_ab.py"
        spec = importlib.util.spec_from_file_location("qc_catalog_ab_script_c2", script_path)
        assert spec and spec.loader
        qc_catalog_ab = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(qc_catalog_ab)

        payload = evaluate_shadow_catalog(_state(), load_active_catalog(include_inactive=True))
        report = qc_catalog_ab.build_diff_report(
            "rr-shadow-c2",
            shadow_payload=payload,
            live_findings=[],
            live_source_tier="missing",
        )

        self.assertIn("shadow_verdict_distribution", report)

    def test_verifier_failure_keeps_shallow_payload(self) -> None:
        with patch("app.qc_rules.shadow_evaluator.evaluate_catalog_verifier", side_effect=RuntimeError("boom")):
            payload = evaluate_shadow_catalog(_state(), load_active_catalog(include_inactive=True))

        self.assertIn("shadow_findings", payload)
        self.assertEqual(payload["verifier_findings"], [])
        self.assertEqual(payload["warnings"][0]["kind"], "catalog_verifier_failure")

    def test_graph_node_copies_verifier_warning_after_sidecar_success(self) -> None:
        from app.graph.nodes.evaluate_catalog_shadow import evaluate_catalog_shadow

        payload = {
            "review_run_id": "rr",
            "shadow_findings": [],
            "shadow_summary": {},
            "warnings": [{"kind": "catalog_verifier_failure", "message": "boom"}],
        }
        state = {"run_id": "rr", "findings": []}
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_CATALOG_SHADOW_EVAL": "shadow_run"}, clear=False):
            get_settings.cache_clear()
            with patch("app.graph.nodes.evaluate_catalog_shadow.load_active_catalog", return_value={}), patch(
                "app.graph.nodes.evaluate_catalog_shadow.evaluate_shadow_catalog",
                return_value=payload,
            ), patch("app.graph.nodes.evaluate_catalog_shadow._write_sidecar"):
                evaluate_catalog_shadow(state)

        self.assertEqual(state["warnings"][0]["kind"], "catalog_verifier_failure")
        self.assertEqual(state["catalog_shadow"], payload)


if __name__ == "__main__":
    unittest.main()
