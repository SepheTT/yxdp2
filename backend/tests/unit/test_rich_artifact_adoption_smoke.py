from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "scripts" / "rich_artifact_adoption_smoke.py"


def _load_module():
    if str(ROOT / "backend") not in sys.path:
        sys.path.insert(0, str(ROOT / "backend"))
    if str(ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("rich_artifact_adoption_smoke", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["rich_artifact_adoption_smoke"] = module
    spec.loader.exec_module(module)
    return module


smoke = _load_module()


def scenario(
    expected_surface: str | None = "chart",
    *,
    expected_chart_kind: str | None = None,
    requires_rich_artifact: bool = True,
    requires_create_tool: bool = True,
):
    return smoke.SmokeScenario(
        scenario_id="unit",
        prompt="unit prompt",
        expected_surface=expected_surface,
        expected_chart_kind=expected_chart_kind,
        requires_rich_artifact=requires_rich_artifact,
        requires_create_tool=requires_create_tool,
    )


def rich_payload(*, artifact_type: str = "chart", chart_kind: str | None = "bar") -> dict:
    source = {"kind": "path", "path": "report.md", "artifact_id": "art-report"}
    if artifact_type == "chart":
        source = {
            "kind": "inline_chart",
            "spec": {
                "chart_kind": chart_kind,
                "data": [{"category": "A", "value": 1}],
                "encoding": {"x": "category", "y": "value"},
            },
        }
    return {
        "run_id": "run-1",
        "output": "short",
        "answer_projection": {
            "mode": "rich_summary_plus_artifact",
            "artifact_id": "art-fallback",
            "rich_primary_id": "primary",
            "rich_artifact": {
                "id": "primary",
                "role": "primary",
                "artifact_type": artifact_type,
                "renderer": f"{artifact_type}.v1",
                "title": "Result",
                "source": source,
                "fallback": {"kind": "path", "path": "report.md", "artifact_id": "art-fallback"},
            },
        },
    }


class TestRichArtifactAdoptionSmoke(unittest.TestCase):
    def test_expected_rich_hit_requires_receipt_and_tool_use(self):
        result = smoke.classify_result(
            scenario(expected_surface="chart", expected_chart_kind="bar"),
            payload=rich_payload(artifact_type="chart", chart_kind="bar"),
            assistant_text="短答",
            create_rich_artifact_used=True,
            receipt={"passed": True},
        )

        self.assertEqual(result["status"], "rich_hit")
        self.assertTrue(result["passed"])

    def test_rich_without_tool_is_not_adoption_success(self):
        result = smoke.classify_result(
            scenario(expected_surface="chart", expected_chart_kind="bar"),
            payload=rich_payload(artifact_type="chart", chart_kind="bar"),
            assistant_text="短答",
            create_rich_artifact_used=False,
            receipt={"passed": True},
        )

        self.assertEqual(result["status"], "rich_without_tool")
        self.assertFalse(result["passed"])

    def test_wrong_chart_kind_is_wrong_surface(self):
        result = smoke.classify_result(
            scenario(expected_surface="chart", expected_chart_kind="pie"),
            payload=rich_payload(artifact_type="chart", chart_kind="bar"),
            assistant_text="短答",
            create_rich_artifact_used=True,
            receipt={"passed": True},
        )

        self.assertEqual(result["status"], "wrong_surface")
        self.assertIn("chart_kind=pie", result["reason"])

    def test_invalid_manifest_status_takes_precedence_over_fallback(self):
        payload = {
            "run_id": "run-1",
            "output": "short",
            "artifacts": [{"path": "report.md"}],
            "rich_artifact_validation": {"valid": False, "error_codes": ["fallback_missing"]},
        }
        result = smoke.classify_result(
            scenario(expected_surface="table"),
            payload=payload,
            assistant_text="短答",
            create_rich_artifact_used=True,
            receipt=None,
        )

        self.assertEqual(result["status"], "invalid_manifest")
        self.assertFalse(result["passed"])

    def test_expected_rich_with_only_file_artifacts_is_fallback_only(self):
        payload = {
            "run_id": "run-1",
            "output": "short",
            "answer_projection": {"mode": "file_summary_plus_artifact"},
            "artifacts": [{"path": "report.md"}],
        }
        result = smoke.classify_result(
            scenario(expected_surface="document"),
            payload=payload,
            assistant_text="短答",
            create_rich_artifact_used=False,
            receipt=None,
        )

        self.assertEqual(result["status"], "fallback_only")
        self.assertFalse(result["passed"])

    def test_short_direct_answer_passes_without_rich_artifact(self):
        result = smoke.classify_result(
            scenario(expected_surface=None, requires_rich_artifact=False, requires_create_tool=False),
            payload={"run_id": "run-1", "output": "二甲双胍属于降糖药。"},
            assistant_text="二甲双胍属于降糖药。",
            create_rich_artifact_used=False,
            receipt=None,
        )

        self.assertEqual(result["status"], "direct_answer")
        self.assertTrue(result["passed"])

    def test_short_direct_answer_fails_when_over_artifacted(self):
        result = smoke.classify_result(
            scenario(expected_surface=None, requires_rich_artifact=False, requires_create_tool=False),
            payload=rich_payload(artifact_type="table", chart_kind=None),
            assistant_text="已生成。",
            create_rich_artifact_used=True,
            receipt={"passed": True},
        )

        self.assertEqual(result["status"], "unexpected_rich")
        self.assertFalse(result["passed"])

    def test_build_report_counts_selected_scenarios_only(self):
        report = smoke.build_report(
            [
                {"status": "rich_hit", "passed": True, "requires_rich_artifact": True},
                {"status": "direct_answer", "passed": True, "requires_rich_artifact": False},
            ],
            executed=True,
            api_base="http://example.test/api/v1",
            user_id="default",
        )

        self.assertEqual(report["scenario_count"], 2)
        self.assertEqual(report["expected_rich_scenario_count"], 1)
        self.assertEqual(report["passed_count"], 2)


if __name__ == "__main__":
    unittest.main()
