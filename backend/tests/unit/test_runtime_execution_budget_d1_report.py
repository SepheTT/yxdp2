from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "scripts/runtime_execution_budget_d1_report.py"
SPEC = importlib.util.spec_from_file_location("runtime_execution_budget_d1_report", SCRIPT_PATH)
assert SPEC and SPEC.loader
reporter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reporter)


def _payload(sample_id: str, family: str, *, accepted: bool = True) -> dict:
    return {
        "sample_id": sample_id,
        "run_id": f"run-{sample_id}",
        "skill_name": f"skill-{family}",
        "shadow_family": family,
        "status": "success" if accepted else "failed",
        "duration_ms": 100,
        "artifact_count": 0,
        "error_text": None if accepted else "failed",
        "execution_budget_shadow": {
            "usage": {"work_tool_calls": 1, "llm_rounds": 2, "tool_results_failed": 0}
        },
        "acceptance": {"passed": accepted, "reasons": [] if accepted else ["failed"]},
    }


class TestRuntimeExecutionBudgetD1Report(unittest.TestCase):
    def test_collect_attempts_retains_failed_supplement(self) -> None:
        batch = {"attempts": [{"sample_id": "a", "family": "clinical_contract", "payload": _payload("a", "clinical_contract", accepted=False)}]}
        supplement = _payload("b", "clinical_contract", accepted=False)

        attempts = reporter.collect_attempts(batch, [supplement])

        self.assertEqual(len(attempts), 2)
        self.assertFalse(reporter._accepted(attempts[0]))
        self.assertFalse(reporter._accepted(attempts[1]))

    def test_select_accepted_samples_counts_each_sample_once(self) -> None:
        accepted = _payload("a", "ordinary_tool_runtime")
        attempts = [
            {"sample_id": "a", "family": "ordinary_tool_runtime", "payload": accepted},
            {"sample_id": "a", "family": "ordinary_tool_runtime", "payload": accepted},
        ]

        selected = reporter.select_accepted_samples(attempts)

        self.assertEqual(len(selected), 1)

    def test_validate_office_artifact_checks_zip_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_dir:
            path = Path(temporary_dir) / "sample.xlsx"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("xl/workbook.xml", "<workbook/>")

            result = reporter.validate_artifact(
                {"name": "sample.xlsx", "stored_path": str(path), "size_bytes": path.stat().st_size},
                skill_name="xlsx",
            )

        self.assertTrue(result["passed"])
        self.assertIn("office_root_member", result["checks"])
        self.assertNotIn("stored_path", result)

    def test_validate_json_artifact_rejects_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_dir:
            path = Path(temporary_dir) / "result.json"
            path.write_text("not-json", encoding="utf-8")

            result = reporter.validate_artifact(
                {"name": "result.json", "stored_path": str(path), "size_bytes": path.stat().st_size},
                skill_name="ordinary",
            )

        self.assertFalse(result["passed"])
        self.assertTrue(any(error.startswith("format_error") for error in result["errors"]))

    def test_report_excludes_derived_child_from_target(self) -> None:
        attempts = []
        run_rows = {}
        for family in reporter.FAMILIES:
            for index in range(reporter.TARGET_PER_FAMILY):
                sample_id = f"{family}-{index}"
                payload = _payload(sample_id, family)
                attempts.append({"sample_id": sample_id, "family": family, "payload": payload})
                run_rows[payload["run_id"]] = {
                    "run_id": payload["run_id"],
                    "status": "success",
                    "skill_name": payload["skill_name"],
                    "output_artifacts_json": "[]",
                }
        baseline = {
            "calibration_readiness": {
                "ready": True,
                "exact_success_shadow_family_counts": {family: 5 for family in reporter.FAMILIES},
                "exact_success_shadow_family_work_sample_counts": {family: 5 for family in reporter.FAMILIES},
                "exact_success_shadow_family_work_call_counts": {family: 5 for family in reporter.FAMILIES},
                "missing_families": [],
            }
        }

        report = reporter.build_report(
            batch={"attempts": attempts, "summary": {"complete": True}},
            supplements=[],
            run_rows=run_rows,
            child_runs=[{"run_id": "child-1"}],
            baseline=baseline,
            source_paths={},
        )

        self.assertFalse(report["decision"]["d1_complete"])
        self.assertEqual(report["top_level_sampling"]["accepted"], 16)
        self.assertEqual(len(report["derived_child_runs"]), 1)
        self.assertFalse(report["decision"]["proceed_to_d2"])
        self.assertFalse(report["decision"]["proceed_to_a1b"])

    def test_stratification_requires_all_approved_workload_shapes(self) -> None:
        samples = [
            {"sample_id": "d1-default-direct", "family": "default_agent"},
            {"sample_id": "d1-default-task-plan", "family": "default_agent"},
            {"sample_id": "d1-default-discovery", "family": "default_agent"},
            {"sample_id": "d1-default-child", "family": "default_agent"},
            {"sample_id": "d1-ordinary-kb", "family": "ordinary_tool_runtime"},
            {"sample_id": "d1-ordinary-file", "family": "ordinary_tool_runtime", "artifacts": [{"format": "html"}]},
            {"sample_id": "d1-ordinary-task", "family": "ordinary_tool_runtime", "task_ops": 2, "work_tool_calls": 1},
            {"sample_id": "d1-artifact-pptx", "family": "artifact_heavy", "artifacts": [{"format": "pptx"}]},
            {"sample_id": "d1-artifact-xlsx", "family": "artifact_heavy", "artifacts": [{"format": "xlsx"}]},
            {"sample_id": "d1-artifact-html", "family": "artifact_heavy", "artifacts": [{"format": "html"}]},
            {"sample_id": "d1-clinical-ppi", "family": "clinical_contract", "skill_name": "PPI"},
            {"sample_id": "d1-clinical-chart", "family": "clinical_contract", "skill_name": "病历质控"},
            {"sample_id": "d1-clinical-yibao", "family": "clinical_contract", "skill_name": "医保申诉"},
        ]

        result = reporter.evaluate_stratification(samples)

        self.assertTrue(result["all_passed"])
        self.assertTrue(all(result["checks"].values()))


if __name__ == "__main__":
    unittest.main()
