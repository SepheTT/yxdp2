from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestChartQcFlagDefaults(unittest.TestCase):
    _FLAG_KEYS = (
        "QC_LLM_MODE",
        "QC_LLM_TRACE_DIR",
        "CHART_QC_RULE_GATE_V2",
        "CHART_QC_NEW_CATALOG",
        "CHART_QC_CATALOG_SHADOW_EVAL",
        "CHART_QC_COMPILER",
        "CHART_QC_PROJECT_TO_REVIEW_RUNS",
        "CHART_QC_READ_SOURCE",
    )

    def _get_clean_settings(self, **overrides):
        from app.core.config import get_settings

        env = {"JWT_SECRET": "test-secret"}
        env.update(overrides)
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, env, clear=True):
            get_settings.cache_clear()
            try:
                return get_settings()
            finally:
                get_settings.cache_clear()

    def test_chart_qc_flags_have_expected_defaults(self):
        settings = self._get_clean_settings()

        self.assertEqual(settings.qc_llm_mode, "live")
        self.assertEqual(settings.qc_llm_trace_dir, "storage/llm_traces/")
        self.assertFalse(settings.chart_qc_rule_gate_v2)
        self.assertFalse(settings.chart_qc_new_catalog)
        self.assertEqual(settings.chart_qc_catalog_shadow_eval, "off")
        self.assertEqual(settings.chart_qc_compiler, "legacy")
        self.assertTrue(settings.chart_qc_project_to_review_runs)
        self.assertEqual(settings.chart_qc_read_source, "hybrid_w1")

    def test_invalid_enum_flags_fall_back_to_safe_defaults(self):
        settings = self._get_clean_settings(
            QC_LLM_MODE="invalid",
            CHART_QC_CATALOG_SHADOW_EVAL="bogus",
            CHART_QC_COMPILER="future_mode",
            CHART_QC_READ_SOURCE="mystery",
        )

        self.assertEqual(settings.qc_llm_mode, "live")
        self.assertEqual(settings.chart_qc_catalog_shadow_eval, "off")
        self.assertEqual(settings.chart_qc_compiler, "legacy")
        self.assertEqual(settings.chart_qc_read_source, "hybrid_w1")


if __name__ == "__main__":
    unittest.main()
