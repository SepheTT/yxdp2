"""Tests for LinearRAG evaluation framework (PR14).

Validates:
  - Gold annotation files load correctly (NER + router)
  - Evaluation script produces stable output format
  - Metric calculations are correct
  - Threshold gate logic works (NER + router)
  - Canonicalization hit rate calculation is correct
  - Router accuracy evaluation is correct
  - Script is repeatable (deterministic)
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

# Ensure backend/ is on sys.path
_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

_GOLD_PATH = _BACKEND_DIR / "tests" / "fixtures" / "linearrag_eval" / "ner_gold.jsonl"
_ROUTER_GOLD_PATH = _BACKEND_DIR / "tests" / "fixtures" / "linearrag_eval" / "router_gold.jsonl"


class TestGoldDataLoading(unittest.TestCase):
    """Gold annotation file loads and parses correctly."""

    def test_gold_file_exists(self):
        self.assertTrue(_GOLD_PATH.exists(), f"Gold file not found: {_GOLD_PATH}")

    def test_gold_file_parses_exact_count(self):
        from scripts.eval_linearrag_ner import load_gold, _EXPECTED_SAMPLE_COUNT
        samples = load_gold(_GOLD_PATH)
        self.assertEqual(len(samples), _EXPECTED_SAMPLE_COUNT)

    def test_gold_samples_have_required_fields(self):
        from scripts.eval_linearrag_ner import load_gold
        samples = load_gold(_GOLD_PATH)
        for s in samples:
            self.assertIn("id", s)
            self.assertIn("text", s)
            self.assertIn("entities", s)
            self.assertIsInstance(s["entities"], list)

    def test_gold_covers_all_entity_types(self):
        from scripts.eval_linearrag_ner import load_gold
        samples = load_gold(_GOLD_PATH)
        types_seen = set()
        for s in samples:
            for e in s["entities"]:
                types_seen.add(e["type"])
        for t in ["DRUG", "DISEASE", "LAB", "PROCEDURE"]:
            self.assertIn(t, types_seen, f"Entity type {t} not in gold data")

    def test_gold_has_canonical_samples(self):
        """Gold data has exactly 15 canonical annotations."""
        from scripts.eval_linearrag_ner import load_gold
        samples = load_gold(_GOLD_PATH)
        canon_count = sum(
            1 for s in samples for e in s["entities"] if "canonical" in e
        )
        self.assertEqual(canon_count, 15)

    def test_gold_rejects_corrupted_file(self):
        """Corrupted JSONL raises ValueError, not silently degraded."""
        import tempfile
        from scripts.eval_linearrag_ner import load_gold
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl", delete=False) as f:
            f.write('{"id": 1, "text": "ok", "entities": []}\n')
            f.write('THIS IS NOT JSON\n')
            f.write('{"id": 2, "text": "ok2", "entities": []}\n')
            tmp_path = f.name
        try:
            with self.assertRaises(ValueError):
                load_gold(tmp_path)
        finally:
            import os
            os.unlink(tmp_path)


class TestEvaluationOutput(unittest.TestCase):
    """Evaluation produces stable, machine-readable output."""

    @classmethod
    def setUpClass(cls):
        from scripts.eval_linearrag_ner import run_evaluation
        cls.report = run_evaluation(_GOLD_PATH, _ROUTER_GOLD_PATH)

    def test_report_has_required_metrics(self):
        for key in ["drug_recall", "disease_recall", "lab_recall",
                     "procedure_recall", "entity_precision",
                     "canonicalization_hit_rate", "router_accuracy"]:
            self.assertIn(key, self.report, f"Missing metric: {key}")

    def test_metrics_are_floats(self):
        for key in ["drug_recall", "disease_recall", "entity_precision",
                     "canonicalization_hit_rate", "router_accuracy"]:
            self.assertIsInstance(self.report[key], float)

    def test_metrics_in_valid_range(self):
        for key in ["drug_recall", "disease_recall", "entity_precision",
                     "canonicalization_hit_rate", "router_accuracy"]:
            self.assertGreaterEqual(self.report[key], 0.0)
            self.assertLessEqual(self.report[key], 1.0)

    def test_report_has_thresholds(self):
        t = self.report["thresholds"]
        self.assertIn("drug_recall_pass", t)
        self.assertIn("disease_recall_pass", t)
        self.assertIn("router_accuracy_pass", t)
        self.assertIn("all_pass", t)

    def test_report_has_counts(self):
        c = self.report["counts"]
        self.assertIn("total_samples", c)
        self.assertIn("tp", c)
        self.assertIn("fn", c)
        self.assertIn("fp", c)

    def test_report_serializable_to_json(self):
        """Output must be JSON-serializable."""
        output = json.dumps(self.report, ensure_ascii=False)
        parsed = json.loads(output)
        self.assertEqual(parsed["drug_recall"], self.report["drug_recall"])


class TestThresholdGate(unittest.TestCase):
    """Threshold gate logic works correctly."""

    @classmethod
    def setUpClass(cls):
        from scripts.eval_linearrag_ner import run_evaluation
        cls.report = run_evaluation(_GOLD_PATH, _ROUTER_GOLD_PATH)

    def test_drug_recall_meets_threshold(self):
        self.assertGreaterEqual(self.report["drug_recall"], 0.80,
                                f"DRUG recall {self.report['drug_recall']:.1%} < 80%")

    def test_disease_recall_meets_threshold(self):
        self.assertGreaterEqual(self.report["disease_recall"], 0.70,
                                f"DISEASE recall {self.report['disease_recall']:.1%} < 70%")

    def test_router_accuracy_meets_threshold(self):
        self.assertGreaterEqual(self.report["router_accuracy"], 0.90,
                                f"Router accuracy {self.report['router_accuracy']:.1%} < 90%")

    def test_gate_passes(self):
        self.assertTrue(self.report["thresholds"]["all_pass"],
                        "Gate should PASS with current LinearRAG baseline")


class TestCanonHitRate(unittest.TestCase):
    """Canonicalization hit rate is end-to-end (NER extract -> normalize -> compare)."""

    @classmethod
    def setUpClass(cls):
        from scripts.eval_linearrag_ner import run_evaluation
        cls.report = run_evaluation(_GOLD_PATH, _ROUTER_GOLD_PATH)

    def test_canon_total_matches_annotations(self):
        from scripts.eval_linearrag_ner import load_gold
        samples = load_gold(_GOLD_PATH)
        expected = sum(1 for s in samples for e in s["entities"] if "canonical" in e)
        self.assertEqual(self.report["canonicalization_total"], expected)

    def test_canon_hit_rate_positive(self):
        self.assertGreater(self.report["canonicalization_hit_rate"], 0.0)

    def test_canon_hits_plus_misses_equals_total(self):
        """hits + len(misses) == total — accounting invariant."""
        self.assertEqual(
            self.report["canonicalization_hits"] + len(self.report["canonicalization_misses"]),
            self.report["canonicalization_total"],
        )

    def test_canon_misses_list(self):
        """Misses list is present and is a list."""
        self.assertIsInstance(self.report["canonicalization_misses"], list)

    def test_canon_misses_have_reason(self):
        """Each miss entry has a 'reason' field explaining the failure mode."""
        for m in self.report["canonicalization_misses"]:
            self.assertIn("reason", m)
            self.assertIn(m["reason"], ("not_extracted_by_ner", "wrong_canonical"))


class TestRouterEvaluation(unittest.TestCase):
    """Router evaluation tests the full should_use_linearrag() pipeline."""

    def test_router_gold_file_exists(self):
        self.assertTrue(_ROUTER_GOLD_PATH.exists(), f"Router gold file not found: {_ROUTER_GOLD_PATH}")

    def test_router_gold_file_parses_exact_count(self):
        from scripts.eval_linearrag_ner import load_router_gold, _EXPECTED_ROUTER_SAMPLE_COUNT
        samples = load_router_gold(_ROUTER_GOLD_PATH)
        self.assertEqual(len(samples), _EXPECTED_ROUTER_SAMPLE_COUNT)

    def test_router_gold_has_required_fields(self):
        from scripts.eval_linearrag_ner import load_router_gold
        samples = load_router_gold(_ROUTER_GOLD_PATH)
        for s in samples:
            self.assertIn("id", s)
            self.assertIn("query", s)
            self.assertIn("expected_route", s)
            self.assertIsInstance(s["expected_route"], bool)

    def test_router_gold_has_positive_and_negative(self):
        from scripts.eval_linearrag_ner import load_router_gold
        samples = load_router_gold(_ROUTER_GOLD_PATH)
        positives = sum(1 for s in samples if s["expected_route"])
        negatives = sum(1 for s in samples if not s["expected_route"])
        self.assertGreater(positives, 0, "Router gold needs positive samples")
        self.assertGreater(negatives, 0, "Router gold needs negative samples")

    def test_router_gold_has_alias_only_samples(self):
        """Gold data covers alias-only brand names (PR13 regression guard)."""
        from scripts.eval_linearrag_ner import load_router_gold
        samples = load_router_gold(_ROUTER_GOLD_PATH)
        alias_samples = [s for s in samples if "alias" in s.get("category", "")]
        self.assertGreaterEqual(len(alias_samples), 5,
                                "Need at least 5 alias-only router samples")

    def test_router_accuracy_metric(self):
        from scripts.eval_linearrag_ner import load_router_gold, evaluate_router, _lock_ner_profile
        with _lock_ner_profile():
            samples = load_router_gold(_ROUTER_GOLD_PATH)
            result = evaluate_router(samples)
        self.assertIn("router_accuracy", result)
        self.assertIsInstance(result["router_accuracy"], float)
        self.assertGreaterEqual(result["router_accuracy"], 0.0)
        self.assertLessEqual(result["router_accuracy"], 1.0)

    def test_router_correct_plus_errors_equals_total(self):
        """correct + len(errors) == total — accounting invariant."""
        from scripts.eval_linearrag_ner import load_router_gold, evaluate_router, _lock_ner_profile
        with _lock_ner_profile():
            samples = load_router_gold(_ROUTER_GOLD_PATH)
            result = evaluate_router(samples)
        self.assertEqual(
            result["router_correct"] + len(result["router_errors"]),
            result["router_total"],
        )

    def test_router_errors_have_explanation(self):
        from scripts.eval_linearrag_ner import load_router_gold, evaluate_router, _lock_ner_profile
        with _lock_ner_profile():
            samples = load_router_gold(_ROUTER_GOLD_PATH)
            result = evaluate_router(samples)
        for e in result["router_errors"]:
            self.assertIn("reason", e)
            self.assertIn("query", e)
            self.assertIn("expected", e)
            self.assertIn("actual", e)


class TestRepeatability(unittest.TestCase):
    """Evaluation is deterministic — running twice produces identical results."""

    def test_deterministic_output(self):
        from scripts.eval_linearrag_ner import run_evaluation
        r1 = run_evaluation(_GOLD_PATH, _ROUTER_GOLD_PATH)
        r2 = run_evaluation(_GOLD_PATH, _ROUTER_GOLD_PATH)
        self.assertEqual(r1["drug_recall"], r2["drug_recall"])
        self.assertEqual(r1["disease_recall"], r2["disease_recall"])
        self.assertEqual(r1["entity_precision"], r2["entity_precision"])
        self.assertEqual(r1["canonicalization_hit_rate"], r2["canonicalization_hit_rate"])
        self.assertEqual(r1["router_accuracy"], r2["router_accuracy"])

    def test_ner_profile_locked(self):
        """Report declares extractor profile — spaCy is disabled for reproducibility."""
        from scripts.eval_linearrag_ner import run_evaluation
        report = run_evaluation(_GOLD_PATH, _ROUTER_GOLD_PATH)
        self.assertIn("ner_profile", report)
        self.assertIn("spacy disabled", report["ner_profile"])


if __name__ == "__main__":
    unittest.main()
