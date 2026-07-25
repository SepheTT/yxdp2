from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

_MANIFEST_PATH = _BACKEND_DIR / "tests" / "fixtures" / "mfe1_eval" / "sample_manifest.json"
_PARTIAL_MANIFEST_PATH = _BACKEND_DIR / "tests" / "fixtures" / "mfe1_eval" / "partial_manifest.json"
_TASK_MANIFEST_PATH = _BACKEND_DIR.parent / "tasks" / "phase0" / "model-fit-eval" / "mfe1-eval-manifest.json"


class TestMFE1EvalFixtures(unittest.TestCase):
    def test_manifest_exists(self):
        self.assertTrue(_MANIFEST_PATH.exists(), f"Manifest not found: {_MANIFEST_PATH}")

    def test_manifest_parses(self):
        payload = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
        self.assertIn("models", payload)
        self.assertEqual(len(payload["models"]), 2)

    def test_task_manifest_uses_repo_relative_baseline_paths(self):
        payload = json.loads(_TASK_MANIFEST_PATH.read_text(encoding="utf-8"))
        first_case = payload["models"][0]["cases"][0]
        self.assertTrue(first_case["baseline"].endswith("case-a-mfe1-baseline.json"))


class TestMFE1EvalReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from scripts.eval_phase1_model_fit import run_evaluation

        cls.report = run_evaluation(_MANIFEST_PATH)

    def test_report_has_required_top_level_keys(self):
        for key in ["manifest", "evaluation_id", "model_count", "passed_count", "failed_count", "thresholds", "leaderboard", "models"]:
            self.assertIn(key, self.report)

    def test_report_serializable_to_json(self):
        serialized = json.dumps(self.report, ensure_ascii=False)
        parsed = json.loads(serialized)
        self.assertEqual(parsed["model_count"], self.report["model_count"])

    def test_report_has_two_models(self):
        self.assertEqual(self.report["model_count"], 2)
        self.assertEqual(len(self.report["models"]), 2)

    def test_each_model_has_case_reports(self):
        for model in self.report["models"]:
            self.assertEqual(model["case_count"], 2)
            self.assertEqual(len(model["cases"]), 2)

    def test_metrics_are_present(self):
        required_metrics = [
            "l1_field_match",
            "l2_required_event_recall",
            "l2_required_episode_coverage",
            "l3b_hybrid_agreement",
            "e2e_verdict_accuracy",
            "high_risk_false_pass_count",
            "overall_score",
        ]
        for model in self.report["models"]:
            metrics = model["metrics"]
            for key in required_metrics:
                self.assertIn(key, metrics)


class TestMFE1EvalThresholds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from scripts.eval_phase1_model_fit import run_evaluation

        cls.report = run_evaluation(_MANIFEST_PATH)
        cls.models = {item["model"]: item for item in cls.report["models"]}

    def test_good_model_passes(self):
        self.assertTrue(self.models["legacy-model-x"]["passed"])

    def test_bad_model_fails(self):
        self.assertFalse(self.models["qwen3.5-27b"]["passed"])

    def test_failed_count_is_one(self):
        self.assertEqual(self.report["failed_count"], 1)

    def test_bad_model_has_high_risk_false_passes(self):
        self.assertEqual(self.models["qwen3.5-27b"]["metrics"]["high_risk_false_pass_count"], 2)

    def test_good_model_has_perfect_verdict_accuracy(self):
        self.assertEqual(self.models["legacy-model-x"]["metrics"]["e2e_verdict_accuracy"], 1.0)

    def test_leaderboard_orders_good_model_first(self):
        self.assertEqual(self.report["leaderboard"][0]["model"], "legacy-model-x")


class TestMFE1EvalCaseDetails(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from scripts.eval_phase1_model_fit import run_evaluation

        report = run_evaluation(_MANIFEST_PATH)
        qwen_model = next(item for item in report["models"] if item["model"] == "qwen3.5-27b")
        cls.case_b = next(item for item in qwen_model["cases"] if item["case_id"] == "case_b")

    def test_case_b_event_recall_is_partial(self):
        self.assertLess(self.case_b["l2_required_event_recall"], 1.0)

    def test_case_b_episode_coverage_is_partial(self):
        self.assertLess(self.case_b["l2_required_episode_coverage"], 1.0)

    def test_case_b_verdict_accuracy_is_zero(self):
        self.assertEqual(self.case_b["e2e_verdict_accuracy"], 0.0)

    def test_case_b_hybrid_agreement_is_zero(self):
        self.assertEqual(self.case_b["l3b_hybrid_agreement"], 0.0)

    def test_case_b_records_mismatches(self):
        self.assertGreater(len(self.case_b["mismatches"]), 0)
        self.assertGreater(len(self.case_b["verdict_mismatches"]), 0)


class TestMFE1EvalRepeatability(unittest.TestCase):
    def test_report_is_deterministic(self):
        from scripts.eval_phase1_model_fit import run_evaluation

        report_a = run_evaluation(_MANIFEST_PATH)
        report_b = run_evaluation(_MANIFEST_PATH)
        self.assertEqual(report_a, report_b)


class TestMFE1EvalPartialRuns(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from scripts.eval_phase1_model_fit import run_evaluation

        cls.report = run_evaluation(_PARTIAL_MANIFEST_PATH)
        cls.model = cls.report["models"][0]
        cls.pending_case = next(item for item in cls.model["cases"] if item["case_id"] == "case_b")

    def test_partial_run_marks_model_pending(self):
        self.assertEqual(self.model["status"], "pending")
        self.assertFalse(self.model["passed"])

    def test_partial_run_counts_pending(self):
        self.assertEqual(self.report["pending_count"], 1)
        self.assertEqual(self.report["failed_count"], 0)
        self.assertEqual(self.model["completed_case_count"], 1)
        self.assertEqual(self.model["pending_case_count"], 1)

    def test_pending_case_has_reason(self):
        self.assertEqual(self.pending_case["status"], "pending")
        self.assertEqual(self.pending_case["pending_reason"], "missing_prediction")
        self.assertIsNone(self.pending_case["overall_score"])


class TestMFE1RegistryGate(unittest.TestCase):
    def test_registry_gate_passes_for_m27_fixture(self):
        from scripts.run_llm_registry_mfe_gate import build_gate_result

        result = build_gate_result(manifest=_MANIFEST_PATH, model="legacy-model-x")
        self.assertTrue(result["passed"])
        self.assertEqual(result["selected_models"][0]["model"], "legacy-model-x")

    def test_registry_gate_fails_for_failed_fixture_model(self):
        from scripts.run_llm_registry_mfe_gate import build_gate_result

        result = build_gate_result(manifest=_MANIFEST_PATH, model="qwen3.5-27b")
        self.assertFalse(result["passed"])

    def test_registry_gate_all_models_requires_every_model_to_pass(self):
        from scripts.run_llm_registry_mfe_gate import build_gate_result

        result = build_gate_result(manifest=_MANIFEST_PATH, all_models=True)
        self.assertFalse(result["passed"])
        self.assertEqual(len(result["selected_models"]), 2)
