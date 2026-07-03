from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "scripts" / "rich_artifact_quality_pack.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("rich_artifact_quality_pack", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["rich_artifact_quality_pack"] = module
    spec.loader.exec_module(module)
    return module


quality_pack = _load_module()


class TestRichArtifactQualityPack(unittest.TestCase):
    def test_build_quality_summary_passes_full_adoption_and_ux_pack(self):
        adoption = {
            "scenario_count": 2,
            "passed_count": 2,
            "rich_hit_count": 1,
            "status_counts": {"rich_hit": 1, "direct_answer": 1},
            "results": [
                {
                    "scenario_id": "file",
                    "status": "rich_hit",
                    "artifact_type": "file",
                    "projection_mode": "rich_summary_plus_artifact",
                    "session_id": "session-file",
                    "passed": True,
                },
                {
                    "scenario_id": "short",
                    "status": "direct_answer",
                    "expected_surface": None,
                    "session_id": "session-short",
                    "passed": True,
                },
            ],
        }
        ux = {
            "result_count": 2,
            "passed_count": 2,
            "status_counts": {"passed": 2},
            "screenshot_dir": "/tmp/ux",
            "results": [
                {
                    "scenario_id": "file",
                    "viewport": "desktop",
                    "renderer": "file.v1",
                    "screenshot_path": "/tmp/ux/file-desktop.png",
                    "passed": True,
                    "download_tested": True,
                    "download_filename": "data.csv",
                    "download_passed": True,
                },
                {
                    "scenario_id": "short",
                    "viewport": "desktop",
                    "passed": True,
                },
            ],
        }

        summary = quality_pack.build_quality_summary(
            output_dir=Path("/tmp/pack"),
            adoption_report=adoption,
            ux_report=ux,
            adoption_report_path=Path("/tmp/pack/adoption.json"),
            ux_report_path=Path("/tmp/pack/ux/report.json"),
        )

        self.assertTrue(summary["passed"])
        self.assertEqual(summary["adoption"]["status_counts"]["rich_hit"], 1)
        self.assertEqual(summary["ux"]["file_downloads"][0]["filename"], "data.csv")
        self.assertEqual(summary["scenarios"][0]["surface"], "file")
        self.assertTrue(summary["visual_review"]["required"])
        self.assertEqual(summary["visual_review"]["screenshots"][0]["renderer"], "file.v1")

    def test_build_quality_summary_records_failures(self):
        adoption = {
            "scenario_count": 1,
            "passed_count": 0,
            "results": [{
                "scenario_id": "report",
                "status": "error",
                "reason": "model 400",
                "session_id": "session-report",
                "passed": False,
            }],
        }
        ux = {
            "result_count": 1,
            "passed_count": 0,
            "results": [{
                "scenario_id": "report",
                "viewport": "mobile",
                "passed": False,
                "reason": "renderer missing",
                "screenshot_path": "/tmp/report-mobile.png",
            }],
        }

        summary = quality_pack.build_quality_summary(
            output_dir=Path("/tmp/pack"),
            adoption_report=adoption,
            ux_report=ux,
            adoption_report_path=Path("/tmp/pack/adoption.json"),
            ux_report_path=Path("/tmp/pack/ux/report.json"),
        )
        markdown = quality_pack.render_markdown(summary)

        self.assertFalse(summary["passed"])
        self.assertEqual(summary["adoption"]["failed"][0]["reason"], "model 400")
        self.assertEqual(summary["ux"]["failed"][0]["reason"], "renderer missing")
        self.assertIn("## Failures", markdown)
        self.assertIn("## Visual Review Screenshots", markdown)
        self.assertIn("adoption `report`", markdown)

    def test_render_markdown_includes_live_document_ux_summary_when_present(self):
        summary = {
            "passed": True,
            "generated_at": "2026-07-03T00:00:00Z",
            "output_dir": "/tmp/pack",
            "adoption": {"passed_count": 1, "scenario_count": 1, "rich_hit_count": 1, "failed": []},
            "ux": {"passed_count": 1, "result_count": 1, "file_downloads": [], "failed": []},
            "visual_review": {"screenshots": []},
            "scenarios": [],
            "live_document_ux": {"passed": True, "passed_count": 2, "result_count": 2, "failed": []},
        }

        markdown = quality_pack.render_markdown(summary)

        self.assertIn("Live document UX: 2/2", markdown)
        self.assertIn("## Live Document UX", markdown)
        self.assertIn("- Status: PASS", markdown)


if __name__ == "__main__":
    unittest.main()
