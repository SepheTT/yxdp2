from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


def _load_script(name: str, relative_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


batch = _load_script("runtime_execution_budget_d1_batch", "scripts/runtime_execution_budget_d1_batch.py")
smoke = _load_script("runtime_execution_budget_shadow_smoke", "scripts/runtime_execution_budget_shadow_smoke.py")


class TestExecutionBudgetD1Batch(unittest.TestCase):
    def test_stderr_sanitizer_removes_local_home_path(self) -> None:
        value = f"missing: {Path.home()}/.yxdp2/storage/file.json"

        sanitized = batch.sanitize_stderr(value)

        self.assertEqual(sanitized, "missing: <HOME>/.yxdp2/storage/file.json")
        self.assertNotIn(str(Path.home()), sanitized)

    def test_manifest_has_four_unique_samples_per_family(self) -> None:
        manifest = batch.load_manifest(
            ROOT / "tasks" / "runtime-execution-budget-d1-manifest-2026-07-11.json"
        )
        self.assertEqual(len(manifest["samples"]), 16)

    def test_manifest_rejects_wrong_family_counts(self) -> None:
        manifest = {
            "schema_version": "execution_budget_d1_manifest_v1",
            "new_success_target_per_family": 4,
            "samples": [
                {
                    "sample_id": "only-one",
                    "family": "default_agent",
                    "skill_id": "s",
                    "version_id": "v",
                    "input_text": "x",
                }
            ],
        }
        with tempfile.TemporaryDirectory() as temporary_dir:
            path = Path(temporary_dir) / "manifest.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "family_targets"):
                batch.load_manifest(path)

    def test_summary_retains_failed_attempts_and_counts_accepted_samples_once(self) -> None:
        manifest = {
            "samples": [
                {"sample_id": "a", "family": "default_agent"},
                {"sample_id": "b", "family": "ordinary_tool_runtime"},
            ]
        }
        attempts = [
            {"sample_id": "a", "payload": {"acceptance": {"passed": False}}},
            {"sample_id": "a", "payload": {"acceptance": {"passed": True}}},
            {"sample_id": "b", "payload": {"acceptance": {"passed": True}}},
        ]
        summary = batch.summarize(manifest, attempts)
        self.assertEqual(summary["accepted_sample_count"], 2)
        self.assertEqual(summary["failed_attempt_count"], 1)
        self.assertEqual(summary["attempted_by_family"]["default_agent"], 2)
        self.assertTrue(summary["complete"])

    def test_acceptance_requires_observe_only_work_and_artifact(self) -> None:
        payload = {
            "status": "success",
            "shadow_family": "artifact_heavy",
            "artifact_count": 1,
            "execution_budget_shadow": {
                "mode": "observe_only",
                "enforcement_changed": False,
                "usage": {"work_tool_calls": 2, "unknown_tool_calls": 0},
            },
        }
        result = smoke.evaluate_acceptance(
            payload,
            expected_family="artifact_heavy",
            require_work=True,
            min_artifacts=1,
        )
        self.assertTrue(result["passed"])

        payload["execution_budget_shadow"]["enforcement_changed"] = True
        result = smoke.evaluate_acceptance(
            payload,
            expected_family="artifact_heavy",
            require_work=True,
            min_artifacts=1,
        )
        self.assertFalse(result["passed"])
        self.assertIn("enforcement_changed", result["reasons"])


if __name__ == "__main__":
    unittest.main()
