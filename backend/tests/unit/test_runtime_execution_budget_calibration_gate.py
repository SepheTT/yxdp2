from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "scripts" / "runtime_execution_budget_calibration_gate.py"
SPEC = importlib.util.spec_from_file_location(
    "runtime_execution_budget_calibration_gate",
    SCRIPT_PATH,
)
assert SPEC and SPEC.loader
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


def _baseline(*, ready: bool, missing_families: list[str]) -> dict:
    return {
        "schema_version": "execution_budget_baseline_v1",
        "generated_at": "2026-07-11T00:00:00+00:00",
        "writes_db": False,
        "calibration_readiness": {
            "ready": ready,
            "reason": (
                "required_shadow_workloads_present"
                if ready
                else "missing_required_shadow_workloads"
            ),
            "missing_families": missing_families,
        },
        "run_usage": [
            {
                "run_id": "run-1",
                "skill_name": "sample",
                "shadow_family": "ordinary_tool_runtime",
                "status": "success",
                "source": "runtime_shadow_exact",
                "frame_total_tool_calls": 1,
                "work_tool_calls": 1,
                "task_ops": 0,
                "discovery_ops": 0,
                "child_skill_calls": 0,
                "llm_rounds": 2,
            }
        ],
        "usage_by_shadow_family": {},
        "code_execution_distribution": {},
        "code_execution_distribution_all_statuses": {},
    }


class TestRuntimeExecutionBudgetCalibrationGate(unittest.TestCase):
    def test_covered_report_advances_to_sample_depth_review(self) -> None:
        report = gate.build_gate_report(
            _baseline(ready=True, missing_families=[]),
            baseline_path="baseline.json",
            runtime_blockers=[],
        )

        self.assertEqual(report["decision"]["status"], "ready_for_manual_review")
        actions = " ".join(report["next_actions"])
        self.assertIn("sample-depth thresholds", actions)
        self.assertNotIn("restore an approved sandbox backend", actions)
        self.assertNotIn("missing family", actions)

    def test_runtime_blocker_prevents_manual_review_readiness(self) -> None:
        report = gate.build_gate_report(
            _baseline(ready=True, missing_families=[]),
            baseline_path="baseline.json",
            runtime_blockers=["docker unavailable"],
        )

        self.assertEqual(report["decision"]["status"], "not_ready")
        self.assertIn("docker unavailable", report["blockers"])
        self.assertIn(
            "restore an approved sandbox backend",
            " ".join(report["next_actions"]),
        )

    def test_d1_evidence_advances_next_action_to_manual_review(self) -> None:
        report = gate.build_gate_report(
            _baseline(ready=True, missing_families=[]),
            baseline_path="baseline.json",
            runtime_blockers=[],
            d1_evidence={
                "schema_version": "execution_budget_d1_evidence_v1",
                "decision": {
                    "status": "ready_for_manual_review",
                    "d1_complete": True,
                    "proceed_to_d2": False,
                },
            },
            d1_evidence_path="d1.json",
        )

        actions = " ".join(report["next_actions"])
        self.assertTrue(report["sample_depth_evidence"]["d1_complete"])
        self.assertIn("manually review D1", actions)
        self.assertNotIn("collect the approved stratified", actions)
        self.assertFalse(report["sample_depth_evidence"]["proceed_to_d2"])

    def test_missing_family_names_only_the_missing_workload(self) -> None:
        report = gate.build_gate_report(
            _baseline(ready=False, missing_families=["artifact_heavy"]),
            baseline_path="baseline.json",
            runtime_blockers=[],
        )

        actions = " ".join(report["next_actions"])
        self.assertEqual(report["decision"]["status"], "not_ready")
        self.assertIn("artifact_heavy", actions)
        self.assertNotIn("restore an approved sandbox backend", actions)


if __name__ == "__main__":
    unittest.main()
