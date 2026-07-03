from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "scripts" / "rich_document_live_ux_smoke.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("rich_document_live_ux_smoke", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["rich_document_live_ux_smoke"] = module
    spec.loader.exec_module(module)
    return module


live_smoke = _load_module()


class TestRichDocumentLiveUxSmoke(unittest.TestCase):
    def test_default_scenarios_cover_auto_open_and_user_close(self):
        scenarios = {scenario.scenario_id: scenario for scenario in live_smoke.SCENARIOS}

        self.assertEqual(scenarios["live_document_auto_open"].mode, "auto_open")
        self.assertEqual(scenarios["live_document_user_close"].mode, "user_close")
        self.assertIn("实时草稿", scenarios["live_document_auto_open"].prompt)

    def test_build_config_defaults_to_both_live_scenarios(self):
        config = live_smoke.build_config(
            output_dir=Path("/tmp/live-ux"),
            api_base="http://127.0.0.1:8000/api/v1/",
            frontend_base="http://127.0.0.1:3000/",
            user_id="default",
            viewports=["desktop"],
            scenarios=[],
            timeout_ms=90000,
            min_live_chars=400,
            min_growth_chars=100,
            headed=False,
        )

        self.assertEqual(config["apiBase"], "http://127.0.0.1:8000/api/v1")
        self.assertEqual(config["frontendBase"], "http://127.0.0.1:3000")
        self.assertEqual(config["viewports"], ["desktop"])
        self.assertEqual(config["minLiveChars"], 400)
        self.assertEqual(config["minGrowthChars"], 100)
        self.assertEqual(
            [scenario["scenario_id"] for scenario in config["scenarios"]],
            ["live_document_auto_open", "live_document_user_close"],
        )
        self.assertTrue(Path(config["outputDir"]).is_absolute())
        self.assertTrue(Path(config["reportPath"]).is_absolute())

    def test_build_config_filters_scenarios(self):
        config = live_smoke.build_config(
            output_dir=Path("/tmp/live-ux"),
            api_base="http://api.test/api/v1",
            frontend_base="http://frontend.test",
            user_id="default",
            viewports=["mobile"],
            scenarios=["live_document_user_close"],
            timeout_ms=90000,
            min_live_chars=400,
            min_growth_chars=100,
            headed=False,
        )

        self.assertEqual(len(config["scenarios"]), 1)
        self.assertEqual(config["scenarios"][0]["scenario_id"], "live_document_user_close")
        self.assertEqual(config["scenarios"][0]["mode"], "user_close")

    def test_node_runner_checks_live_growth_final_switch_and_user_close(self):
        runner = live_smoke.NODE_RUNNER

        self.assertIn('data-testid="artifact-panel"', runner)
        self.assertIn('data-live-preview-id', runner)
        self.assertIn('data-rich-artifact-renderer="document.v1"', runner)
        self.assertIn("waitForTextLength", runner)
        self.assertIn("config.minGrowthChars", runner)
        self.assertIn("result.live_content_grew && result.final_renderer_visible", runner)
        self.assertIn("panel_stayed_closed_after_finish", runner)
        self.assertIn('data-testid="rich-artifact-action-chip"', runner)


if __name__ == "__main__":
    unittest.main()
