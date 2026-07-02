from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "scripts" / "rich_artifact_ux_smoke.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("rich_artifact_ux_smoke", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["rich_artifact_ux_smoke"] = module
    spec.loader.exec_module(module)
    return module


ux_smoke = _load_module()


class TestRichArtifactUxSmoke(unittest.TestCase):
    def test_build_targets_includes_rich_and_direct_answer_guard(self):
        report = {
            "results": [
                {
                    "scenario_id": "table",
                    "session_id": "session-table",
                    "expected_surface": "table",
                    "requires_rich_artifact": True,
                    "status": "rich_hit",
                    "passed": True,
                },
                {
                    "scenario_id": "short",
                    "session_id": "session-short",
                    "expected_surface": None,
                    "requires_rich_artifact": False,
                    "status": "direct_answer",
                    "passed": True,
                },
            ],
        }

        targets = ux_smoke.build_targets(report, scenarios=[], include_direct_answer=True)

        self.assertEqual([target.scenario_id for target in targets], ["table", "short"])
        self.assertEqual(targets[0].expected_renderer, "table.v1")
        self.assertIsNone(targets[1].expected_renderer)

    def test_build_targets_can_exclude_direct_answer_guard(self):
        report = {
            "results": [
                {
                    "scenario_id": "short",
                    "session_id": "session-short",
                    "expected_surface": None,
                    "requires_rich_artifact": False,
                    "status": "direct_answer",
                    "passed": True,
                },
            ],
        }

        targets = ux_smoke.build_targets(report, scenarios=[], include_direct_answer=False)

        self.assertEqual(targets, [])

    def test_build_targets_skips_fallback_ok_rich_surface(self):
        report = {
            "results": [
                {
                    "scenario_id": "report",
                    "session_id": "session-report",
                    "expected_surface": "document",
                    "requires_rich_artifact": True,
                    "status": "fallback_ok",
                    "passed": True,
                },
            ],
        }

        targets = ux_smoke.build_targets(report, scenarios=[], include_direct_answer=True)

        self.assertEqual(targets, [])

    def test_build_config_filters_scenarios_and_viewports(self):
        report = {
            "results": [
                {
                    "scenario_id": "table",
                    "session_id": "session-table",
                    "expected_surface": "table",
                    "requires_rich_artifact": True,
                    "status": "rich_hit",
                    "passed": True,
                },
                {
                    "scenario_id": "chart",
                    "session_id": "session-chart",
                    "expected_surface": "chart",
                    "requires_rich_artifact": True,
                    "status": "rich_hit",
                    "passed": True,
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            report_path = Path(tmpdir) / "adoption.json"
            report_path.write_text(__import__("json").dumps(report), encoding="utf-8")
            config = ux_smoke.build_config(
                adoption_report=report_path,
                output_dir=Path(tmpdir) / "ux",
                frontend_base="http://127.0.0.1:3000/",
                user_id="default",
                viewports=["mobile"],
                scenarios=["chart"],
                include_direct_answer=True,
                timeout_ms=1000,
                headed=False,
            )

        self.assertEqual(config["frontendBase"], "http://127.0.0.1:3000")
        self.assertTrue(Path(config["adoptionReport"]).is_absolute())
        self.assertTrue(Path(config["outputDir"]).is_absolute())
        self.assertTrue(Path(config["reportPath"]).is_absolute())
        self.assertEqual(config["viewports"], ["mobile"])
        self.assertEqual(len(config["targets"]), 1)
        self.assertEqual(config["targets"][0]["scenario_id"], "chart")
        self.assertEqual(config["targets"][0]["expected_renderer"], "chart.v1")

    def test_browser_runner_prefers_stable_rich_artifact_chip_selector(self):
        self.assertIn('data-testid="rich-artifact-action-chip"', ux_smoke.NODE_RUNNER)
        self.assertIn('data-rich-artifact-surface="${surface}"', ux_smoke.NODE_RUNNER)
        self.assertIn('selector: "data-testid"', ux_smoke.NODE_RUNNER)

    def test_browser_runner_verifies_file_rich_artifact_download_action(self):
        self.assertIn("acceptDownloads: true", ux_smoke.NODE_RUNNER)
        self.assertIn('data-testid="rich-artifact-primary-download"', ux_smoke.NODE_RUNNER)
        self.assertIn("downloadButtonCount", ux_smoke.NODE_RUNNER)
        self.assertIn("download_tested", ux_smoke.NODE_RUNNER)
        self.assertIn("download_passed", ux_smoke.NODE_RUNNER)
        self.assertIn('target.expected_surface !== "file" || result.download_passed === true', ux_smoke.NODE_RUNNER)


if __name__ == "__main__":
    unittest.main()
